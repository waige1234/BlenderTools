"""非恒色连续峰值、临界容限、同布局多图和缩放搜索。"""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._atlas_islands import _encode
from test_atlas_edges import png
from test_uv_islands import pinned
from test_uv_overlap import rectangle, separate
from test_uv_pack import pack


class LocalError(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.maps = dict(image_size=[4, 1], levels=[0], sample_domain="CONTINUOUS")

    def image(self, name, labels, red):
        path = self.root.resolve()/(name+".png")
        raw = bytes(v for r in red for v in (r, 0, 0))
        path.write_bytes(png(4, 1, raw))
        return dict(path=str(path), profile=inspect_stage(path, bytes(labels), 4, 1, 0)["profile"])

    def local(self, source, tolerance, depth, **kw):
        opts = dict(levels=[1], filters=["TRILINEAR"], tolerance=tolerance, local_depth=depth,
                    sample_domain="CONTINUOUS")
        opts.update(kw)
        reply = bt.atlas_mipmaps(**source, **opts)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]["results"][0]

    def test_interior_peak(self):
        # t=(x-1)/2 的误差是 255t(1-t)/(2-t)。格角及中点都小于 43。
        image = self.image("saddle", [1, 1, 1, 2], [0, 0, 255, 255])
        peak = 255*(3-2*math.sqrt(2))
        intervals = []
        for depth in (0, 1, 3, 6):
            local = self.local(image, 43, depth)["local"]
            self.assertLessEqual(local["lower"], peak)
            self.assertGreaterEqual(local["upper"], peak)
            self.assertAlmostEqual(local["worst"]["error"], local["lower"])
            intervals.append(local["upper"]-local["lower"])
        self.assertEqual(intervals, sorted(intervals, reverse=True))
        self.assertLess(intervals[-1], .025)
        self.assertEqual(self.local(image, 43, 1)["status"], "RISK")
        self.assertEqual(self.local(image, 43, 3)["status"], "FAIL")
        self.assertEqual(self.local(image, 44, 6)["status"], "PASS")

    def test_rounding_and_legacy(self):
        image = self.image("threshold", [1, 2, 2, 2], [0, 2, 2, 2])
        raw = bytes([0, 0, 0, 2, 0, 0, 2, 0, 1, 2, 0, 0])
        path = Path(image["path"])
        path.write_bytes(png(4, 1, raw))
        image["profile"] = inspect_stage(path, bytes([1, 2, 2, 2]), 4, 1, 0)["profile"]
        self.assertNotIn("local", self.local(image, 1, None))
        self.assertEqual(self.local(image, 1, 1)["status"], "PASS")
        above = self.local(image, 1, 1, levels=[math.nextafter(1., 2.)])
        self.assertEqual(above["status"], "FAIL")
        self.assertGreater(above["local"]["upper"], 1)
        self.assertEqual(above["local"]["error_ceiling"], 2)

    def test_island_limit_and_nearest(self):
        image = self.image("regions", [1, 1, 2, 2], [200, 0, 40, 60])
        image["profile"] = _encode(image["profile"], bytes([1, 2, 3, 3]), [[1, 0], [1, 1], [2, 0]])
        limited = self.local(image, 64, 2, filters=["NEAREST"], limit=1)["local"]
        full = self.local(image, 64, 2, filters=["NEAREST"])["local"]
        self.assertEqual(limited["upper"], full["upper"])
        self.assertEqual(limited["lower"], 100)
        self.assertTrue(limited["truncated"])
        self.assertEqual((len(limited["regions"]), limited["region_count"]), (1, 3))
        self.assertEqual(limited["worst"]["same_object_weight"], .5)

    def test_domain_outside_triangle_not_counted(self):
        image = self.image("partial", [1, 1, 2, 2], [0, 10, 230, 255])
        parts = [[[(0, 0), (1.5, 0), (1.5, 1)]], [[(2.5, 0), (2.5, 1), (4, 1)]]]
        self.assertEqual(self.local(image, 0, 1, levels=[0])["status"], "FAIL")
        clipped = self.local(image, 0, 1, levels=[0], triangles=parts)
        self.assertEqual(clipped["local"]["upper"], 0)
        self.assertEqual(clipped["status"], "PASS")

    def test_candidate_selection(self):
        small = self.image("few", [1, 0, 0, 2], [8, 0, 0, 8])
        large = self.image("many", [1, 1, 2, 2], [20, 20, 55, 50])
        quiet = self.image("quiet", [1, 1, 2, 2], [20, 20, 25, 25])
        candidates = [dict(maps={"A": small, "B": small}), dict(maps={"A": quiet, "B": large})]

        def select(tolerance, **opts):
            reply = bt.atlas_spacing(**self.maps, max_error=tolerance, candidates=candidates, **opts)
            self.assertTrue(reply["ok"], reply)
            return reply["data"]["selection"]

        self.assertEqual(select(5)["index"], 0)
        self.assertEqual(select(20)["index"], 1)
        self.assertEqual(select(5, min_coverage=.6)["status"], "NO_MATCH")
        self.assertIsNone(select(0)["bake_args"])
        candidates.append(dict(maps={"A": quiet, "B": quiet}))
        self.assertEqual(select(20)["index"], 2)
        Path(quiet["path"]).write_bytes(png(4, 1, bytes(12)))
        stale = select(255)
        self.assertEqual(stale["index"], 0)
        self.assertEqual(stale["candidates"][1]["blockers"][0]["reason"], "FILE_CHANGED")

    def test_reject_incomparable_trials(self):
        a = self.image("first", [1, 1, 2, 2], [2, 3, 4, 1])
        b = self.image("other", [1, 2, 2, 2], [2, 3, 4, 1])
        first = dict(maps=dict(x=a))
        for cases in ([], [dict(maps={})], [first]*17, [dict(maps=dict(x=a, y=b))],
                      [first, dict(maps=dict(y=a))], [first, dict(maps=dict(x=b), triangles=[])],
                      [dict(maps=dict(x=dict(a, path="relative.png")))]):
            self.assertFalse(bt.atlas_spacing(**self.maps, candidates=cases, max_error=10)["ok"])
        for bad in (-1, 7, False, 1.5):
            reply = bt.atlas_mipmaps(**a, levels=[0], sample_domain="CONTINUOUS", local_depth=bad)
            self.assertFalse(reply["ok"])
        self.assertFalse(bt.atlas_mipmaps(**a, local_depth=0, levels=[0])["ok"])

    def test_risk_never_selected(self):
        image = self.image("interior", [1, 1, 1, 2], [0, 0, 255, 255])
        opts = dict(self.maps, levels=[1], max_error=44, candidates=[dict(maps=dict(texture=image))])
        self.assertEqual(bt.atlas_spacing(**opts, local_depth=1)["data"]["selection"]["status"], "NO_MATCH")
        self.assertEqual(bt.atlas_spacing(**opts, local_depth=6)["data"]["selection"]["index"], 0)


