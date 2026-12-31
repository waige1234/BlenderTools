"""离线检查局部倒角参数、原始边范围及计划鉴别。"""

from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _bevel_edges as edges, _changes, _plans
from BlenderTools._core import QueryError


class EdgeBevelTests(unittest.TestCase):
    def test_signature_and_route(self):
        doc = bt.help("plan_bevel")
        self.assertIn("edge_indices=None", doc["signature"])
        self.assertTrue(doc["batch"] and doc["read_only"])
        self.assertEqual((doc["execute"], doc["restore"]), ("model", "restore_model"))
        with patch.dict(sys.modules, bpy=None):
            for values in (None, [0], (2, 0), list(range(4096))):
                reply = bt.plan_bevel(uid=1, width=0.1, edge_indices=values)
                self.assertEqual(reply["error"]["code"], "NO_HOST")

    def test_invalid_indices(self):
        for values in ([], (), False, "edge", 0, [0, 0], [0.0], [-1], [True], [[]], list(range(4097))):
            with self.subTest(value=str(values)[:24]):
                result = bt.plan_bevel(uid=1, width=0.1, edge_indices=values)
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_legacy_and_copy(self):
        with patch.object(_plans, "inspect", side_effect=lambda s: s):
            result = _plans.plan_bevel(uid=1, width=1)()
            self.assertNotIn("edge_indices", result)
            self.assertEqual(result["action"], "BEVEL")
        selection = [4, 1]
        plan = _plans.plan_bevel(uid=1, width=1, edge_indices=selection)
        selection.clear()
        self.assertEqual(plan.spec["edge_indices"], [1, 4])
        rebuilt, _ = _changes._rebuild({"args": plan.spec})
        self.assertEqual(rebuilt.spec, plan.spec)

    def test_neighborhood_and_boundary(self):
        mesh = SimpleNamespace(loops=[SimpleNamespace(edge_index=i) for i in (0, 1, 2, 0, 3, 4)])
        data = SimpleNamespace(points=[(0, 0), (1, 0), (0, 0.125), (0, -1), (4, 0), (4.01, 0)],
                               edges=[(0, 1), (1, 2), (2, 0), (0, 3), (3, 1), (4, 5)])
        self.assertEqual(edges._edge_stats(mesh, data, [0]), ([], 0.125))
        self.assertEqual(edges._edge_stats(mesh, data, [0, 1]), ([1], 0.125))
        self.assertEqual(edges._edge_stats(mesh, data, [5])[0], [5])
        with self.assertRaises(QueryError) as error:
            edges._edge_stats(mesh, data, [6])
        self.assertEqual(error.exception.code, "INDEX_OUT_OF_RANGE")

    def test_existing_weight_attribute(self):
        mesh = SimpleNamespace(attributes={"BT Bevel Edge", "BT Bevel Edge.001", "bevel_weight_edge"})
        self.assertEqual(edges._attribute(mesh), "BT Bevel Edge.002")

    def test_no_write_with_blocked_or_stale_plan(self):
        for supplied, expected in (({"ready": False, "blockers": []}, "BEVEL_BLOCKED"),
                                   ({"ready": True}, "STALE_PLAN")):
            request = SimpleNamespace(assess=lambda: ({"ready": False, "blockers": []}, None, None))
            with self.assertRaises(QueryError) as error:
                edges.execute(request, supplied, True, {}, None)
            self.assertEqual(error.exception.code, expected)
