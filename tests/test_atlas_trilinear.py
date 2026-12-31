"""独立展开两个 LOD 的纹素权重，核对混合、sRGB 及法线方向。"""

from math import floor, isclose
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from test_atlas_edges import png


def weights(x, y, width, height, lod):
    """参考实现按坐标算双线性权重后，直接分配给基础图中每个纹素。"""
    out = {}
    for level in (floor(lod), floor(lod)+1):
        sx, sy = min(2**level, width), min(2**level, height)
        u, v = (x+.5)/sx-.5, (y+.5)/sy-.5
        for i in (floor(u), floor(u)+1):
            for j in (floor(v), floor(v)+1):
                w = (1-abs(u-i))*(1-abs(v-j))*(1-abs(lod-level))/(sx*sy)
                a = min(max(i, 0)*sx, width-sx)
                b = min(max(j, 0)*sy, height-sy)
                for row in range(b, b+sy):
                    for col in range(a, a+sx):
                        k = row*width+col
                        out[k] = out.get(k, 0)+w
    return out


class Filtering(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name).resolve()/"map.png"
        self.make(4, 1, [1, 1, 2, 2], [[255, 0, 0]]*2+[[0, 255, 0]]*2)

    def make(self, w, h, tags, colors):
        rgb = bytes(v for pixel in colors for v in pixel)
        self.path.write_bytes(png(w, h, rgb))
        self.args = dict(path=str(self.path), profile=inspect_stage(self.path, bytes(tags), w, h, 0)["profile"],
                         levels=[.5], filters=["TRILINEAR"], points=[[1, 0]])

    def call(self, **kwargs):
        return bt.atlas_mipmaps(**{**self.args, **kwargs})

    def row(self, **kwargs):
        resp = self.call(**kwargs)
        self.assertTrue(resp["ok"], resp)
        return resp["data"]["results"][0]

    def test_interpolate_before_rounding(self):
        t = self.row()
        self.assertEqual((t["size"], t["upper_size"], t["blend"]), ([4, 1], [2, 1], .5))
        self.assertEqual(t["samples"][0]["actual"], [223, 32, 0])
        self.assertEqual(t["samples"][0]["foreign_weight"], .125)
        self.assertEqual(t["samples"][0]["owner_only"], [255, 0, 0])
        for level in [0, 1, 2]:
            linear = self.row(levels=[level], filters=["BILINEAR"])
            tri = self.row(levels=[level])
            for key in ["risk_pixels", "contaminated_pixels", "max_error", "foreign_pixels"]:
                self.assertEqual(linear[key], tri[key])
            self.assertEqual(tri["samples"][0]["actual"], linear["samples"][0]["actual"])

    def test_axis_weights_and_clamp(self):
        rng = random.Random(371)
        for w, h in [(1, 8), (8, 2), (8, 8), (4, 8)]:
            tags = [rng.randint(1, 3) for _ in range(w*h)]
            tags[:3] = [1, 2, 3]
            colors = [[rng.randrange(256) for j in range(3)] for i in tags]
            self.make(w, h, tags, colors)
            points = [(i % w, i//w) for i in range(w*h)]
            for lod in [.25, .75, 1.5, 2.25, 2.75]:
                row = self.row(levels=[lod], points=points)
                for i, sample in enumerate(row["samples"]):
                    ws = weights(*points[i], w, h, lod)
                    for key in ["actual", "owner_only"]:
                        ids = [k for k in ws if key == "actual" or tags[k] == tags[i]]
                        norm = sum(ws[k] for k in ids)
                        rgb = [int(.5+sum(colors[k][v]*ws[k] for k in ids)/norm) for v in range(3)]
                        self.assertEqual(sample[key], rgb)
                    self.assertTrue(isclose(sample["foreign_weight"], 1-norm, abs_tol=1e-12))

    def test_color_space_changes_inside_one_member(self):
        self.make(4, 1, [1, 1, 2, 2], [[0]*3, [255]*3, [6]*3, [10]*3])
        row = self.row(levels=[1], filters=["NEAREST"], compare_color_spaces=True,
                       color_space="SRGB", points=[[0, 0], [2, 0]])
        a, b = row["samples"]
        self.assertEqual((a["raw"], a["actual"], a["space_error"]), ([128]*3, [188]*3, 60))
        self.assertEqual((b["raw"], b["srgb"]), ([8]*3, [8]*3))
        self.assertEqual((row["risk_pixels"], row["space_error_pixels"], row["status"]), (0, 2, "RISK"))
        self.assertEqual(row["space_worst"]["pixel"], [0, 0])
        self.assertEqual(self.row(levels=[0], color_space="SRGB", compare_color_spaces=True)["status"], "PASS")

    def test_angle_not_code_distance(self):
        self.make(2, 1, [1, 2], [[255, 128, 128], [128, 255, 128]])
        opts = dict(levels=[1], color_space="NORMAL", tolerance=255)
        row = self.row(**opts)
        self.assertAlmostEqual(row["max_angle_degrees"], 44.775, delta=.01)
        self.assertEqual((row["rgb_error_pixels"], row["contaminated_pixels"]), (0, 2))
        self.assertEqual(self.row(**opts, normal_tolerance_degrees=46)["status"], "RISK")
        self.assertEqual(row["samples"][0]["source"], [128, 255, 128])
        self.make(2, 1, [1, 2], [[255, 128, 128], [0, 127, 127]])
        row = self.row(**opts, normal_tolerance_degrees=180)
        self.assertIsNone(row["angle_worst"]["angle_degrees"])
        self.assertEqual(row["invalid_normals"], 2)
        self.assertEqual(row["status"], "FAIL")

    def test_source_reference_includes_same_island(self):
        self.make(4, 1, [1, 1, 2, 2], [[255, 128, 128], [128, 255, 128]]+[[128, 128, 255]]*2)
        opts = dict(levels=[1], filters=["NEAREST"], color_space="NORMAL")
        self.assertEqual(self.row(**opts)["status"], "PASS")
        row = self.row(**opts, normal_reference="SOURCE")
        self.assertEqual((row["risk_pixels"], row["contaminated_pixels"]), (0, 2))
        self.assertGreater(row["angle_worst"]["angle_degrees"], 44)

    def test_island_direction_and_padded_donors(self):
        from BlenderTools._atlas_islands import _encode
        tags = bytearray(16*8)
        labels = bytearray(len(tags))
        colors = bytearray(len(tags)*3)
        for j, (x, member) in enumerate([(2, 1), (5, 1), (13, 2)]):
            labels[16*3+x] = j+1
            tags[16*3+x] = member
            for y in (2, 3, 4):
                for i in (x-1, x, x+1):
                    colors[3*(y*16+i)+j] = 255
        self.path.write_bytes(png(16, 8, colors))
        plain = inspect_stage(self.path, tags, 16, 8, 1)["profile"]
        profile = _encode(plain, labels, [[1, 0], [1, 7], [2, 0]])
        points = [[2, 3], [5, 3]]
        row = self.row(profile=profile, points=points, levels=[1.5])
        self.assertEqual(row["same_object_pixels"], 2)
        self.assertEqual(row["foreign_pixels"], 0)
        self.assertEqual(row["pair_count"], 2)
        self.assertEqual([(r["member"], r["island"], r["other_island"], r["pixels"])
                          for r in row["island_pairs"]], [(0, 0, 7, 1), (0, 7, 0, 1)])
        self.assertEqual(row["samples"][0]["owner_only"], [255, 0, 0])
        self.assertEqual(row["samples"][1]["other_islands"], [0])
        self.assertTrue(row["samples"][0]["same_object_weight"] > 0)
        old = self.row(profile=plain, points=points, levels=[1.5])
        self.assertNotIn("same_object_pixels", old)
        self.assertEqual(old["samples"][0]["actual"], row["samples"][0]["actual"])
        self.assertNotEqual(old["samples"][0]["owner_only"], row["samples"][0]["owner_only"])
        limited = self.row(profile=profile, points=points, levels=[1.5], limit=1)
        self.assertTrue(limited["pairs_truncated"])
        self.assertEqual(len(limited["island_pairs"]), 1)

    def test_invalid_and_batch(self):
        for change in (dict(color_space="XYZ"), dict(compare_color_spaces=1),
                       dict(color_space="NORMAL", compare_color_spaces=True),
                       dict(normal_reference="SOURCE"), dict(normal_tolerance_degrees=0),
                       dict(color_space="NORMAL", normal_tolerance_degrees=float("nan")),
                       dict(filters=["BILINEAR"]), dict(points=[[4, 0]]), dict(levels=[2.01]),
                       dict(levels=[float("inf")]), dict(points=[[False, 0]]),
                       dict(points=[[0, 0]]*65), dict(profile=dict(self.args["profile"], islands={}))):
            self.assertEqual(self.call(**change)["error"]["code"], "INVALID_ARGUMENT")
        data = bt.batch([dict(tool="atlas_mipmaps", args=self.args)])["results"][0]["data"]
        self.assertEqual(data, self.call()["data"])
        self.assertIn("TRILINEAR", bt.help("atlas_mipmaps")["filters"])
        self.make(4, 1, [1, 0, 2, 2], [[128]*3]*4)
        self.assertEqual(self.call()["error"]["code"], "INVALID_ARGUMENT")
