"""局部加密中的时刻配对、半格独立性与残差分组。"""

from copy import deepcopy
from math import atan2, cos, sin
import unittest

from exchange_local_metrics import _residual, check_model, readings, times
from exchange_variant_metrics import _compare
from test_precision_source import _control
from tools.run_adaptive_test import _readings


class LocalMetricsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.control = _control()

    def pair(self, regions, depth):
        src = deepcopy(self.control)
        old = src["snapshot"]["samples"]
        src["snapshot"]["samples"] = [dict(deepcopy(old[int((t-6)*256)]), frame=t)
                                       for t in times(6, 7, regions, depth)]
        dst = deepcopy(src)
        for row in dst["snapshot"]["samples"]:
            row["received_frame"] = row["frame"]
        return src, dst

    def test_mixed_spacing_at_shared_edges(self):
        for depth in (1, 2, 3):
            grid = times(11, 19, [0, 1, 63], depth)
            self.assertEqual(len(grid), 2049+3*32*(2**depth-1))
            self.assertEqual(grid, sorted(set(grid)))
            self.assertEqual([t for t in grid if t*256 % 1 == 0], [11+i/256 for i in range(2049)])
            self.assertEqual(grid[1]-grid[0], 1/(256*2**depth))
            self.assertEqual(grid[-1]-grid[-2], 1/(256*2**depth))
            self.assertEqual(grid[grid.index(11.25)+1], 11.25+1/256)
            self.assertTrue(all(t == (grid[i-1]+grid[i+1])/2 for i, t in enumerate(grid) if i % 2))

    def test_empty_regions_preserve_previous_readings(self):
        src, dst = self.pair([], 3)
        expected = _readings(src, dst, 6, 7)
        result = readings(src, dst, 6, 7, regions=[], depth=3)
        self.assertIsNone(result.pop("dense_only"))
        self.assertEqual(result.pop("legacy"), expected["all"])
        self.assertEqual(result, expected)

    def test_holdout_in_dense_region_does_not_affect_probes_or_legacy(self):
        src, dst = self.pair([1], 2)
        rows = dst["snapshot"]["samples"]
        changed = rows[33]
        self.assertEqual(changed["frame"], 6.125+1/1024)
        changed["shape"] += .25
        changed["vertices"][4][2] += .01
        changed["pose"]["Side"]["rotation"] = [cos(.5), sin(.5), 0., 0.]
        result = readings(src, dst, 6, 7, regions=[1], depth=2)
        for name, count in (("on_grid", 9), ("legacy", 257), ("probes", 177),
                            ("held_out", 176), ("dense_only", 64), ("all", 353)):
            group = result[name]
            self.assertEqual(group["frames"], count)
            self.assertEqual(group["rotation"]["count"], count*3)
            self.assertEqual(group["peaks"]["skin"]["count"], count*6)
            if name in ("on_grid", "legacy", "probes"):
                self.assertEqual(group["rotation"]["max"], 0.)
                self.assertEqual(group["shape_max"], 0.)
                self.assertEqual(group["skin_max"], 0.)
            else:
                self.assertEqual(group["rotation"]["index"], "Side")
                self.assertEqual(group["rotation"]["frame"], changed["frame"])
                self.assertGreater(group["rotation"]["max"], .5)
                self.assertAlmostEqual(group["skin_max"], .0001)
                self.assertAlmostEqual(group["shape_max"], .25)
        self.assertEqual(result["integer"]["frames"], 2)
        self.assertEqual(result["fractional"]["frames"], 351)
        self.assertEqual(result["fractional"]["peaks"]["skin"]["frame"], changed["frame"])

    def test_invalid_grid_or_regions(self):
        for start, end, regions, depth in ((6, 6, [], 1), (6., 7, [], 2), (6, 7, [8], 1),
                                           (6, 7, [-1], 1), (6, 7, [0, 0], 2), (6, 7, [2, 1], 2),
                                           (6, 7, [True], 2), (6, 7, [], False), (6, 7, [], 4)):
            with self.subTest(regions=regions, depth=depth), self.assertRaises(ValueError):
                times(start, end, regions, depth)
        for grid in ([], [6, 6.1], [6.1, 7], [6, 6.5, 6.25, 7], [6, 6, 7], [6, float("nan"), 7]):
            with self.subTest(grid=grid), self.assertRaises(ValueError):
                _compare({}, {}, 6, 7, source_times=grid)

    def test_missing_extra_and_misaligned_readings(self):
        src, dst = self.pair([0], 1)
        for fault in ("missing", "extra", "shifted", "duplicate", "untimed", "nonfinite"):
            damaged = deepcopy(dst)
            rows = damaged["snapshot"]["samples"]
            if fault == "missing":
                del rows[1]
            elif fault == "extra":
                rows.append(rows[-1])
            elif fault == "shifted":
                rows[1]["frame"] += 1/2048
            elif fault == "duplicate":
                rows[1]["received_frame"] = rows[0]["received_frame"]
            elif fault == "untimed":
                del rows[1]["received_frame"]
            else:
                rows[1]["pose"]["Root"]["rotation"][0] = float("nan")
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                readings(src, damaged, 6, 7, regions=[0], depth=1)

    def test_reports_seconds_error_without_relabeling(self):
        src, dst = self.pair([0], 3)
        row = dst["snapshot"]["samples"][-1]
        row["received_frame"] += .25
        row["shape"] += .1
        result = readings(src, dst, 6, 7, regions=[0], depth=3)
        self.assertIn("SAMPLE_TIME", result["issues"])
        self.assertEqual(result["integer"]["peaks"]["shape"]["received_frame"], 7.25)
        self.assertEqual(result["integer"]["peaks"]["shape"]["frame"], 7)

    def model(self):
        snap = deepcopy(self.control["snapshot"])
        pose = {b["name"]: dict(b, rotation=[1., 0., 0., 0.]) for b in snap["bones"]}
        snap["samples"] = [dict(frame=t, root=pose["Root"]["head"], head=pose["Tip"]["head"],
                                tail=pose["Tip"]["tail"], pose=pose, shape=0., vertices=snap["vertices"])
                           for t in times(6, 7, [0], 2)]
        rows = snap["samples"]
        # 仅修改一个未参与选点的时刻，四项峰值可独立解析。
        changed = rows[1] = deepcopy(rows[1])
        changed["shape"] = .25
        changed["pose"]["Tip"]["rotation"] = [cos(.125), sin(.125), 0., 0.]
        changed["pose"]["Side"]["tail"][0] += .125
        changed["vertices"][0] = [0., 1., .75]
        peak = dict(angle_rad=.25, position_m=.00125, skin_m=.005, shape=.25)
        review = dict(count=176, peak=peak, frames=dict.fromkeys(peak, 6+1/1024), within=False)
        stats = dict(local=dict(depth=2, regions=[0]), inserted=0, probes=177, independent=review)
        return snap, dict(root="Root", stats=stats, samples=[], options=dict.fromkeys(peak, .2))

    def test_independent_peaks_and_tolerances(self):
        snap, adaptive = self.model()
        review = adaptive["stats"]["independent"]
        measured = check_model(snap, adaptive)
        self.assertFalse(measured["within"])
        self.assertEqual(measured["frames"], review["frames"])
        for key, value in measured["peak"].items():
            self.assertAlmostEqual(value, review["peak"][key])
        adaptive["options"].update(shape=.3, angle_rad=.3)
        review["within"] = True
        self.assertTrue(check_model(snap, adaptive)["within"])

    def test_rejects_peak_substitution_and_holdout_leak(self):
        snap, adaptive = self.model()
        for fault in ("peak", "wrong_frame", "on_probe", "within", "count", "inserted_holdout"):
            bad = deepcopy(adaptive)
            review = bad["stats"]["independent"]
            if fault == "peak":
                review["peak"]["position_m"] *= 2
            elif fault == "wrong_frame":
                review["frames"]["shape"] = 6+3/1024
            elif fault == "on_probe":
                review["frames"]["skin_m"] = 6+2/1024
            elif fault == "within":
                review["within"] = True
            elif fault == "count":
                review["count"] += 1
            else:
                bad["stats"]["inserted"] = 1
                bad["samples"] = [dict(frame=6+1/1024)]
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                check_model(snap, bad)
        snap["samples"][3]["shape"] = .5
        with self.assertRaises(ValueError):
            check_model(snap, adaptive)

    def test_key_time_nlerp_and_weighted_morph(self):
        snap, _ = self.model()
        bones = {b["name"]: b for b in snap["bones"]}
        left, row, end = (snap["samples"][i] for i in (0, 3, 12))
        right = deepcopy(end)
        right["shape"] = 1.
        right["root"] = [1.75, -.125, .125]
        # Side 键采用相反符号，等价于绕 Y 轴转动 1.2 弧度。
        right["pose"]["Side"]["rotation"] = [-cos(.6), 0., -sin(.6), 0.]
        angle = 2*atan2(.25*sin(.6), .75+.25*cos(.6))
        errors = _residual(snap, bones, left, right, row)
        self.assertAlmostEqual(errors["angle_rad"], angle)
        self.assertAlmostEqual(errors["shape"], .25)
        # 偏离最大的 3 号点一半权重来自 Side，形态先把 Z 推高 3/32。
        x, z = -.15, .125+3/32
        dx = .25+.5*(x*cos(angle)+z*sin(angle)-x)
        dz = 3/32+.5*(-x*sin(angle)+z*cos(angle)-z)
        self.assertAlmostEqual(errors["skin_m"], .01*(dx*dx+dz*dz)**.5)
