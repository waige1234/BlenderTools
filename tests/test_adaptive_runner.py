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
        selected = {"Q"+k[1:]: v for k, v in cases.items()}
        edge = {"R"+k[1:]: v for k, v in cases.items()}
        window = {"S"+k[1:]: v for k, v in cases.items()}
        ramp = {"T"+k[1:]: v for k, v in cases.items()}
        clock = {"U"+k[1:]: v for k, v in cases.items()}
        corners = {p+k[1:]: v for p in "VWXY" for k, v in cases.items()}
        corners.update({p+"2_60": (2., 60) for p in "JZMKBNF"})
        self.assertEqual(runner.hint_fixture.CORNER_CASES, corners)
        self.assertEqual(runner.hint_fixture.CLOCK_CASES, clock)
        self.assertEqual(runner.hint_fixture.RAMP_CASES, ramp)
        self.assertEqual(runner.hint_fixture.WINDOW_CASES, window)
        self.assertEqual(runner.hint_fixture.SELECT_CASES, selected)
        self.assertEqual(runner.hint_fixture.EDGE_CASES, edge)
        self.assertEqual(runner.hint_fixture.PLATFORMS, {**cases, **selected, **edge, **window, **ramp, **clock, **corners})
        self.assertEqual({k for k, v in runner._TASKS.items() if v == "PLATFORM"},
                         cases.keys() | selected.keys() | edge.keys() | window.keys() | ramp.keys() | clock.keys() | corners.keys())
        for start in (1, 11):
            times = runner.hint_fixture.audit_times(start, start+8)
            for scale, count in ((.5, 5), (1, 15), (2, 30)):
                group = runner._sections(start, times, reverse_scale=scale)["adjacent"]
                self.assertEqual(sum(t < start+3.25 for t in group), count if start == 11 else 15)
                self.assertEqual(sum(t > start+3.25 for t in group), 15)

    def test_selection_profiles_keep_all_platform_controls(self):
        fixture, controls = runner.hint_fixture, runner.settings.SIDE_PROFILES
        for case in fixture.SELECT_CASES:
            self.assertEqual(fixture.side_profile(case), "SELECT")
            self.assertEqual(fixture.side_profile("P"+case[1:]), "PROTECT")
            self.assertEqual(fixture.CASES[case], (3, 3456))
        self.assertEqual(controls["SELECT"], dict(controls["PROTECT"],
                         select=dict(controls["PROTECT"]["protect"], neighbors="SELECT")))
        for case in fixture.EDGE_CASES:
            self.assertEqual(fixture.side_profile(case), "EDGE")
            self.assertEqual(fixture.CASES[case], (3, 3584))
        self.assertEqual(controls["EDGE"], dict(controls["SELECT"],
                         edge=dict(controls["SELECT"]["select"], neighbors="EDGE")))

    def test_selection_audit_keeps_previous_times_and_unused_candidates(self):
        for name, (start, end) in runner.intervals.SPANS.items():
            left = start+3
            t = left+14/32768

            def record(mode, extra):
                options = dict(max_keys=40, neighbors=mode)
                hints = dict(keys=[t], depth=1, frames=[t], limit=3584)
                # 一处窄区间有 2 个桥接点。SELECT 多 8 个探测点，EDGE 再多 4 个。
                count = {"PROTECT": 0, "SELECT": 8, "EDGE": 12}[mode]
                info = dict(mode=mode, seed=[t], added=extra, removed=0, guard={},
                            count=1038+count, total=3089+count)
                if mode == "EDGE":
                    info.update(shifts=[], limit=2)
                stats = dict(local=dict(depth=3, regions=[]), neighbors=info, hints=hints,
                             baseline=65, probes=1026, inserted=1+len(extra))
                samples = [dict(frame=p) for p in extra+[t]]
                return dict(meta=dict(adaptive=dict(options=options, samples=samples, stats=stats)))

            handoffs = dict(protect=record("PROTECT", []), select=record("SELECT", [left+13/131072]))
            output = dict(adaptive_handoffs={k: {name: v} for k, v in handoffs.items()})
            legacy = runner._side_grid(output, name, start, end, ("protect",))
            grid = runner._side_grid(output, name, start, end, handoffs)
            self.assertEqual(grid, runner.hint_fixture.side_times(start, end, handoffs))
            self.assertLess(set(legacy), set(grid))
            self.assertIn(t-9/131072, grid)  # 另一端未选中的候选也须复读
            self.assertIn(left+3/32768, grid)
            self.assertIn(left+13/131072, grid)
            handoffs["edge"] = record("EDGE", [left+11/131072])
            output["adaptive_handoffs"]["edge"] = {name: handoffs["edge"]}
            current = runner._side_grid(output, name, start, end, handoffs)
            self.assertEqual(current, runner.hint_fixture.side_times(start, end, handoffs))
            self.assertLess(set(grid), set(current))
            fixed = {left+w+n*7/4096+j/262144 for w in (0, .5) for n in range(3) for j in range(-63, 64, 2)}
            self.assertEqual({t for t in current if t*262144 % 2 == 1}, fixed)
            self.assertEqual(len(fixed), 384)
            self.assertTrue(fixed.isdisjoint(grid))
            self.assertIn(t-11/131072, current)

    def test_fixed_transition_points_cover_each_slope(self):
        metrics = runner._helper("exchange_side_metrics")
        for start in (1, 11):
            corners = {left+i/32768 for left in runner.hint_fixture.windows(start) for i in (0, 56, 112)}
            readings = {t: dict(skin_m=.001) for t in metrics.audit_times(start, start+8, corners)}
            mids = {left+i/32768 for left in runner.hint_fixture.windows(start) for i in range(7, 112, 14)}
            result = metrics.transitions(readings, mids, start)
            self.assertEqual(len(result), 72)
            self.assertEqual(sum(p["midpoint"] for p in result), 8)
            self.assertEqual({p["step"] for p in result if p["owner"] == "pose" and p["offset"] == 6.5},
                             {6.5, 49.5, 62.5, 105.5})
            readings.pop(start+3+3.5/32768)
            with self.assertRaises(ValueError):
                metrics.transitions(readings, mids, start)

    def test_compare_selection_on_common_and_independent_grids(self):
        grid = ("all", "protect_grid", "held_out", "protect_holdout", "odd", "protect_odd")

        def result(keys):
            stats = dict(total=3421, count=1328, guard=dict(before=dict(count=1046)))
            peaks = dict(rotation=dict(max=.2), skin_max=.1, tail_max=.11, travel_max=.08,
                         root_max=.05, shape_max=.01)
            return dict(keys=dict(inserted=keys, original=780), restored=True, model=dict(neighbors=stats),
                        midpoint_changes=dict(count=1046, violations=0),
                        corrected={k: dict(peaks, frames=i+1) for i, k in enumerate(grid)},
                        sides=dict(common=dict(all=dict(count=5, peak=dict(skin_m=.001)))))

        baseline, current = result(38), result(37)
        current["corrected"]["protect_odd"]["skin_max"] = .02
        current["corrected"]["all"]["tail_max"] = .12
        current["sides"]["common"]["all"]["peak"]["skin_m"] = .0005
        runs = dict(protect=baseline, select=current)
        changes = runner._selection(runs)
        self.assertEqual(changes["inserted_delta"], -1)
        self.assertEqual(changes["samples_delta"], 0)
        self.assertAlmostEqual(changes["peak_delta"]["protect_odd"]["skin"], -.08)
        self.assertAlmostEqual(changes["peak_delta"]["all"]["tail"], .01)
        self.assertEqual(changes["peak_delta"]["odd"]["skin"], 0)
        self.assertEqual(changes["neighborhood"]["peak_delta"]["skin_m"], -.0005)
        for row, key, value in ((current, "restored", False), (current["keys"], "original", 779),
                                (current["corrected"]["protect_holdout"], "frames", 0),
                                (current["model"]["neighbors"], "total", 3457),
                                (current["model"]["neighbors"]["guard"], "before", {}),
                                (current["sides"]["common"]["all"], "count", 4),
                                (current["midpoint_changes"], "violations", 1)):
            previous = row[key]
            row[key] = value
            with self.assertRaises(RuntimeError):
                runner._selection(runs)
            row[key] = previous

    def test_edge_compares_against_three_controls_and_caps_insertions(self):
        groups = dict(all=6100, protect_grid=5600, select_grid=5650, held_out=1046, protect_holdout=160,
                      odd=1510, protect_odd=1490, select_odd=1500, odd_eighth=384)

        def result(keys, total):
            info = dict(total=total, count=total-2093, guard=dict(before=dict(count=1046)))
            peak = dict(rotation=dict(max=.2), skin_max=.1, tail_max=.11, travel_max=.08,
                        root_max=.05, shape_max=.01)
            return dict(keys=dict(inserted=keys, original=780), restored=True, model=dict(neighbors=info),
                        midpoint_changes=dict(count=1046, violations=0),
                        corrected={k: dict(peak, frames=n) for k, n in groups.items()},
                        sides=dict(common=dict(all=dict(count=5, peak=dict(skin_m=.001)))))

        current = result(36, 3500)
        info = current["model"]["neighbors"]
        info.update(limit=36)
        current["corrected"]["select_odd"]["skin_max"] = .08
        current["corrected"]["odd_eighth"]["skin_max"] = .11
        runs = dict(edge=current, select=result(36, 3453), protect=result(37, 3421), audit=result(19, 3419))
        runs["audit"]["model"]["neighbors"].pop("guard")
        changes = runner._edge(runs)
        self.assertEqual(changes["vs_protect"]["inserted_delta"], -1)
        self.assertEqual(changes["vs_select"]["inserted_delta"], 0)
        self.assertEqual(changes["vs_select"]["samples_delta"], 47)
        self.assertAlmostEqual(changes["vs_select"]["peak_delta"]["select_odd"]["skin"], -.02)
        self.assertAlmostEqual(changes["vs_audit"]["peak_delta"]["odd_eighth"]["skin"], .01)
        for row, key, value in ((current["keys"], "inserted", 37), (current["keys"], "original", 779),
                                (current["midpoint_changes"], "violations", 1), (info, "limit", 37),
                                (current["corrected"]["odd_eighth"], "frames", 383),
                                (runs["protect"]["corrected"]["select_grid"], "frames", 5649),
                                (runs["select"]["corrected"]["select_odd"], "frames", 1501),
                                (runs["audit"], "restored", False), (info, "total", 3585)):
            previous = row[key]
            row[key] = value
            with self.assertRaises(RuntimeError):
                runner._edge(runs)
            row[key] = previous

    def test_platform_distinguishes_source_import_and_conform_clocks(self):
        source = dict(fps=30, fps_base=1.0010000467300415)
        native = source["fps"]/source["fps_base"]
        for case, (scale, fps) in runner.hint_fixture.PLATFORMS.items():
            base = source["fps_base"] if fps == 30 or case == "F2_60" else 1.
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

    def test_edge_reads_shifted_values_without_replacing_source_truth(self):
        source = _control()["snapshot"]
        scale = source["scale"]
        a, b = source["samples"][1:3]
        t, origin = a["frame"], b["frame"]
        rows = {t: a, origin: b}
        before = deepcopy(rows)
        sample = dict(frame=t, root=[x*scale for x in b["root"]], shape=b["shape"],
                      rotations={name: b["pose"][name]["rotation"] for name in ("Tip", "Side")})
        runner._sample_values([sample], rows, scale, {t: origin})
        self.assertEqual(rows, before)
        for readings, shifts in ((rows, {}), ({t: a}, {t: origin}), ({origin: b}, {t: origin})):
            with self.assertRaises(RuntimeError):
                runner._sample_values([sample], readings, scale, shifts)
        for key, value in (("root", [1., 2., 3.]), ("shape", sample["shape"]+.01),
                           ("rotations", dict(sample["rotations"], Side=[0., 1., 0., 0.]))):
            with self.assertRaises(RuntimeError):
                runner._sample_values([{**sample, key: value}], rows, scale, {t: origin})

    def test_requires_new_output_before_launch(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaises(FileExistsError):
                runner.run(Path(__file__), folder, "USD", "BOTH")
            with self.assertRaises(ValueError):
                runner.run(Path(__file__), folder, "USD", "BOTH", timeout=True)
            self.assertFalse(list(folder.iterdir()))
