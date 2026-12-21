"""普通 Python 验证雕刻属性的预检、共享保护及写入和恢复分派。"""

from copy import deepcopy
import json
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _changes, _sculpt_edit, _sculpt_state
from BlenderTools._core import QueryError


class SculptValueTests(unittest.TestCase):
    def setUp(self):
        self.attrs = {
            ".sculpt_mask": (0.0, 0.25, 0.5, 1.0),
            ".sculpt_face_set": (2, 3, 3),
            ".hide_vert": None, ".hide_edge": None, ".hide_poly": None,
        }

    def propose(self, attribute, indices, value, **options):
        args = dict(uid=7, attribute=attribute, indices=indices, value=value, **options)
        spec = bt._prepare("plan_sculpt_edit", args).spec
        before = deepcopy(self.attrs)
        result = _sculpt_edit.propose(spec, self.attrs, 4 if attribute == "MASK" else 3)
        self.assertEqual(self.attrs, before)
        return result

    def test_only_count_actual_changes_and_preserve_unselected(self):
        details, blockers, expected = self.propose("MASK", [0, 1, 3], 0.25, limit=1)
        self.assertFalse(blockers)
        self.assertFalse(details["create_layer"])
        self.assertEqual(details["changed_count"], 2)
        self.assertEqual(expected, (0.25, 0.25, 0.5, 0.25))
        details, blockers, expected = self.propose("FACE_SET", [0, 2], 3)
        self.assertFalse(blockers)
        self.assertEqual(details["changed_count"], 1)
        self.assertEqual(expected, (3, 3, 3))

    def test_mask_no_change_at_single_precision(self):
        details, blockers, expected = self.propose("MASK", [2], 0.5 + 2**-26)
        self.assertFalse(blockers)
        self.assertEqual(details["changed_count"], 0)
        self.assertEqual(expected, self.attrs[".sculpt_mask"])

    def test_missing_attribute_requires_explicit_creation_and_domain_defaults(self):
        for attribute, name, value, column in (
                ("MASK", ".sculpt_mask", 0.5, (0.0, 0.5, 0.0, 0.0)),
                ("FACE_SET", ".sculpt_face_set", 9, (1, 9, 1))):
            with self.subTest(attribute=attribute):
                self.attrs[name] = None
                _, blockers, expected = self.propose(attribute, [1], value)
                self.assertIn("MISSING_ATTRIBUTE", blockers)
                self.assertIsNone(expected)
                details, blockers, expected = self.propose(attribute, [1], value, create=True)
                self.assertFalse(blockers)
                self.assertTrue(details["create_layer"])
                self.assertEqual(expected, column)

    def test_hidden_selection_blocks_whole_edit_even_beyond_sample(self):
        self.attrs[".hide_vert"] = (False, True, True, False)
        self.attrs[".hide_poly"] = (True, False, True)
        for attribute, value, hidden, column in (
                ("MASK", 1, [1, 2], (1.0, 1.0, 1.0, 1.0)),
                ("FACE_SET", 8, [0, 2], (8, 8, 8))):
            with self.subTest(attribute=attribute):
                details, blockers, expected = self.propose(attribute, [0, 1, 2], value, limit=1)
                self.assertIn("HIDDEN_ELEMENTS", blockers)
                self.assertIsNone(expected)
                self.assertEqual(details["hidden_count"], 2)
                self.assertTrue(details["hidden_truncated"])
                self.assertEqual(details["hidden_indices"], hidden[:1])
                details, blockers, expected = self.propose(attribute, [0, 1, 2], value, include_hidden=True)
                self.assertFalse(blockers)
                self.assertEqual(details["hidden_indices"], hidden)
                self.assertEqual(expected, column)

    def test_hidden_elements_on_other_domains_do_not_block(self):
        self.attrs.update({".hide_vert": (False, True, False, False),
                           ".hide_edge": (True, True), ".hide_poly": (True, False, False)})
        for attribute, index in (("MASK", 0), ("FACE_SET", 1)):
            details, blockers, _ = self.propose(attribute, [index], 1)
            self.assertFalse(blockers)
            self.assertEqual(details["hidden_count"], 0)

    def test_check_full_input_against_target_domain(self):
        for attribute, size in (("MASK", 4), ("FACE_SET", 3)):
            with self.assertRaises(QueryError) as exc:
                self.propose(attribute, [size, 0], 1, limit=1)
            self.assertEqual(exc.exception.code, "INDEX_OUT_OF_RANGE")

    def test_invalid_mask_blocks_unrelated_edit_even_beyond_sample(self):
        for value in (float("nan"), float("inf"), -0.25, 1.25):
            self.attrs[".sculpt_mask"] = (0.0, 0.25, 0.5, value)
            _, blockers, expected = self.propose("FACE_SET", [0], 5, limit=1)
            self.assertIn("INVALID_MASK", blockers)
            self.assertIsNone(expected)


