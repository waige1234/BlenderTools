"""独立核验补采没有见过的半格时刻和实测交接。"""

from copy import deepcopy
from math import cos, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_precision_source import _control
from tools import run_adaptive_test as runner


class AdaptiveRunnerTests(unittest.TestCase):
    def test_platform_scales_only_change_pose_neighborhood(self):
        cases = {f"P{code}_{fps}": (scale, fps)
                 for scale, code in ((.5, "H"), (1, "1"), (2, "2")) for fps in (30, 60, 120, 240)}
        self.assertEqual(runner.hint_fixture.PLATFORMS, cases)
        self.assertEqual({k for k, v in runner._TASKS.items() if v == "PLATFORM"}, cases.keys())
        for start in (1, 11):
            times = runner.hint_fixture.audit_times(start, start+8)
            for scale, count in ((.5, 5), (1, 15), (2, 30)):
                group = runner._sections(start, times, reverse_scale=scale)["adjacent"]
                self.assertEqual(sum(t < start+3.25 for t in group), count if start == 11 else 15)
                self.assertEqual(sum(t > start+3.25 for t in group), 15)

    def test_platform_distinguishes_source_import_and_conform_clocks(self):
        source = dict(fps=30, fps_base=1.0010000467300415)
        native = source["fps"]/source["fps_base"]
        for case, (scale, fps) in runner.hint_fixture.PLATFORMS.items():
            base = source["fps_base"] if fps == 30 else 1.
            rate = fps/base
            self.assertEqual(runner.hint_fixture.platform_rate(case, source["fps_base"]), (fps, base))
            for name, (start, end) in runner.intervals.SPANS.items():
                def radii(factor):
                    return dict(source_radius=.0001*factor, target_radius=.0001*native/rate)

                def check():
                    return runner._platform_clock(case, plan, name, source, dict(case=case), data)

                samples = []
                for owner, left in (("pose", start+3), ("shape", start+3.5)):
                    for i in (1, 2):
                        t = left+i*7/4096
                        frame = 1+(end-t)/scale if name == "Return" and owner == "pose" else t
                        samples.append(dict(owner=owner, scene_frame=t, action_frame=frame))
                timing = dict(source_rate=native, target_rate=rate, grid_safe=True,
                              pose=radii(scale if name == "Return" else 1), shape=radii(1))
                clip = dict(name=name, timing_risk=timing, key_hints=dict(examples=samples))
                if name == "Return":
                    clip.update(scale=scale, reverse=True, action_window=[1, 1+8/scale])
                plan = dict(clips=[clip], request=dict(receiver_fps=fps, receiver_fps_base=base))
                request = dict(fps=fps, fps_base=base)
                run = dict(plan=dict(request=request, timing=dict(target_rate=rate)))
                data = dict(case=case, import_rate=[60, 1.], variants=dict(base=run))
                with self.subTest(case=case, name=name):
                    self.assertEqual(check(), (fps, base))
                    for obj, key in ((samples[-1], "action_frame"), (samples[0], "action_frame"),
                                     (request, "fps_base"), (timing["pose"], "target_radius"),
                                     (timing["shape"], "source_radius")):
                        original = obj[key]
                        obj[key] = original+.001
                        with self.assertRaises(RuntimeError):
                            check()
                        obj[key] = original
                    data["import_rate"] = [30, source["fps_base"]]
                    with self.assertRaises(RuntimeError):
                        check()

    def test_common_audit_includes_all_hint_levels_and_fixed_slopes(self):
        for start in (1, 11):
            audit = runner.hint_fixture.audit_times(start, start+8)
            groups = runner._sections(start, audit)
            self.assertEqual(len(audit), 2557)
            self.assertEqual([len(groups[name]) for name in ("corners", "quarters", "eighths", "adjacent")],
                             [6, 8, 16, 30 if start == 1 else 45])
            self.assertTrue(set.union(*groups.values()) <= set(audit))
            self.assertEqual(len(set.union(*groups.values())), sum(map(len, groups.values())))
            hints = sorted(groups["corners"] | groups["quarters"] |
                           {t+7*i/8192 for t in runner.hint_fixture.windows(start) for i in (1, 3)} |
                           {t+(14+4.5*i)/4096 for t in runner.hint_fixture.windows(start) for i in (1, 2, 3)})
            grid = runner.local_metrics.times(start, start+8, [], 3, hints=[t for t in hints if t*128 % 1])
            self.assertEqual(len(grid), 2093)
            self.assertTrue(set(grid) < set(audit))
            self.assertTrue(groups["eighths"] <= set(grid[1::2]))

    def test_excludes_source_probes_from_holdout(self):
        source = _control()
        target = deepcopy(source)
        rows = target["snapshot"]["samples"]
        for row in rows:
            row["received_frame"] = row["frame"]
        # 保持静止、骨尾和位置不变，只在未参与选点的时刻改变另一叶骨的完整姿势读数。
        rows[3]["pose"]["Side"]["rotation"] = [cos(.5), sin(.5), 0., 0.]
        stats = runner._readings(source, target, 6, 7)
        for name, size in (("on_grid", 9), ("probes", 129), ("held_out", 128), ("all", 257)):
            self.assertEqual(stats[name]["frames"], size)
            self.assertEqual(stats[name]["rotation"]["count"], 3*size)
            self.assertEqual(stats[name]["peaks"]["skin"]["count"], 6*size)
            self.assertEqual(runner._within(stats[name], runner.profiles["fine"]), name in ("on_grid", "probes"))

    def test_rejects_incorrect_source_even_with_matching_digest(self):
        source = _control()["snapshot"]
        row = source["samples"][2]
        point = dict(frame=row["frame"], root=[x*source["scale"] for x in row["root"]],
                     rotations={n: row["pose"][n]["rotation"] for n in ("Tip", "Side")}, shape=row["shape"])
        options = runner.profiles["fine"]
        peak = dict(angle_rad=0., position_m=0., skin_m=0., shape=0.)
        stats = dict(baseline=65, probes=1025, inserted=1, triggers=dict(peak, shape=1),
                     model=peak, before=peak, after=peak)
        meta = dict(adaptive=dict(root="Root", shape=True, stride=16, samples=[point],
                                  options=options, stats=stats))

        def check():
            handoff = dict(meta=meta, digest=runner.base._digest(meta))
            runner._samples(handoff, dict(meta={}), stats, options, source)

        check()
        point["rotations"]["Side"] = [0., 0., 1., 0.]
        with self.assertRaises(RuntimeError):
            check()

    def test_requires_new_output_before_launch(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaises(FileExistsError):
                runner.run(Path(__file__), folder, "USD", "BOTH")
            with self.assertRaises(ValueError):
                runner.run(Path(__file__), folder, "USD", "BOTH", timeout=True)
            self.assertFalse(list(folder.iterdir()))
