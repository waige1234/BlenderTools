"""目标轮廓、透视导数与离散接收点的独立小样。"""

import unittest
from unittest.mock import patch

from BlenderTools._atlas_surface_coverage import Surface
from test_atlas_address import _panel
from test_atlas_tilt import _blocker
from test_atlas_joint_coverage import _screen
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError


def query(target, blockers=(), budget=64, points=None):
    options = dict(pattern="SURFACE", budget=budget,
                   receiver_points=points or {"a": [[.125, .5]], "b": [[.625, .5]]})
    args = validate_edges(options, 2)
    return _screen(target, blockers, grid=2, edge_sampling=args)["joint"]["edge_sampling"]


class SurfaceStudy(unittest.TestCase):
    def test_thin_target_and_boundaries(self):
        for width in (.002, .25, .9):
            result = query(_panel(0, left=-width, right=width))
            self.assertAlmostEqual(result["refined"]["geometry_effective_pixels"], width)
            self.assertAlmostEqual(result["refined"]["effective_pixels"], width)
            self.assertEqual(result["area"]["target_edges"], 1)
        groups = query(_panel(0, left=-.75, right=.25))["receivers"]
        self.assertEqual([g["effective_pixels"] for g in groups.values()], [1., 0.])

    def test_partial_foreground(self):
        # 前景占左半像素，其中 12% 透光，右半像素完全可见。
        front = [(i, [((x-w)/2, y, z, w) for x, y, z, w in clip], uv, pos, rule)
                 for i, clip, uv, pos, rule in _blocker(slope=0)]
        result = query(_panel(0), front)
        self.assertEqual(result["area"]["mask_edges"], 1)
        self.assertAlmostEqual(result["refined"]["effective_pixels"], .56)
        result = query(_panel(0, left=-.5, right=.5), front)
        self.assertAlmostEqual(result["refined"]["effective_pixels"], .25)

    def test_receiver_positions_and_budget(self):
        for budget in (0, 4, 64):
            result = query(_panel(0), list(_blocker(slope=0)), budget)
            self.assertEqual(result["used"], budget)
            a, b = result["receivers"].values()
            self.assertEqual((a["positions"], b["positions"]), (1, 1))
            self.assertEqual((a["effective_pixels"], b["effective_pixels"]), (1., 0.))
            if budget:
                self.assertAlmostEqual(result["refined"]["effective_pixels"], .12)
                self.assertEqual(a["comparison"]["weight_changes"], 1)

    def test_target_perspective(self):
        records = []
        original = Surface.measure

        def capture(surface, *args):
            stats = dict(lod_range=None, shade_points=0)
            for x in (.25, .75):
                records.append(surface._read(x, .5, 1., stats))
            return original(surface, *args)

        # 顶点 UV 为 (x*w, y*w)，插值后 u=x/(1+.3x)。
        target = [(k, clip, [p[3:] for p in pos], [p[:3] for p in pos])
                  for k, (_, clip, _, pos, _) in enumerate(_blocker())]
        with patch.object(Surface, "measure", capture):
            self.assertTrue(query(target)["area"]["surface"])
        for (_, uv, _, _, _), x in zip(records, (.25, .75), strict=True):
            self.assertAlmostEqual(uv[0], x/(1.+.3*x))
            self.assertAlmostEqual(uv[1], .5/(1.+.3*x))
        self.assertGreater(records[0][2], records[1][2])

    def test_unsupported(self):
        for kwargs in (dict(seam=.02), dict(depth=-.1), dict(depth=.1)):
            data = query(_panel(0), list(_blocker(**kwargs)))
            self.assertEqual(data["area"]["fallback_pixels"], 1)
            self.assertEqual(data["receiver_status"], "UNSUPPORTED_GEOMETRY")
            self.assertEqual(data["receivers"], {})
        target = list(_panel(0))
        target[1][2][0] = (.7, .8)
        self.assertFalse(query(target)["area"]["surface"])

    def test_invalid_distributions(self):
        for groups in (None, [], {}, {" ": [[0, 0]]}, {"A": []}, {"A": [[.1, .2]]*2},
                       {"A": [[i/100, 0] for i in range(65)]}, {str(k): [[0, 0]] for k in range(5)},
                       *({"A": [[0, x]]} for x in (-1, 1, True, "1", float("nan")))):
            with self.assertRaises(QueryError):
                validate_edges(dict(pattern="SURFACE", budget=4, receiver_points=groups), 2)
        with self.assertRaises(QueryError):
            validate_edges(dict(pattern="AREA", budget=4, receiver_points={"A": [[0, 0]]}), 2)

    def test_receiver_limit(self):
        surface = Surface(([(0, 0), (512, 512)], [], 0, 0), None, [], None, (8, 8), 1)
        with self.assertRaises(QueryError):
            next(surface.receivers({"test": [(k/20, 0) for k in range(17)]}, None))
