"""连续采样域、固定排布和三角形边界极值的最小反例。"""

from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._atlas_islands import _encode
from test_atlas_edges import png


class ContinuousMath(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()/"atlas.png"

    def image(self, w, h, owners, rgb):
        self.path.write_bytes(png(w, h, bytes(rgb)))
        profile = inspect_stage(self.path, bytes(owners), w, h, 0)["profile"]
        return dict(path=str(self.path), profile=profile, levels=[0], filters=["BILINEAR"],
                    sample_domain="CONTINUOUS")

    def result(self, options, status, **kw):
        reply = bt.atlas_mipmaps(**dict(options, **kw))
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["data"]["status"], status, reply)
        return reply["data"]["results"][0]

    def test_quadratic_edge_and_probe_domain(self):
        tags = [0]*16
        tags[5], tags[10] = 1, 2
        rgb = [0]*48
        rgb[30] = 255
        opts = self.image(4, 4, tags, rgb)
        # 第一片在斜边 x+y=3.5 上混入红色 255(x-1.5)(y-1.5)，两端均为零。
        opts["triangles"] = [[[(1.5, 1.5), (2, 1.5), (1.5, 2)]],
                             [[(2.499, 2.499), (2.5, 2.5), (2.5, 2.499)]]]
        row = self.result(opts, "PASS", tolerance=16, probes=[[1.75, 1.75]])
        self.assertTrue(row["exact_color_peak"])
        self.assertEqual(row["max_error"], 255/16)
        self.assertEqual(row["worst"]["position"], [1.75, 1.75])
        self.assertEqual(row["samples"][0]["actual"], [255/16, 0, 0])
        self.assertEqual(row["max_foreign_weight"], 1/16)
        self.result(opts, "FAIL", tolerance=15)
        tri = opts["triangles"]
        for kwargs in (dict(probes=[[1.9, 1.9]]), dict(triangles=tri[:1]), dict(triangles=tri[::-1]),
                       dict(triangles=[[[[0, 0]]*3], tri[1]]), dict(filters=["NEAREST"])):
            self.assertFalse(bt.atlas_mipmaps(**dict(opts, **kwargs))["ok"])

    def test_float_peak_must_not_round_into_budget(self):
        opts = self.image(4, 1, [1, 2, 2, 2], [0, 0, 0]+[2, 0, 0]*3)
        self.result(opts, "PASS", tolerance=1, levels=[1])
        row = self.result(opts, "FAIL", tolerance=1, levels=[nextafter(1., 2.)], filters=["TRILINEAR"])
        self.assertEqual((row["max_error"], row["error_ceiling"]), (1., 2))

    def test_unknown_peak_and_stale_file(self):
        opts = self.image(4, 1, [1, 1, 2, 2], [4, 0, 0]+[5, 0, 0]*3)
        row = self.result(opts, "RISK")
        self.assertIsNone(row["max_error"])
        self.assertFalse(row["exact_color_peak"])
        self.result(opts, "PASS", tolerance=128)
        self.path.write_bytes(png(4, 1, bytes(12)))
        self.result(opts, "FAIL", tolerance=255)

    def test_island_and_foreign_contributions(self):
        opts = self.image(4, 1, [1, 1, 2, 2], [255, 0, 0]*4)
        profile = _encode(opts["profile"], bytes([1, 2, 3, 3]), [[1, 0], [1, 1], [2, 0]])
        row = self.result(opts, "PASS", profile=profile, probes=[[.75, .5], [1.75, .5]])
        self.assertEqual(row["samples"][0]["same_object_weight"], .25)
        self.assertEqual(row["samples"][1]["foreign_weight"], .25)
        self.assertEqual((row["max_error"], row["max_same_object_weight"], row["max_foreign_weight"]),
                         (0, .5, .5))
        # 相同颜色也不能掩盖按最坏对比度规划的风险。
        plan = bt.atlas_spacing(image_size=[4, 1], levels=[0], profile=profile, max_error=127,
                                sample_domain="CONTINUOUS")
        self.assertEqual(plan["data"]["fixed"]["status"], "REPACK")
        high = bt.atlas_spacing(image_size=[4, 1], levels=[0], profile=profile, max_error=128,
                                sample_domain="CONTINUOUS")
        self.assertEqual(high["data"]["fixed"]["minimum_margin_px"], 0)

    def test_fixed_filter_modes_and_minimum(self):
        opts = self.image(8, 4, [0]*9+[1]+[0]*4+[2]+[0]*17, [0]*96)
        plan = dict(image_size=[8, 4], levels=[0], filters=["BILINEAR"], max_error=0, profile=opts["profile"])
        self.assertEqual(bt.atlas_spacing(**plan)["data"]["margin_px"], 0)
        self.assertEqual(bt.atlas_spacing(**dict(plan, filters=["NEAREST"]),
                                          sample_domain="CONTINUOUS")["data"]["margin_px"], 0)
        result = bt.atlas_spacing(**plan, sample_domain="CONTINUOUS")["data"]
        self.assertEqual(result["margin_px"], 1)
        fixed = result["fixed"]
        self.assertEqual((fixed["status"], fixed["minimum_margin_px"]), ("EXPAND", 1))
        self.assertEqual(fixed["previous"]["error_bound"], 192)
        self.assertEqual(fixed["selected"]["error_bound"], 0)
        invalid = dict(opts["profile"], margin_px=2)
        reduced = bt.atlas_spacing(**dict(plan, profile=invalid), sample_domain="CONTINUOUS")["data"]["fixed"]
        self.assertEqual(reduced["status"], "REDUCE")
        self.assertEqual(reduced["current"]["reason"], "ATLAS_MARGIN_BORDER")

    def test_missing_reference(self):
        opts = self.image(4, 1, [1, 0, 0, 2], [0]*12)
        triangles = [[[(0, 0), (0, 1), (2, 0)]], [[(3, 0), (4, 1), (4, 0)]]]
        row = self.result(opts, "FAIL", triangles=triangles, tolerance=255)
        self.assertTrue(row["missing_reference"])
        self.assertIsNone(row["max_error"])
        fixed = bt.atlas_spacing(image_size=[4, 1], levels=[0], triangles=triangles,
                                 profile=opts["profile"], sample_domain="CONTINUOUS", max_error=255)
        self.assertEqual(fixed["data"]["fixed"]["status"], "REPACK")

    def test_options_and_legacy(self):
        base = dict(image_size=[128, 128], levels=[2.5])
        for kw in (dict(max_error=True), dict(max_error=1.5), dict(max_error=-1), dict(max_error=256),
                   dict(triangles=[]), dict(sample_domain="ANY")):
            self.assertFalse(bt.atlas_spacing(**base, **kw)["ok"])
        legacy = bt.atlas_spacing(**base)["data"]
        self.assertNotIn("max_error", legacy)
        self.assertEqual(legacy["results"][0]["reach_px"], [11, 11])
        self.assertIsNone(bt.atlas_spacing(image_size=[1024, 1024], levels=[6],
                                           max_error=0)["data"]["pack_args"])
        opts = self.image(2, 1, [1, 2], [255]*6)
        for kw in (dict(points=[[0, 0]]), dict(probes=[[0, 0]]*65), dict(probes=[[1, 1]]),
                   dict(probes=[[True, 0]]), dict(probes=[[.5, .5]], sample_domain="CENTER"),
                   dict(color_space="SRGB"), dict(compare_color_spaces=True)):
            self.assertFalse(bt.atlas_mipmaps(**dict(opts, **kw))["ok"])
