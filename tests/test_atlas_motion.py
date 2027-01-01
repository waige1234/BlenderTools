"""覆盖积分、交叉缝近似、预算、回退和运动误差的离线检查。"""

from math import log
from types import SimpleNamespace
import unittest

import BlenderTools as bt
from BlenderTools import _atlas_area as area
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError
from test_atlas_address import _panel
from test_atlas_joint_coverage import _mask, _screen
from test_mask_sampling import _bind
from tools.review_atlas_motion import _errors, review


def _case(budget=16, front=-.5, pattern="AREA", mode="CLIP", **kwargs):
    cut = _bind(mode=mode, filter="BASE", **(dict(threshold=.24) if mode == "CLIP" else {}))
    cut.mode, cut.linear = "REPEAT", True
    options = validate_edges(dict(pattern=pattern, budget=budget, **kwargs), 2)
    return _screen(_panel(0), list(_mask(-2, front, cut)), grid=2, edge_sampling=options)["joint"]["edge_sampling"]


class Area(unittest.TestCase):
    def test_options(self):
        self.assertIn("AREA", bt.help("atlas_projection")["edge_sampling"]["pattern"])
        for band in (None, 1, [], [0, 1], [True, 1], [.6, .6], [.3, .2], [.1, 1.1], [.1, float("nan")]):
            with self.assertRaises(QueryError):
                _case(visibility_band=band)
        for base, grid in ((4, 8), (2, 4), (2, 16)):
            with self.assertRaises(QueryError):
                validate_edges(dict(pattern="AREA", budget=4, grid=grid), base)

    def test_budget_and_review(self):
        original = _case(pattern="STRATIFIED")
        for n in range(70):
            row = _case(n)
            self.assertEqual(row["review"], original["review"])
            self.assertEqual(row["used"], max(k for k in (0, 4, 8, 16, 32, 48, 64) if k <= n))
            self.assertEqual(row["area"]["pixels"], int(n >= 4))
            self.assertEqual(row["refined"]["samples"][0]["integrated"], n >= 4)
            if n >= 4:
                self.assertAlmostEqual(row["refined"]["effective_pixels"], .12)

    def test_boundary_and_budget(self):
        def interior(x, y):
            return x % 2
        box = SimpleNamespace(contains=interior)
        for n in range(550):
            plan = area.allocate([(i, 0) for i in range(8)], n, box)
            self.assertLessEqual(sum(plan.values()), n)
            for p, count in plan.items():
                self.assertIn(count, (4, 8, 16, 32, 48, 64) if interior(*p) else (16, 32, 48, 64))

    def test_fallback(self):
        for options in (dict(front=.5), dict(mode="BLEND")):
            row = _case(**options)
            self.assertEqual(row["area"]["pixels"], 0)
            self.assertEqual(row["area"]["fallback_pixels"], 1)
            other = _case(pattern="STRATIFIED", **options)
            self.assertFalse(row["refined"]["samples"][0].pop("integrated"))
            self.assertEqual(row["refined"], other["refined"])

    def test_visibility(self):
        for band, result in (([.05, .1], "HIGH"), ([.1, .15], "BORDERLINE"), ([.2, .5], "LOW")):
            report = _case(visibility_band=band)["refined"]
            self.assertEqual(report["visibility"][result], 1)
            self.assertEqual(report["samples"][0]["visibility"], result)
            self.assertAlmostEqual(report["effective_pixels"], .12)

    def test_rotated_stripe(self):
        # u=(x-y)/2，裁切线 |x-y| <= t，两个不可见三角形的总面积为 (1-t)^2。
        for t in (.02, .1, .3, .8):
            mask = SimpleNamespace(w=2, h=1, alpha=[0., 1.], threshold=t/2, opacity=1.)
            stats = dict(cells=0, mixed_cells=0)
            tris = list(area._visible(mask, 0, 0, (.5, -.5), (.5, .5), stats))
            total = sum(v for v, _ in tris)
            self.assertAlmostEqual(total/.5, 1-(1-t)**2)
            for u, v in area._samples(tris, total, 64):
                self.assertLessEqual(abs(u), t/2+1e-12)
                self.assertTrue(0 <= u+v <= 1 and 0 <= v-u <= 1)

    def test_intersection(self):
        # 双线性 uv <= t 的精确面积。改变轴向与平移周期。
        for t in (.01, .24, .56, .88):
            for sign in (1, -1):
                mask = SimpleNamespace(w=2, h=2, alpha=[0., 0., 0., 1.], threshold=t, opacity=1.)
                stats = dict(cells=0, mixed_cells=0)
                tris = area._visible(mask, -4, 2, (sign, 0), (0, 1), stats)
                self.assertAlmostEqual(sum(v for v, _ in tris), t*(1-log(t)), delta=.012)
                self.assertEqual(stats["mixed_cells"], 1)

    def test_temporal(self):
        same = _errors([0, 45], [0, 50], ([50, 0], [50, 5]))
        self.assertEqual((same["delta"], same["wrong_switches"]), (0, 0))
        change = _errors([0, 45], [50, 5], ([50, 0], [50, 5]))
        self.assertEqual((change["spikes"], change["wrong_switches"]), (2, 2))
        self.assertEqual((change["missed"], change["false_positives"]), (1, 1))
        with self.assertRaises(RuntimeError):
            review(None, dict(restored=False))
