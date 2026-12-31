"""解析方向峰值、量化临界点与跨单位的排布选择。"""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._atlas_islands import _encode
from test_atlas_edges import png


class ContinuousAngles(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.opts = dict(levels=[1], filters=["TRILINEAR"], color_space="NORMAL",
                         sample_domain="CONTINUOUS", normal_tolerance_degrees=5)
        self.budget = dict(image_size=[4, 1], levels=[0], sample_domain="CONTINUOUS", max_error=10)

    def image(self, name, colors, labels=(1, 1, 2, 2)):
        path = self.folder.resolve()/(name+".png")
        path.write_bytes(png(4, 1, bytes(v for color in colors for v in color)))
        return dict(path=str(path), profile=inspect_stage(path, bytes(labels), 4, 1, 0)["profile"])

    def row(self, source, **kw):
        result = bt.atlas_mipmaps(**source, **(self.opts | kw))
        self.assertTrue(result["ok"], result)
        row, = result["data"]["results"]
        self.assertEqual(row["status"], result["data"]["status"])
        return row

    def peak(self):
        # 一级的两个完整块方向正交，后一块仅一半归属首件。误差为 atan(z)-atan(z/2)。
        return self.image("peak", [(191, 63, 127), (192, 64, 128), (191, 191, 191), (191, 191, 191)],
                          (1, 1, 1, 2))

    def test_interior_maximum(self):
        source = self.peak()
        maximum = math.degrees(math.atan(math.sqrt(2)/4))
        for depth, budget, expected in [(3, 19.4, "RISK"), (6, 19.4, "FAIL"), (6, 19.5, "PASS")]:
            row = self.row(source, local_depth=depth, normal_tolerance_degrees=budget)
            peak = row["angle"]
            self.assertEqual(row["status"], expected)
            self.assertLessEqual(peak["lower_degrees"], maximum)
            self.assertGreaterEqual(peak["upper_degrees"], maximum)
            self.assertAlmostEqual(peak["worst"]["angle_degrees"], peak["lower_degrees"])
        self.assertLess(peak["upper_degrees"]-peak["lower_degrees"], .02)
        point = [1+2/(1+127*math.sqrt(3)/256), .5]
        row = self.row(source, local_depth=0, normal_tolerance_degrees=19.47, probes=[point])
        self.assertAlmostEqual(row["samples"][0]["angle_degrees"], maximum)
        self.assertEqual(row["status"], "FAIL")

    def test_invalid_or_unresolved_direction(self):
        flat = self.image("center", [(128, 127, 128)]*4)
        row = self.row(flat, normal_tolerance_degrees=180, probes=[[.5, .5]])
        self.assertEqual(row["status"], "FAIL")
        self.assertIsNone(row["samples"][0]["angle_degrees"])
        self.assertIsNotNone(row["angle"]["invalid"])
        # 长度在非二分位置 x=5/3 和 7/3 恰好碰到量化界，180° 预算也不能通过。
        clip = self.image("clip", [(160, 96, 128)]*2+[(96, 160, 128), (32, 224, 128)], (1, 1, 1, 2))
        row = self.row(clip, normal_tolerance_degrees=180)
        self.assertFalse(row["angle"]["length_certified"])
        self.assertIn(row["status"], ("RISK", "FAIL"))

    def test_opposite_convention(self):
        source = self.image("tangent", [(255, 255, 127), (254, 254, 128)]*2)
        opts = dict(normal_y="POS_Y", receiver_y="NEG_Y", probes=[[1, .5]])
        row = self.row(source, normal_tolerance_degrees=90, **opts)
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["angle"]["upper_degrees"], 0)
        self.assertEqual(row["convention"]["lower_degrees"], 90)
        self.assertEqual(row["samples"][0]["received_degrees"], 90)
        self.assertEqual(self.row(source, normal_tolerance_degrees=math.nextafter(90., 0.), **opts)["status"], "FAIL")
        row = self.row(source, **(opts | dict(receiver_y="POS_Y")))
        self.assertEqual(row["samples"][0]["convention_degrees"], 0)
        self.assertEqual(row["status"], "PASS")

    def test_island_probes_and_triangle_domain(self):
        source = self.image("pair", [(250, 130, 180)]*2+[(130, 250, 180)]*2)
        source["profile"] = _encode(source["profile"], bytes([1, 2, 3, 3]), [[1, 0], [1, 1], [2, 0]])
        nearest = self.row(source, filters=["NEAREST"], probes=[[.125, .5]], limit=1)
        self.assertTrue(nearest["angle"]["truncated"])
        self.assertEqual(len(nearest["angle"]["regions"]), 1)
        self.assertEqual(nearest["samples"][0]["same_object_weight"], .5)
        source = self.image("pair", [(250, 130, 180)]*2+[(130, 250, 180)]*2)
        triangles = [[[(0, 0), (1.5, 0), (1.5, 1)]], [[(2.5, 0), (2.5, 1), (4, 1)]]]
        self.assertEqual(self.row(source, levels=[0])["status"], "FAIL")
        result = self.row(source, levels=[0], triangles=triangles, normal_tolerance_degrees=0)
        self.assertEqual(result["angle"]["upper_degrees"], 0)
        self.assertEqual(result["status"], "PASS")

    def select(self, cases, rule, **kw):
        result = bt.atlas_spacing(**(self.budget | kw), normal_maps={"N": rule}, candidates=cases)
        self.assertTrue(result["ok"], result)
        return result["data"]["selection"]

    def test_joint_selection_and_same_area(self):
        ao = self.image("ao", [(120,)*3]*2+[(138,)*3]*2)
        noisier = self.image("dark", [(120,)*3]*2+[(150,)*3]*2)
        flat = self.image("flat", [(128, 128, 255)]*4)
        tilted = self.image("slope", [(128, 128, 255)]*2+[(144, 128, 255)]*2)
        cases = [dict(maps=dict(AO=ao, N=flat)), dict(maps=dict(AO=flat, N=tilted)),
                 dict(maps=dict(AO=noisier, N=flat))]
        self.assertEqual(self.select(cases, 5)["index"], 1)
        # 约 3.59° 在两档都达标，但占 3.9° 的比例大于另一方案的 9/10。
        choice = self.select(cases, 3.9)
        self.assertEqual((choice["index"], choice["eligible_count"]), (0, 2))
        self.assertEqual(self.select(cases, 0)["index"], 0)
        self.assertEqual(self.select(cases, 0, max_error=0)["status"], "NO_MATCH")
        report = self.select(cases, dict(tolerance_degrees=0, normal_y="POS_Y", receiver_y="NEG_Y"))
        self.assertEqual(report["status"], "NO_MATCH")
        self.assertIn("received", report["candidates"][0]["maps"]["N"]["peaks"])
        Path(flat["path"]).write_bytes(Path(tilted["path"]).read_bytes())
        trial = self.select(cases[:1], 180)["candidates"][0]
        self.assertFalse(trial["eligible"])
        self.assertIn({"map": "N", "reason": "FILE_CHANGED"}, trial["blockers"])

    def test_risk_and_area_block_selection(self):
        candidate = dict(maps={"N": self.peak()})
        self.assertEqual(self.select([candidate], 19.4, levels=[1])["status"], "NO_MATCH")
        small = self.image("small", [(128, 128, 255), (0,)*3, (0,)*3, (128, 128, 255)], (1, 0, 0, 2))
        self.assertEqual(self.select([dict(maps={"N": small})], 180, min_coverage=.75)["status"], "NO_MATCH")

    def test_obtuse_upper_bound_independent_of_homogeneous_scale(self):
        from BlenderTools._atlas_angles import _cap
        pairs = [((10, 0, 0), (-5, 8, 0)), ((9, 1, 0), (-6, 8, 1))]
        high = _cap(pairs)
        self.assertLess(high, 130)
        self.assertGreater(high, 120)
        a, b = pairs[1]
        self.assertEqual(_cap([pairs[0], (tuple(v << 56 for v in a), tuple(v << 56 for v in b))]), high)

    def test_antipodal_and_tiny_angle(self):
        source = self.image("opposite", [(128, 255, 128), (127, 255, 127)]*2)
        y = dict(normal_y="POS_Y", receiver_y="NEG_Y")
        peak = self.row(source, normal_tolerance_degrees=180, **y)
        self.assertEqual(peak["received"]["lower_degrees"], 180)
        self.assertEqual(peak["status"], "PASS")
        self.assertEqual(self.row(source, normal_tolerance_degrees=179.999, **y)["status"], "FAIL")
        tiny = self.image("tiny", [(128, 128, 255)]*2+[(129, 128, 255)]*2)
        row = self.row(tiny, levels=[math.nextafter(0., 1.)], normal_tolerance_degrees=0, filters=["TRILINEAR"],
                       triangles=[[[(0, 0), (1.5, 0), (1.5, 1)]], [[(2.5, 0), (2.5, 1), (4, 1)]]])
        self.assertNotEqual(row["status"], "PASS")

    def test_validation(self):
        source = self.peak()
        for opt in (dict(normal_reference="SOURCE"), dict(tolerance=1), dict(normal_y="POS_Y")):
            self.assertFalse(bt.atlas_mipmaps(**source, **self.opts, **opt)["ok"])
        for rule in ({"N": -1}, {"N": 181}, {"N": True}, {"N": float("nan")}, {"absent": 5},
                     {"N": {"tolerance_degrees": 1, "normal_y": "POS_Y"}}, {"N": {"degrees": 1}}, {}):
            self.assertFalse(bt.atlas_spacing(**self.budget, candidates=[dict(maps={"N": source})],
                                              normal_maps=rule)["ok"])
        self.assertFalse(bt.atlas_spacing(**self.budget, normal_maps={"N": 5})["ok"])
