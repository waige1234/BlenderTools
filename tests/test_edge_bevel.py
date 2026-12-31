"""离线检查局部倒角参数、原始边范围及计划鉴别。"""

from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _bevel_edges as edges, _bevel_prefix as prefix, _changes, _plans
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

    def test_first_is_explicit(self):
        for value, selection in (("FIRST", None), ("LAST", [0]), (-1, [0]), (1.0, [0]), (False, [1]), ([], [0])):
            reply = bt.plan_bevel(uid=1, width=0.1, stack_position=value, edge_indices=selection)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        plan = _plans.plan_bevel(uid=1, width=0.1, edge_indices=[1], stack_position="FIRST")
        rebuilt, _ = _changes._rebuild({"args": plan.spec})
        self.assertEqual(rebuilt.spec["stack_position"], "FIRST")
        self.assertNotIn("stack_position", _plans.plan_bevel(uid=1, width=0.1, edge_indices=[0]).spec)

    def test_position_and_prefix_guards(self):
        for position in (0, 1, 2):
            plan = _plans.plan_bevel(uid=1, width=0.1, edge_indices=[1], stack_position=position)
            rebuilt, _ = _changes._rebuild({"args": plan.spec})
            self.assertEqual(rebuilt.spec["stack_position"], position)
        array = SimpleNamespace(type="ARRAY", show_render=True, show_viewport=True,
                                fit_type="FIXED_COUNT", count=3, use_merge_vertices=False)
        mirror = SimpleNamespace(type="MIRROR", show_render=True, show_viewport=True,
                                 use_mirror_merge=False, use_axis=(True, True, False),
                                 use_bisect_axis=(False, False, False))
        sub = SimpleNamespace(type="SUBSURF", show_render=True, show_viewport=True)
        mods = [array, mirror, sub]
        with self.assertRaises(QueryError) as failure:
            prefix.assess(mods, 4, 1)
        self.assertEqual(failure.exception.code, "INDEX_OUT_OF_RANGE")
        self.assertEqual(prefix.assess(mods, 2, 2)[0]["expected_weighted_edges"], 24)
        self.assertEqual(prefix.assess(mods, 3, 2)[1], ["PREFIX_TOPOLOGY"])
        array.use_merge_vertices = True
        mirror.use_bisect_axis = (True, False, False)
        sub.show_render = False
        self.assertEqual(prefix.assess(mods, 3, 2)[1],
                         ["PREFIX_ARRAY", "PREFIX_MIRROR", "PREFIX_VISIBILITY_MISMATCH"])

    def test_prefix_verifies_endpoints_even_if_edge_order_changes(self):
        data = SimpleNamespace(points=[(0, 0), (1, 0), (1, 1)], edges=[(0, 1), (1, 2)])
        values = [SimpleNamespace(value=w) for w in (0, 1, 1, 0)]
        layer = SimpleNamespace(domain="EDGE", data_type="FLOAT", data=values)
        mesh = SimpleNamespace(vertices=[SimpleNamespace(co=p) for p in data.points*2],
                               edges=[SimpleNamespace(index=i, vertices=e) for i, e in
                                      enumerate(((1, 2), (0, 1), (4, 3), (5, 4)))], attributes={"weights": layer})
        info = dict(copies=2, expected_weighted_edges=2)
        self.assertTrue(prefix._read(mesh, data, {0}, "weights", info)["verified"])
        values[0].value, values[1].value = 1, 0
        with self.assertRaises(QueryError) as failure:
            prefix._read(mesh, data, {0}, "weights", info)
        self.assertEqual(failure.exception.code, "PREFIX_MISMATCH")

    def test_stack_inputs_and_render_policy(self):
        sub = SimpleNamespace(type="SUBSURF", levels=1, render_levels=2, use_adaptive_subdivision=False,
                              show_render=True, show_viewport=False)
        obj = SimpleNamespace(animation_data=None, modifiers=[sub])
        self.assertEqual(_plans.static_stack_blockers(obj), [])
        self.assertEqual(_plans.static_stack_blockers(obj, require_render_match=True),
                         ["MODIFIER_VISIBILITY_MISMATCH", "SUBDIVISION_LEVEL_MISMATCH"])
        sub.use_adaptive_subdivision = True
        obj.modifiers += [SimpleNamespace(type="DISPLACE", texture=object(), texture_coords_object=None),
                          SimpleNamespace(type="MIRROR", mirror_object=object()), SimpleNamespace(type="CLOTH")]
        self.assertEqual(_plans.static_stack_blockers(obj),
                         ["ADAPTIVE_SUBDIVISION", "EXTERNAL_MODIFIER_INPUT", "UNSUPPORTED_MODIFIER"])

    def test_reserved_weight_and_partial_positions(self):
        mesh = SimpleNamespace(attributes={})
        self.assertEqual(edges._attribute(mesh, {"BT Bevel Edge"}), "BT Bevel Edge.001")
        added = (7, 10, "BEVEL", "Local", "settings")
        old = [(2, 3, "ARRAY", "Existing", "settings")]
        record = {"created": added[:4], "original": old}
        for index, rows in enumerate(([added] + old, old + [added])):
            with patch.object(edges, "stack", return_value=rows):
                self.assertEqual(edges._created_index(record, object()), index)
        with patch.object(edges, "stack", return_value=[added, (*old[0][:4], "changed")]):
            with self.assertRaises(QueryError) as failure:
                edges._created_index(record, object())
            self.assertEqual(failure.exception.code, "RESTORE_CONFLICT")

    def test_no_write_with_blocked_or_stale_plan(self):
        for supplied, expected in (({"ready": False, "blockers": []}, "BEVEL_BLOCKED"),
                                   ({"ready": True}, "STALE_PLAN")):
            request = SimpleNamespace(assess=lambda: ({"ready": False, "blockers": []}, None, None))
            with self.assertRaises(QueryError) as error:
                edges.execute(request, supplied, True, {}, None)
            self.assertEqual(error.exception.code, expected)
