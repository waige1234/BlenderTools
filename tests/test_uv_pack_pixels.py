"""离线核对单块图集的像素约束和岛内重叠保护。"""

import math
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._uv_pack_layout import pixel_clearance, read_checks
from BlenderTools._uv_self_overlap import inspect_self
from test_uv import geometry
from test_uv_islands import pinned
from test_uv_overlap import rectangle, separate
from test_uv_pack import moved, pack


class PixelPackTests(unittest.TestCase):
    def test_input(self):
        args = dict(object_uids=[1, 2], layer="Atlas")
        for size, p in ((None, 1), ([64, 64], None), ([True, 64], 1), ((2048, 2049), 1),
                        ((32, 0), 1), (64, 1), ((64, 64), True), ([8, 8], -1), ([64, 64], 65),
                        ([8, 8], 1.0), ([64], 1), ([8, 8, 1], 2)):
            reply = bt.plan_uv_pack(**args, image_size=size, margin_px=p)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT", (size, p))
        reply = bt.plan_uv_pack(**args, margin=.25, image_size=[32, 32], margin_px=1)
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        for p in (0, 64):
            run = bt._prepare("plan_uv_pack", dict(args, image_size=(2048, 2048), margin_px=p))
            self.assertEqual(run.spec["image_size"], [2048, 2048])
        self.assertNotIn("margin_px", bt._prepare("plan_uv_pack", args).spec)

    def test_exact_pixel_edges_and_no_allowance_leak(self):
        a, b, c = (1, 0), (2, 0), (2, 1)
        boxes = {a: (.125, .125, .25, .25), b: (.3125, .125, .5, .25)}
        v = pixel_clearance(boxes, set(), [64, 16], 2)
        self.assertEqual((v["status"], v["min_border_px"], v["min_gap_px"]), ("PASS", 2, 4))
        boxes[b] = (math.nextafter(.3125, 0), .125, .5, .25)
        self.assertEqual(pixel_clearance(boxes, set(), [64, 16], 2)["status"], "FAIL")
        boxes[b] = boxes[a]
        v = pixel_clearance(boxes, {(b, a)}, [64, 16], 2)
        self.assertIsNone(v["min_gap_px"])
        self.assertEqual(v["status"], "PASS")
        boxes[c] = (.26, .125, .4, .25)
        v = pixel_clearance(boxes, {(a, b)}, [64, 16], 2, limit=1, fixed={b, c})
        self.assertEqual((v["conflict_total"], v["protected_conflicts"]), (2, 1))
        self.assertTrue(v["truncated"] and v["conflicts"][0]["protected"])
        self.assertEqual(v["conflicts"][0]["islands"], [list(b), list(c)])

    def test_budget_and_bad_boxes_never_pass(self):
        boxes = {(1, 0): (0., 0., .5, .5), (2, 0): (.5, .5, 1., 1.)}
        self.assertEqual(pixel_clearance(boxes, set(), [32, 32], 0)["status"], "PASS")
        v = pixel_clearance(boxes, set(), [32, 32], 0, budget=[2])
        self.assertTrue(v["budget_exhausted"])
        self.assertFalse(v["complete"])
        self.assertIsNone(v["conflict_total"])
        for invalid in ({}, {(1, 0): (0., 0., math.inf, 1.)}, {(1, 0): (.25, 0., .25, 1.)}):
            self.assertEqual(pixel_clearance(invalid, set(), [32, 32], 0)["status"], "INCOMPLETE")

    def test_frozen_islands_are_checked_on_both_axes(self):
        mesh = pinned(separate(rectangle(.0625, .0625, .875, .875), rectangle(.3125, .125, .1875, .125),
                               rectangle(.125, .125, .125, .125)), 8)
        geos = {1: mesh, 2: mesh}
        allowed = [[[1, i], [2, i]] for i in (1, 2)]
        for size, p, kind in (([32, 64], 2, "GAP"), ([128, 16], 3, "BORDER")):
            data, changes = pack(geos, allow_pairs=allowed, image_size=size, margin_px=p, limit=1)
            self.assertEqual(data["blockers"], ["PROTECTED_MARGIN"])
            self.assertEqual(data["pixel_before"]["conflicts"][0]["kind"], kind)
            self.assertFalse(changes)
        for size, p in (([64, 32], 2), ([64, 128], 2), ([128, 64], 3), ([128, 32], 4)):
            options = dict(allow_pairs=allowed, image_size=size, margin_px=p)
            data, changes = pack(geos, **options)
            self.assertFalse(data["blockers"])
            final = data["pixel_after"]
            self.assertGreaterEqual(final["min_border_px"], p)
            self.assertGreaterEqual(final["min_gap_px"], 2*p)
            self.assertEqual(data["border_uv"], [p/n for n in size])
            self.assertEqual(data["gap_uv"], [2*p/n for n in size])
            self.assertTrue(all(set(updates) == set(range(4)) for updates in changes.values()))
            actual = moved(geos, changes)
            spec = bt._prepare("plan_uv_pack", dict(object_uids=[1, 2], layer="Atlas", **options)).spec
            self.assertEqual(read_checks(actual, spec)["pixel"], final)
            self.assertFalse(pack(actual, **options)[1])

    def test_pixel_zero_and_legacy_fixed_border(self):
        a = pinned(separate(rectangle(0, 0, .25, .25)), 0)
        b = pinned(separate(rectangle(.25, 0, .25, .25)), 0)
        geos = {1: a, 2: b}
        self.assertFalse(pack(geos, margin=.2)[0]["blockers"])
        self.assertFalse(pack(geos, image_size=[8, 8], margin_px=0)[0]["blockers"])
        self.assertEqual(pack(geos, image_size=[8, 8], margin_px=1)[0]["blockers"], ["PROTECTED_MARGIN"])
        a.pins[0] = b.pins[0] = False
        self.assertEqual(pack(geos, image_size=[8, 8], margin_px=4)[0]["blockers"], ["NO_SPACE"])

    def test_self_overlap_blocks_before_and_after(self):
        a = pinned(geometry([(0, 1, 2), (2, 1, 3)],
                            [(0, 0), (1, 0), (0, 1), (0, 1), (1, 0), (0, 0)]))
        b = pinned(separate(rectangle(0, 0)))
        data, changes = pack({1: a, 2: b})
        self.assertFalse(changes)
        self.assertIn("SELF_OVERLAP", data["blockers"])
        self.assertEqual(data["self_before"]["items"][0]["uid"], 1)
        results = [inspect_self(b, 1e-6, 10), inspect_self(b, 1e-6, 10)]
        for bad, reason in ((a, "SELF_OVERLAP"), (None, "SELF_OVERLAP_INCOMPLETE")):
            checks = results + [inspect_self(bad, 1e-6, 10), results[1]]
            with patch("BlenderTools._uv_self_overlap.inspect_self", side_effect=checks):
                data, changes = pack({1: b, 2: b}, image_size=[32, 16], margin_px=1)
            self.assertIn(reason, data["blockers"])
            self.assertFalse(changes)
            self.assertEqual(data["self_before"]["total"], 0)