class OptimizePack(unittest.TestCase):
    def test_fixed_and_implicit_margin(self):
        first = pinned(separate(rectangle(.125, .125, .25, .5)), 0)
        second = pinned(separate(rectangle(.125, .125, .65, .8)))
        geos = {1: first, 2: second}
        args = dict(image_size=[128, 128])
        old, _ = pack(geos, **args, margin_px=9)
        plan, changes = pack(geos, **args, optimize=True, levels=[2.5], max_error=8)
        self.assertEqual(plan["blockers"], [])
        self.assertEqual(plan["margin_px"], 9)
        self.assertNotIn(1, changes)
        self.assertEqual(plan["optimization"]["baseline_scale"], old["scale"])
        self.assertGreater(plan["scale"], old["scale"])
        self.assertLessEqual(plan["optimization"]["steps"], 12)
        self.assertEqual(plan["pixel_after"]["status"], "PASS")
        manual = pack(geos, **args, optimize=True, margin_px=9)
        self.assertEqual(manual, (plan, changes))

    def test_options(self):
        valid = dict(object_uids=[1, 2], layer="Atlas", image_size=[128, 128], optimize=True,
                     levels=[2.5], max_error=8)
        for extra in (dict(optimize=1), dict(optimize=False), dict(image_size=None), dict(levels=None),
                      dict(margin_px=9), dict(max_error=False), dict(max_error=None), dict(levels=[6])):
            self.assertEqual(bt.plan_uv_pack(**dict(valid, **extra))["error"]["code"], "INVALID_ARGUMENT")
