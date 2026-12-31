"""投影、裁剪、覆盖、深度与各向异性模型的无宿主回归。"""

from math import log2, sqrt
import unittest

import BlenderTools as bt
from BlenderTools._atlas_camera import _review, _summary
from BlenderTools._atlas_projection import footprint, probe_triangle, project, spans
from BlenderTools._core import QueryError


class Projection(unittest.TestCase):
    def test_validation(self):
        default = bt.help("atlas_projection")["example"]["args"]
        for change in (dict(lod_padding=float("nan")), dict(lod_padding=True),
                       dict(layer=""), dict(uid=False), dict(camera_uid=0), dict(image_size=[0, 1]),
                       dict(image_size=[1, True]), dict(image_size=[65537, 1]), dict(anisotropy=True),
                       dict(anisotropy=3), dict(probes=[[1, 2]]*33), dict(probes=[[1, -1]]),
                       dict(probes=[[.5, 1]])):
            r = bt.atlas_projection(**dict(default, **change))
            self.assertEqual(r["error"]["code"], "INVALID_ARGUMENT", change)

    def test_continuous_handoff(self):
        self.assertIsNone(_review([0, 1], (13, 16), 0))
        self.assertIsNone(_review(None, (128, 128), 1))
        a = _review([.125, 2.625], (128, 128), .25)
        self.assertEqual(a["levels"], [0., 2.875])
        self.assertTrue(a["continuous_lod"])
        answer = bt.atlas_spacing(image_size=[128, 128], **a)
        self.assertEqual(answer["data"]["breakpoints"], [0, 1, 2, 2.875])
        b = _review([7, 7], (128, 128), 0)
        self.assertEqual(b["levels"], [7])
        self.assertFalse(b["continuous_lod"])

    def test_ellipse(self):
        dx, dy = [1/8, 0], [0, 1/32]
        for af, level in ((1, 5), (2, 4), (4, 3), (8, 2), (16, 1)):
            f = footprint(dx, dy, (256, 64), af)
            self.assertEqual([f[k] for k in ("major", "minor", "lod", "axis_lod")], [32, 2, level, 5])
        # 斜向秩一足迹，列长法与长轴法不同。最小层级和最大层级均截断。
        f = footprint([1, 1], [-1, -1], [4, 4], 4)
        self.assertEqual((f["major"], f["minor"], f["lod"]), (8, 0, 1))
        self.assertAlmostEqual(f["axis"][0], sqrt(.5))
        self.assertEqual(footprint([0, 0], [0, 0], [12, 10], 1)["lod"], 0)
        self.assertEqual(footprint([1, 0], [0, 1], [12, 10], 1)["lod"], 3)

    def test_perspective(self):
        clip = [(-1, -1, 0, 1), (2, -2, 0, 2), (-4, 4, 0, 4)]
        uv = [(0, 0), (1, 0), (0, 1)]
        p = probe_triangle(clip, uv, (8, 8), (2, 2))
        self.assertAlmostEqual(p["uv"][0], 2/11)
        self.assertAlmostEqual(p["uv"][1], 1/11)
        for axis, key in enumerate(("dx", "dy")):
            x, y = [1-axis, axis]
            right, left = [probe_triangle(clip, uv, (8, 8), (2+x*t, 2+y*t))["uv"] for t in (1e-5, -1e-5)]
            for deriv, a, b in zip(p[key], right, left):
                self.assertAlmostEqual(deriv, (a-b)/2e-5, places=9)

    def test_clipping_and_bounds(self):
        uv = [(0, 0), (1, 0), (0, 1)]
        clip = [(-1, -1, -2, 1), (1, -1, 0, 1), (-1, 1, 0, 1)]
        self.assertIsNone(probe_triangle(clip, uv, [8, 8], [.5, .5]))
        self.assertEqual(probe_triangle(clip, uv, [8, 8], [2, 2])["ndc_z"], -1)
        self.assertIsNone(project([(0, 0, 0, -1)]*3, uv, [8, 8]))
        self.assertIsNone(project([clip[1]]*3, uv, [8, 8]))
        # 顶点在眼后。穿越近平面的部分须在除以 w 前裁掉。
        poly, _ = project([(0, 2, -2, -1), *clip[1:]], uv, [8, 8])
        self.assertTrue(all(0 <= x <= 8 and 0 <= y <= 8 for x, y, *_ in poly))

    def test_clipped_shared_diagonals(self):
        clip = [(-1, -1.75, 0, 1), (1.5, -1.75, 0, 1), (1.5, 1.75, 0, 1), (-1, 1.75, 0, 1)]
        for faces in (((0, 2, 3), (0, 1, 2)), ((0, 1, 3), (1, 2, 3))):
            hits = []
            for face in faces:
                poly, _ = project([clip[i] for i in face], [(0, 0)]*3, (8, 8))
                hits.extend(8*y+x for y, start, end in spans(poly, (8, 8)) for x in range(start, end))
            self.assertEqual(sorted(hits), list(range(64)))

    def test_thin_and_nearly_horizontal(self):
        points = [(20.5, 20.50000000000017), (30.5, 20.500000000000284), (25.5, 32)]
        clip = [(x/32-1, y/32-1, 0, 1) for x, y in points]
        poly, _ = project(clip, [(0, 0)]*3, (64, 64))
        self.assertNotIn(20, {j for j, _, _ in spans(poly, (64, 64))})
        h = 2**-44
        coords = [(4.5, 4.5-h, 1), (36.5, 36.5-h, 2), (32.5, 32.5+h, 4)]
        clip = [((x/32-1)*w, (y/32-1)*w, z, w) for (x, y, w), z in zip(coords, (0, 1, 3))]
        uv = [(0, 0), (1, 0), (0, 1)]
        p = probe_triangle(clip, uv, (64, 64), (20.5, 20.5))
        self.assertAlmostEqual(p["uv"][0], 1/19)
        self.assertAlmostEqual(p["uv"][1], 4/19)

    def test_depth_and_coverage(self):
        def triangle(i, z, factor):
            points = [(-1, -1, z, 1), (1, -1, z, 1), (-1, 1, z, 1)]
            return i, points, [(0, 0), (factor, 0), (0, factor)], [(0, 0, -2)]*3

        a, b = triangle(0, .5, 1.), triangle(1, -.5, .25)
        args = (8, 8), (96, 64), 1, [(1, 1), (7, 7)]
        data = _summary([a, b], *args)
        self.assertEqual(data, _summary([b, a], *args))
        self.assertEqual(data["covered_pixels"], 28)
        self.assertEqual(data["raster_visits"], 56)
        self.assertEqual(data["lod_range"], [log2(3)]*2)
        self.assertEqual(data["samples"][0]["triangle"], 1)
        self.assertEqual(data["samples"][1], dict(pixel=[7, 7], hit=False))
        self.assertIsNone(_summary([], *args)["lod_range"])
        self.assertEqual(_summary([triangle(1, 0, 0)], *args)["degenerate_pixels"], 28)
        with self.assertRaises(QueryError):
            _summary([triangle(1, 0, float("inf"))], *args)
