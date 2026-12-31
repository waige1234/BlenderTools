"""离线测试同一来源和图层的不同岛对。"""

import json
import math
from unittest.mock import patch
import unittest

import BlenderTools as bt
from BlenderTools import _uv_overlap as overlap
from BlenderTools._core import QueryError
from test_uv import geometry, square
from test_uv_islands import pinned, plan, strip


def rectangle(x, y, w=1, h=1):
    return [(x, y), (x+w, y), (x+w, y+h), (x, y+h)]


def separate(*polygons):
    uv, faces = [], []
    for poly in polygons:
        faces.append(tuple(range(len(uv), len(uv)+len(poly))))
        uv.extend(poly)
    return geometry(faces, uv)


def read(geo, allow=(), offset=0, limit=5, epsilon=1e-6):
    return overlap._report(geo, epsilon, overlap._allow_pairs(allow), offset, limit)


class OverlapTests(unittest.TestCase):
    def test_edge_and_point_touch_are_clear(self):
        result = read(separate(rectangle(0, 0), rectangle(1, 0), rectangle(-1, -1),
                               [(0, 0), (0, .5), (-1, .25)]))
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["total"], 0)
        left, right = [(0, 0), (1, 0), (0, 1)], [(1, 0), (0, 1), (1, 1)]
        self.assertEqual(read(separate(left, right))["total"], 0)

    def test_crossing_containment_mirror_and_pair_paging(self):
        base = rectangle(.75, 0)
        geo = separate(base, base[::-1], rectangle(1, .1, .25, .3), rectangle(1.125, -1, .1, 3))
        allow = [(1, 0)]
        first = read(geo, allow, limit=1)
        self.assertEqual((first["status"], first["next_offset"]), ("FAIL", 1))
        self.assertEqual((first["total"], first["unexpected"], first["allowed"]), (6, 5, 1))
        self.assertEqual(first["items"], [dict(islands=[0, 2], faces=[0, 2], allowed=False)])
        last = read(geo, allow, offset=5, limit=1)
        self.assertEqual(last["items"], [dict(islands=[0, 1], faces=[0, 1], allowed=True)])
        self.assertFalse(last["truncated"])
        self.assertIsNone(last["next_offset"])
        self.assertEqual(read(geo, allow, offset=9)["items"], [])
        self.assertEqual(read(separate(base, base[::-1]), allow)["status"], "PASS")

    def test_known_island_ids_merge_multiple_face_hits(self):
        geo = geometry([(0, 1, 2), (3, 4, 5, 6), (2, 1, 7)],
                       [(0, 0), (1, 0), (0, 1), *rectangle(0, 0), (0, 1), (1, 0), (1, 1)])
        r = read(geo)
        self.assertEqual((r["island_count"], r["total"]), (2, 1))
        self.assertEqual(r["items"][0]["islands"], [0, 1])
        self.assertIn(r["items"][0]["faces"], [[0, 1], [2, 1]])
        with self.assertRaises(QueryError) as err:
            read(geo, [(1, 2)])
        self.assertEqual(err.exception.code, "UV_ISLAND_NOT_FOUND")
        split = square()
        split.uv[3] = (0, .999)
        self.assertEqual(read(split, epsilon=.002)["total"], 0)
        self.assertEqual(read(split, epsilon=.0001)["total"], 1)

    def test_precision_cannot_turn_contact_into_area_or_ignore_thin_strip(self):
        a = rectangle(0, 0)
        self.assertEqual(read(separate(a, rectangle(math.nextafter(1, 0), 0)))["total"], 1)
        self.assertEqual(read(separate(a, rectangle(math.nextafter(1, 2), 0)))["total"], 0)
        far = rectangle(2**28, -2**28, 4096, 4096)
        self.assertEqual(read(separate(far, far))["total"], 1)

    def test_concave_notch_and_collinear(self):
        l_shape = [(0, 0), (1, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]
        for poly in (l_shape, l_shape[::-1]):
            self.assertEqual(read(separate(poly, rectangle(1, 1)))["total"], 0)
            self.assertEqual(read(separate(poly, rectangle(.75, .75)))["total"], 1)

    def test_incomplete_reports_only_known_counts(self):
        geo = separate(rectangle(0, 0), rectangle(.5, .5),
                       [(0, 0), (1, 1), (0, 1), (1, 0)],
                       [(math.inf, 0), (1, 0), (0, 1)], [(0, 0), (1, 0), (2, 0)])
        data = read(geo, limit=1)
        json.dumps(data, allow_nan=False)
        self.assertEqual(data["invalid_faces"], dict(count=3, truncated=True, indices=[2]))
        self.assertFalse(data["complete"])
        self.assertEqual(data["status"], "INCOMPLETE")
        self.assertEqual((data["known_total"], data["known_unexpected"]), (1, 1))
        for key in ("total", "unexpected", "allowed"):
            self.assertIsNone(data[key])
        self.assertEqual(read(None)["status"], "NO_UV")
        self.assertIsNone(read(None)["total"])
        self.assertEqual(read(geometry([], []))["status"], "EMPTY")

    def test_budget_guards_and_timeout(self):
        geo = separate(*[rectangle(0, 0)]*3)
        for key in ("_MAX_WORK", "_MAX_PAIRS"):
            with patch.object(overlap, key, 1):
                data = read(geo)
                self.assertIsNone(data["total"])
                self.assertTrue(data["budget_exhausted"])
                self.assertFalse(data["complete"])
        with patch("BlenderTools._core.check_time", side_effect=QueryError("TIMEOUT", "test")):
            with self.assertRaises(QueryError) as err:
                read(geo)
        self.assertEqual(err.exception.code, "TIMEOUT")

    def test_opt_in_guard_allowance_and_legacy(self):
        geo = pinned(separate(rectangle(0, 0), rectangle(2, 0), rectangle(2, .5)))
        move = {"islands": [0], "translate": [2, 0], "limit": 1}
        legacy, conflicts, edits = plan(geo, **move)
        self.assertFalse(conflicts)
        self.assertNotIn("overlap_after", legacy)
        self.assertTrue(edits)
        details, conflicts, _ = plan(geo, **move, check_overlaps=True, allow_pairs=[[1, 2]])
        self.assertEqual(details["overlap_before"]["allowed"], 1)
        self.assertEqual(details["overlap_after"]["unexpected"], 2)
        self.assertEqual(conflicts["overlap_islands"], [0, 1, 2])
        details, conflicts, _ = plan(geo, **move, check_overlaps=True, allow_pairs=[[1, 2], [0, 1], [0, 2]])
        self.assertEqual(details["overlap_after"]["status"], "PASS")
        self.assertFalse(conflicts)

    def test_incomplete_blocks_plan_and_repair_is_possible(self):
        geo = pinned(separate(rectangle(0, 0), rectangle(0, 0)))
        move = {"islands": [0], "translate": [1, 0], "check_overlaps": True}
        details, conflicts, _ = plan(geo, **move)
        self.assertEqual(details["overlap_before"]["status"], "FAIL")
        self.assertEqual(details["overlap_after"]["status"], "PASS")
        self.assertFalse(conflicts)
        with patch.object(overlap, "_MAX_WORK", 1):
            details, conflicts, _ = plan(geo, **move)
            self.assertIn("overlap_incomplete", conflicts)
            self.assertIsNone(details["overlap_after"]["total"])
        details, conflicts, _ = plan(pinned(strip()), islands=[0], scale=[1e-100, 1], check_overlaps=True)
        self.assertIn("overlap_incomplete", conflicts)

    def test_allowance_rejected_before_read_or_repartition(self):
        args = dict(uid=1, layer="UV", islands=[0])
        for kw in (dict(allow_pairs=[[0, 1]]), dict(check_overlaps=1),
                   dict(check_overlaps=True, allow_pairs=[[0, 1], [1, 0]])):
            self.assertEqual(bt.plan_uv_transform(**args, **kw)["error"]["code"], "INVALID_ARGUMENT")
        geo = pinned(square())
        geo.uv[3] = (.125, 1)
        geo.uv[4] = (1.125, 0)
        details, conflicts, _ = plan(geo, islands=[1], translate=[-.125, 0],
                                     check_overlaps=True, allow_pairs=[(0, 1)])
        self.assertIn("overlap_partition_changed", conflicts)
        self.assertIsNone(details["overlap_after"])

    def test_public_input_and_lazy_validation(self):
        expected = bt.help("uv_overlaps")
        self.assertTrue(expected["batch"] and expected["read_only"])
        self.assertEqual(tuple(expected["fields"]), overlap.OVERLAP_FIELDS)
        for bad in (None, "0,1", [(1, True)], [(1, -2)], [(0, 2**31)], [1], [(0, 0)], [(0, 1), (1, 0)]):
            reply = bt.uv_overlaps(allow_pairs=bad)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT", bad)
        for kwargs in ({"uid": 0}, {"layer": ""}, {"source": "DATA"}, {"epsilon": -1},
                       {"offset": True}, {"limit": 101}, {"fields": ["typo"]}):
            self.assertEqual(bt.uv_overlaps(**kwargs)["error"]["code"], "INVALID_ARGUMENT")
        self.assertTrue(callable(bt._prepare("uv_overlaps", {})))
        with patch.dict("sys.modules", bpy=None):
            self.assertEqual(bt.uv_overlaps()["error"]["code"], "NO_HOST")
