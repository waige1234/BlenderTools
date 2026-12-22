"""独立核验补采没有见过的半格时刻和实测交接。"""

from copy import deepcopy
from math import cos, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_precision_source import _control
from tools import run_adaptive_test as runner


class AdaptiveRunnerTests(unittest.TestCase):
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