class SculptStateTests(unittest.TestCase):
    def setUp(self):
        mesh = Record(users=2)
        self.target, self.other = [
            Record(session_uid=uid, name=str(uid), data=mesh, mode="OBJECT",
                   use_dynamic_topology_sculpting=False, modifiers=[]) for uid in (7, 8)]
        self.bpy = Record(data=Record(objects=[self.target, self.other]))
        self.multires = Record(type="MULTIRES", name="Detail", levels=0, sculpt_levels=0,
                               render_levels=0, total_levels=0, show_viewport=False, show_render=False,
                               is_external=False, use_sculpt_base_mesh=False)

    def state(self):
        return _sculpt_state.inspect_state(self.bpy, self.target, 1)

    def test_unrelated_objects_and_regular_subdivision_not_blocked(self):
        self.target.modifiers.append(Record(type="SUBSURF"))
        self.bpy.data.objects.append(Record(session_uid=9, data=Record(users=1), mode="SCULPT",
                                            use_dynamic_topology_sculpting=True, modifiers=[self.multires]))
        state = self.state()
        self.assertFalse(state["blockers"])
        self.assertTrue(state["shared"])
        self.assertEqual((state["users"], state["owner_total"]), (2, 2))
        self.assertTrue(state["owners_truncated"])
        self.assertEqual(state["owner_uids"], [7])

    def test_truncated_coowner_still_blocks_without_changing_target_readings(self):
        self.other.use_dynamic_topology_sculpting = True
        state = self.state()
        self.assertIn("DYNTOPO", state["blockers"])
        self.assertFalse(state["dyntopo"])
        self.assertEqual(state["dyntopo_owner_uids"], [8])
        self.other.use_dynamic_topology_sculpting = False
        self.other.modifiers.append(self.multires)
        state = self.state()
        self.assertIn("MULTIRES", state["blockers"])
        self.assertEqual(state["multires_owner_uids"], [8])
        self.assertEqual(state["multires_total"], 0)
        self.assertEqual(state["multires"], [])

    def test_target_reports_individual_risks_and_counts_beyond_limit(self):
        self.target.mode = "SCULPT"
        self.assertTrue(self.state()["blockers"])
        self.target.use_dynamic_topology_sculpting = True
        second = deepcopy(self.multires)
        second.name = "Detail.001"
        self.target.modifiers.extend([self.multires, second])
        state = self.state()
        self.assertTrue(state["dyntopo"])
        self.assertIn("DYNTOPO", state["blockers"])
        self.assertIn("MULTIRES", state["blockers"])
        self.assertEqual(state["multires_owner_count"], 1)
        self.assertEqual(state["multires_total"], 2)
        self.assertTrue(state["multires_truncated"])
        self.assertEqual(len(state["multires"]), 1)

    def test_detached_original_owner_change_stops_recovery_before_snapshot(self):
        original = self.other.data
        original.users = 1
        self.target.data = Record(users=1, session_uid=100)
        for key, value in (("mode", "SCULPT"), ("use_dynamic_topology_sculpting", True),
                           ("modifiers", [self.multires])):
            with self.subTest(key=key), patch.object(self.other, key, value), \
                    patch.object(_sculpt_edit, "_host", return_value=(self.bpy, None, None)), \
                    patch.object(_sculpt_edit, "snapshot") as snapshot:
                self.assertFalse(self.state()["blockers"])
                with self.assertRaises(QueryError) as exc:
                    _sculpt_edit._signature(original)
                self.assertEqual(exc.exception.code, "RESTORE_CONFLICT")
                snapshot.assert_not_called()

    def test_blocked_or_forged_plan_never_reads_or_attaches_unsafe_mesh(self):
        self.other.use_dynamic_topology_sculpting = True
        resolved = self.bpy, None, None, self.target, None
        with patch.object(_sculpt_edit, "resolve", return_value=resolved), \
                patch.object(_sculpt_edit, "_context", return_value={}), \
                patch.object(_sculpt_edit, "read_attributes") as read, \
                patch.object(_sculpt_edit, "_attach") as attach:
            result = bt.plan_sculpt_edit(uid=7, attribute="MASK", indices=[0], value=1)
            self.assertTrue(result["ok"], result)
            plan = result["data"]
            self.assertEqual(plan["status"], "BLOCKED")
            self.assertIn("DYNTOPO", plan["blockers"])
            self.assertEqual(bt.model(plan=plan)["error"]["code"], "SCULPT_BLOCKED")
            plan.update(status="READY", ready=True)
            self.assertEqual(bt.model(plan=plan, keep=True)["error"]["code"], "STALE_PLAN")
            read.assert_not_called()
            attach.assert_not_called()

    def test_creating_default_values_is_a_change_but_existing_defaults_are_not(self):
        self.target.data.vertices = range(4)
        self.target.data.polygons = range(3)
        attrs = dict.fromkeys((".sculpt_mask", ".sculpt_face_set", ".hide_vert", ".hide_edge", ".hide_poly"))
        data = Record(signature=lambda: "source", counts=lambda: {}, unsupported=[])
        resolved = self.bpy, None, None, self.target, None
        with patch.multiple(_sculpt_edit, resolve=Mock(return_value=resolved),
                            _context=Mock(return_value={}), read_attributes=Mock(return_value=attrs),
                            snapshot=Mock(return_value=data), _blockers=Mock(return_value=[]),
                            context_id=Mock(return_value="context"), identity=Mock(return_value="mesh"),
                            measure=Mock(return_value={})), patch.object(_sculpt_edit.DataEdit, "_check"):
            for attr, name, value, size in (("MASK", ".sculpt_mask", 0, 4),
                                            ("FACE_SET", ".sculpt_face_set", 1, 3)):
                args = dict(uid=7, attribute=attr, indices=[0], value=value, create=True)
                plan = bt.plan_sculpt_edit(**args)["data"]
                self.assertTrue(plan["ready"] and plan["create_layer"])
                self.assertEqual((plan["status"], plan["changed_count"]), ("READY", 0))
                attrs[name] = (value,) * size
                plan = bt.plan_sculpt_edit(**args)["data"]
                self.assertFalse(plan["ready"] or plan["create_layer"])
                self.assertEqual((plan["status"], plan["changed_count"]), ("NO_CHANGE", 0))
                self.assertEqual(bt.model(plan=plan)["error"]["code"], "NO_CHANGE")


class SculptEditTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {"bpy": None})
        modules.start()
        self.addCleanup(modules.stop)
        self.args = dict(uid=7, attribute="MASK", indices=[0, 2], value=0.25)

    def assert_error(self, reply, code="INVALID_ARGUMENT"):
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code)

    def test_help_and_valid_plans_reach_host_boundary(self):
        info = bt.help("plan_sculpt_edit")
        self.assertTrue(info["read_only"] and info["batch"])
        for args in (dict(value=0, indices=[2**31 - 1]), dict(value=1, indices=list(range(10000))),
                     dict(attribute="FACE_SET", value=1, limit=1),
                     dict(attribute="FACE_SET", value=2**31 - 1, include_hidden=True, create=True, limit=100)):
            self.assert_error(bt.plan_sculpt_edit(**dict(self.args, **args)), "NO_HOST")

    def test_reject_bad_scope_and_indices(self):
        for key, values in {
            "uid": [None, True, 0, -1, 1.0, "7"],
            "attribute": [None, [], "mask", ".sculpt_mask", "HIDE", "FACE"],
            "indices": [None, 1, "0", {0}, [], [0, 0], [True], [1.0], ["1"], [[]],
                        [-1], [2**31], list(range(10001))],
            "create": [None, 1, "yes"], "include_hidden": [0, None, "false"],
            "limit": [0, False, 1.0, 101], "source": ["EVALUATED"],
        }.items():
            for index, value in enumerate(values):
                with self.subTest(key=key, case=index):
                    self.assert_error(bt.plan_sculpt_edit(**{**self.args, key: value}))

    def test_strict_mask_and_face_set_ranges(self):
        invalid = [None, False, True, [], "1", -1, 10**400, float("nan"), float("inf")]
        for attr, values in (("MASK", [-0.001, 1.0001]), ("FACE_SET", [0, 1.0, 2**31])):
            for value in invalid + values:
                with self.subTest(attribute=attr, value=value):
                    self.assert_error(bt.plan_sculpt_edit(**dict(self.args, attribute=attr, value=value)))

    def test_invalid_plan_or_write_in_batch_prevents_all_reads(self):
        for step, code in (({"tool": "plan_sculpt_edit", "args": dict(self.args, indices=[1, 1])},
                            "INVALID_ARGUMENT"), ({"tool": "model"}, "WRITE_IN_BATCH")):
            with patch.object(bt, "_read") as read:
                result = bt.batch([{"tool": "plan_sculpt_edit", "args": self.args}, step])
                read.assert_not_called()
            self.assert_error(result, code)
            self.assertEqual((result["phase"], result["failed_index"]), ("preflight", 1))

    def test_freeze_indices_and_revalidate_json_plan_before_dispatch(self):
        request = bt._prepare("plan_sculpt_edit", self.args)
        self.assertIsInstance(request, _sculpt_edit.SculptPlan)
        self.args["indices"].clear()
        self.assertEqual(list(request.spec["indices"]), [0, 2])
        self.assertEqual(request.spec["action"], "SCULPT_EDIT")
        plan = json.loads(json.dumps({"args": request.spec, "guard": "before"}))
        with patch.object(_sculpt_edit, "execute", return_value={"uid": 7}) as execute:
            for keep in (False, True):
                self.assertTrue(bt.model(plan=plan, keep=keep)["ok"])
                rebuilt, supplied, kept, pending = execute.call_args.args
                self.assertIsInstance(rebuilt, _sculpt_edit.SculptPlan)
                self.assertEqual(rebuilt.spec, request.spec)
                self.assertEqual(supplied, plan)
                self.assertIsNot(supplied["args"]["indices"], plan["args"]["indices"])
                self.assertIs(kept, keep)
                self.assertIs(pending, _changes._pending)
            plan["args"]["indices"] = [1, 1]
            self.assert_error(bt.model(plan=plan))
            self.assertEqual(execute.call_count, 2)

    def test_recovery_token_survives_conflict_and_expires_after_success(self):
        token = "sculpt-copy"
        record = {"kind": "sculpt", "spec": {"uid": 7}}
        baseline = {"vertices": 4, "faces": 3}
        conflict = QueryError("RESTORE_CONFLICT", "雕刻属性已变化", restored=False)
        with patch.dict(_changes._pending, {token: record}), \
                patch.object(_sculpt_edit, "restore", side_effect=[conflict, baseline]) as restore:
            self.assert_error(bt.restore_model(token=token), "RESTORE_CONFLICT")
            self.assertIs(_changes._pending[token], record)
            result = bt.restore_model(token=token)
            self.assertEqual(result["data"], {"uid": 7, "restored": True, "baseline": baseline})
            self.assert_error(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
            self.assertEqual(restore.call_count, 2)


if __name__ == "__main__":
    unittest.main()
