"""层间内部峰、整数分段、连续判定与获选方案保护。"""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from test_atlas_edges import png
from test_uv_islands import pinned
from test_uv_overlap import rectangle, separate
from test_uv_pack import pack


class LodIntervals(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.opts = dict(sample_domain="CONTINUOUS", filters=["TRILINEAR"], continuous_lod=True, levels=[0, 1])
        self.ao = self.image("ao", (0,)*3, (255,)*3)
        self.normal = self.image("normal", (159,)*3, (160, 32, 96))

    def image(self, name, first, second, size=2):
        # 两件在相同 x 处颜色完全相同。细层纵向混合无色差，粗层均值也相同。
        path = self.folder/(name+".png")
        row = bytes(first)*(size//2)+bytes(second)*(size//2)
        labels = bytes([1])*(size*size//2)+bytes([2])*(size*size//2)
        path.write_bytes(png(size, size, row*size))
        return dict(path=str(path), profile=inspect_stage(path, labels, size, size, 0)["profile"])

    def read(self, source, **opts):
        reply = bt.atlas_mipmaps(**source, **(self.opts | opts))
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def test_ao_interior(self):
        ends = self.read(self.ao, continuous_lod=False, tolerance=20, local_depth=3)
        self.assertEqual(ends["status"], "PASS")
        # x=y=0.5 时误差为 127.5 t(1-t)/(2-t)，峰值在 t=2-sqrt(2)。
        peak = 127.5*(3-2*math.sqrt(2))
        for depth, tolerance, outcome in ((0, 20, "RISK"), (1, 20, "FAIL"), (4, 22, "PASS")):
            data = self.read(self.ao, local_depth=depth, tolerance=tolerance)
            self.assertEqual(data["status"], outcome)
            local = data["results"][0]["local"]
            self.assertLessEqual(local["lower"], peak)
            self.assertGreaterEqual(local["upper"], peak)
            if depth:
                self.assertTrue(0 < local["worst"]["level"] < 1)
        row = self.read(self.ao, probes=[[.5, .5, 2-math.sqrt(2)]], local_depth=0)["results"][0]
        self.assertAlmostEqual(row["samples"][0]["error"], peak)
        self.assertEqual(row["status"], "FAIL")

    def test_normal_interior_and_extra_breakpoints(self):
        opts = dict(color_space="NORMAL", normal_tolerance_degrees=19.5, local_depth=4)
        self.assertEqual(self.read(self.normal, continuous_lod=False, **opts)["status"], "PASS")
        peak = math.degrees(math.atan(math.sqrt(2)/4))
        data = self.read(self.normal, **opts)
        self.assertEqual(data["status"], "RISK")
        angle = data["results"][0]["angle"]
        self.assertLessEqual(angle["lower_degrees"], peak)
        self.assertGreaterEqual(angle["upper_degrees"], peak)
        self.assertTrue(0 < angle["worst"]["level"] < 1)
        split = self.read(self.normal, levels=[1, .625, 0, .375, .875], **opts)
        self.assertEqual(split["status"], "PASS")
        self.assertEqual(split["breakpoints"], [0, .375, .625, .875, 1])
        self.assertEqual(self.read(self.normal, color_space="NORMAL", normal_tolerance_degrees=16)["status"], "FAIL")

    def test_shared_endpoint_and_scales(self):
        source = self.image("four", (0,)*3, (255,)*3, size=4)
        probes = [[.5, .5, lod] for lod in (.875, 1, 1.125, 1.625, 2)]
        data = self.read(source, levels=[2, .875, 1.125], probes=probes)
        self.assertEqual(data["breakpoints"], [.875, 1, 1.125, 2])
        rows = data["results"]
        self.assertEqual([v["level_range"] for v in rows], [[.875, 1], [1, 1.125], [1.125, 2]])
        self.assertEqual([len(v["samples"]) for v in rows], [1, 1, 3])
        samples = [s for row in rows for s in row["samples"]]
        for sample, (x, y, lod) in zip(samples, probes, strict=True):
            q = self.read(source, levels=[lod], continuous_lod=False, probes=[[x, y]])
            expected = q["results"][0]["samples"][0]
            self.assertEqual(sample, dict(expected, level=lod))
        self.assertGreater(rows[-1]["local"]["lower"], 21)

    def test_invalid_direction_between_valid_endpoints(self):
        source = self.image("vanish", (191,)*3, (0,)*3)
        # 在第一个像素内，细层指向正对角线，粗层指向负对角线。
        triangles = [[[(0, 0), (2, 0), (2, .1)]], [[(0, 2), (2, 2), (2, 1.9)]]]
        result = self.read(source, color_space="NORMAL", normal_tolerance_degrees=180,
                           triangles=triangles, probes=[[.5, .01, 127/191]])
        self.assertEqual(result["status"], "FAIL")
        row = result["results"][0]
        self.assertIsNone(row["samples"][0]["angle_degrees"])
        self.assertFalse(row["angle"]["length_certified"])

    def test_selection_needs_all_intervals_and_maps(self):
        plain = self.image("plain", (128, 128, 255), (128, 128, 255))
        options = dict(self.opts, image_size=[2, 2], max_error=20, normal_maps={"N": 16},
                       candidates=[dict(maps={"AO": self.ao, "N": self.normal})])

        def select(**kwargs):
            reply = bt.atlas_spacing(**(options | kwargs))
            self.assertTrue(reply["ok"], reply)
            return reply["data"]["selection"]

        self.assertEqual(select(continuous_lod=False)["status"], "SELECTED")
        for budget in [{}, dict(max_error=22), dict(normal_maps={"N": 20}), dict(local_depth=0)]:
            report = select(**budget)
            self.assertEqual(report["status"], "NO_MATCH")
            self.assertIsNone(report["index"])
            self.assertIsNone(report["bake_args"])
        self.assertEqual(select(local_depth=4, max_error=22, normal_maps={"N": 20})["status"], "SELECTED")
        more = options["candidates"]+[dict(maps={"AO": plain, "N": plain})]
        self.assertEqual(select(candidates=more)["index"], 1)
        Path(plain["path"]).write_bytes(Path(self.ao["path"]).read_bytes())
        self.assertEqual(select(candidates=more)["status"], "NO_MATCH")

    def test_inserted_integers_not_counted_against_input_limit(self):
        source = self.image("many", (128,)*3, (128,)*3, size=4)
        levels = [i/32 for i in range(22)]+[2]
        result = bt.atlas_spacing(**(self.opts | dict(levels=levels)), image_size=[4, 4], max_error=0,
                                  candidates=[dict(maps={"AO": source})])
        self.assertTrue(result["ok"], result)
        selection = result["data"]["selection"]
        self.assertEqual(len(selection["breakpoints"]), 24)
        self.assertEqual(len(selection["candidates"][0]["maps"]["AO"]["intervals"]), 23)

    def test_interval_pack(self):
        first = pinned(separate(rectangle(.125, .125, .25, .5)), 0)
        second = pinned(separate(rectangle(.125, .125, .65, .8)))
        geos = {1: first, 2: second}
        opts = dict(image_size=[128, 128], levels=[1.75, 2.5], continuous_lod=True, max_error=8)
        data = bt.atlas_spacing(**opts, sample_domain="CONTINUOUS")["data"]
        self.assertEqual(data["breakpoints"], [1.75, 2, 2.5])
        self.assertEqual(data["margin_px"], 9)
        plan, changed = pack(geos, optimize=True, **opts)
        self.assertEqual(plan["margin_px"], data["margin_px"])
        self.assertNotIn(1, changed)

    def test_subpixel_triangle_membership(self):
        path = self.folder/"edge.png"
        path.write_bytes(png(4, 1, bytes((0, 0, 0, 0, 0, 0, 100, 100, 100, 255, 255, 255))))
        profile = inspect_stage(path, bytes([1, 0, 2, 2]), 4, 1, 0)["profile"]
        source = dict(path=str(path), profile=profile)
        def strip(a, b):
            return [[(a, 0), (b, 0), (b, 1)], [(a, 0), (b, 1), (a, 1)]]
        point = [[1.125, .5, .625]]
        self.assertFalse(bt.atlas_mipmaps(**source, **self.opts, probes=point)["ok"])
        triangles = [strip(0, 1.25), strip(2, 4)]
        result = self.read(source, triangles=triangles, probes=point)
        self.assertEqual(result["results"][0]["samples"][0]["member"], 0)
        for x, lo in ((1.625, 2), (1.25, 1.25)):
            # 第一种未命中任何三角形。第二种改为两件共点，采样点归属有歧义。
            other = strip(lo, 4) if lo == 2 else strip(2, 4)+[[(1.25, .5), (2, .55), (2, .6)]]
            reply = bt.atlas_mipmaps(**source, **self.opts, triangles=[triangles[0], other],
                                     probes=[[x, .5, .5]])
            self.assertEqual(reply["error"]["details"]["parameter"], "probes")

    def test_arguments(self):
        for opt in [dict(continuous_lod=1), dict(sample_domain="CENTER"), dict(levels=[1]),
                    dict(filters=["BILINEAR"]), dict(filters=["TRILINEAR", "BILINEAR"])]:
            args = self.opts | opt
            self.assertFalse(bt.atlas_mipmaps(**self.ao, **args)["ok"])
            self.assertFalse(bt.atlas_spacing(image_size=[2, 2], **args)["ok"])
        for point in ([.5, .5], [1, 1, True], [1, 1, 1.001], [1, 1, float("nan")]):
            self.assertFalse(bt.atlas_mipmaps(**self.ao, **self.opts, probes=[point])["ok"])
        reply = bt.plan_uv_pack(object_uids=[1, 2], layer="Atlas", continuous_lod=True)
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
