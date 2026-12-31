"""离线核对对象归属、统一分母、允许关系、完整性与分页。"""

import json
import math
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _uv_overlap as overlap
from BlenderTools._core import QueryError
from test_uv_overlap import rectangle, separate


def read(*meshes, allowed=(), offset=0, limit=5):
    rows = [(dict(uid=uid, layer="UV" if geo else None, issues=[] if geo else ["NO_UV"]), geo)
            for uid, geo in enumerate(meshes, 1)]
    context = dict(epsilon=1e-6, layer=None)
    ids = tuple(row["uid"] for row, geo in rows)
    data = overlap._cross_report(rows, context, overlap._allow_pairs(allowed, ids), offset, limit)
    assert json.loads(json.dumps(data, allow_nan=False)) == data
    return data


class CrossOverlapTests(unittest.TestCase):
    def test_per_object_identity_and_ignore_internal_overlap(self):
        a = separate(rectangle(0, 0), rectangle(0, 0))
        b = separate(rectangle(1, 0))
        self.assertEqual(read(a, b)["total"], 0)
        shared = read(a, a)
        self.assertEqual((shared["total"], shared["island_count"]), (4, 4))
        self.assertEqual(shared["items"][1], dict(islands=[[1, 0], [2, 1]], faces=[0, 1], allowed=False))
        self.assertEqual(read(a, a, a)["total"], 12)

    def test_binary_scale_cannot_change_contact_or_drop_overlap(self):
        a = separate(rectangle(0, 0))
        for step, count in ((1.0, 0), (math.nextafter(1, 0), 1), (math.nextafter(1, 2), 0)):
            b = separate(rectangle(step, .125, .25, .25))
            self.assertEqual(read(a, b)["total"], count)
            self.assertEqual(read(b, a)["total"], count)
        corner = separate(rectangle(1, 1, .001, .25))
        self.assertEqual(read(a, corner)["total"], 0)
        small = separate(rectangle(.25, .25, .25, .25)[::-1])
        self.assertEqual(read(small, a)["total"], 1)

    def test_paging_and_allowance_requires_both_endpoint_ids(self):
        mesh = separate(rectangle(.75, 0))
        allowed = [[[2, 0], [1, 0]]]
        first = read(mesh, mesh, mesh, allowed=allowed, limit=1)
        self.assertEqual((first["total"], first["allowed"], first["unexpected"]), (3, 1, 2))
        self.assertEqual(first["next_offset"], 1)
        self.assertFalse(first["items"][0]["allowed"])
        after = read(mesh, mesh, mesh, allowed=allowed, offset=1, limit=2)
        self.assertEqual(first["report_digest"], after["report_digest"])
        self.assertEqual(after["items"][-1]["islands"], [[1, 0], [2, 0]])
        self.assertIsNone(after["next_offset"])
        self.assertNotEqual(first["report_digest"], read(mesh, mesh, mesh)["report_digest"])
        self.assertEqual(read(mesh, mesh, allowed=allowed)["status"], "PASS")
        with self.assertRaises(QueryError) as err:
            read(mesh, mesh, allowed=[[[2, 1], [1, 0]]])
        self.assertEqual(err.exception.code, "UV_ISLAND_NOT_FOUND")
        self.assertEqual(err.exception.details["ids"], [[2, 1]])

    def test_invalid_and_missing_do_not_erase_witnesses(self):
        a = separate(rectangle(0, 0))
        bad = separate([(0, 0), (1, 1), (0, 1), (1, 0)], [(math.nan, 0), (1, 0), (0, 1)])
        partial = read(a, a, bad, None, limit=1)
        self.assertEqual(partial["status"], "INCOMPLETE")
        self.assertIsNone(partial["island_count"])
        self.assertEqual(partial["invalid_faces"], dict(count=2, indices=[[3, 0]], truncated=True))
        self.assertIsNone(partial["total"])
        self.assertEqual((partial["known_total"], partial["known_unexpected"]), (1, 1))
        self.assertEqual(read(a, None)["status"], "INCOMPLETE")
        self.assertEqual(read(a, separate())["status"], "EMPTY")

    def test_budget_limits_whole_call_and_partial_hits(self):
        a = separate(rectangle(0, 0))
        with patch.object(overlap, "_MAX_WORK", 11):
            result = read(a, a)
            self.assertTrue(result["budget_exhausted"])
            self.assertEqual(result["status"], "INCOMPLETE")
            self.assertIsNone(result["total"])
            self.assertIn("BUDGET_EXHAUSTED", result["objects"][1]["issues"])
        with patch.object(overlap, "_MAX_PAIRS", 1):
            limited = read(a, a, a)
            self.assertEqual(limited["known_total"], 1)
            self.assertFalse(limited["complete"])
            self.assertIsNone(limited["unexpected"])

    def test_argument_contract(self):
        tools = bt.help("uv_overlaps")
        self.assertEqual(tuple(tools["default_fields"]), overlap.OVERLAP_DEFAULT_FIELDS)
        valid = dict(object_uids=[1, 2], fields=["objects", "items", "report_digest"])
        self.assertTrue(callable(bt._prepare("uv_overlaps", valid)))
        for ids in ([], [1], [1, 1], [1, False], [0, 1], [1, 2**53], list(range(1, 102)), "1,2"):
            self.assertEqual(bt.uv_overlaps(object_uids=ids)["error"]["code"], "INVALID_ARGUMENT", ids)
        for args in (dict(name="Mesh"), dict(uid=1), dict(source="EDIT")):
            self.assertEqual(bt.uv_overlaps(**valid, **args)["error"]["code"], "INVALID_ARGUMENT", args)
        pair = [[1, 0], [2, 0]]
        for bad in ([[0, 1]], [pair, pair[::-1]], [[[1, 0], [1, 1]]], [[[1, 0], [3, 1]]],
                    [[[1, 0], [2, True]]], [[[True, 0], [2, 1]]], [[[1, -1], [2, 0]]]):
            self.assertEqual(bt.uv_overlaps(**valid, allow_pairs=bad)["error"]["code"], "INVALID_ARGUMENT", bad)
        self.assertEqual(bt.uv_overlaps(allow_pairs=[pair])["error"]["code"], "INVALID_ARGUMENT")
