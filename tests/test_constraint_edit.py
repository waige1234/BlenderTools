"""不加载 Blender。用两套原始通道替身和可控求值验证预检及恢复边界。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _constraint_edit as editor, _constraint_state as state
from BlenderTools._core import QueryError
from test_constraint_dependencies import copy, rig
from test_queries import LayerObjects


class Stack(list):
    def get(self, name):
        return next((c for c in self if c.name == name), None)

    def find(self, name):
        return next((i for i, c in enumerate(self) if c.name == name), -1)

    def __getitem__(self, index):
        if isinstance(index, str):
            return self.get(index)
        return super().__getitem__(index)

    def move(self, current, target):
        self.insert(target, self.pop(current))


class ConstraintEditTests(unittest.TestCase):
    def setUp(self):
        self.owner, self.source = rig("Owner", 1), rig("Source", 3)
        self.owner.modifiers = self.source.modifiers = []
        self.channel = self.owner.pose.bones[0]
        stack = self.stack = self.channel.constraints = Stack()
        for name in ("A", "B", "C"):
            row = copy(name, self.source)
            row.as_pointer = lambda row=row: id(row)
            stack.append(row)
        objects = LayerObjects([self.owner, self.source])
        objects.active = self.owner
        self.scene = NS(objects=objects, frame_current=2, frame_subframe=0, as_pointer=lambda: 10,
                        name="Test", session_uid=10, unit_settings=NS(system="METRIC", scale_length=1))
        self.layer = NS(objects=objects, name="View", as_pointer=lambda: 9, update=lambda: None)
        data = NS(objects=objects, filepath="", user_map=lambda subset: {
            self.owner: [], self.source: [self.owner], self.owner.data: [self.owner], self.source.data: [self.source]})
        host = NS(data=data, context=NS(mode="OBJECT", scene=self.scene, view_layer=self.layer))
        self.pending = {}
        self.target_id = "source"
        self.effect = "pose"
        for mock in (patch.dict(sys.modules, {"bpy": host}), patch.object(_changes, "_pending", self.pending),
                     patch.object(editor, "effects", self.measure)):
            mock.start()
            self.addCleanup(mock.stop)
        self.args = dict(uid=1, bone="Root", constraint="A", to_index=2, target_space="LOCAL", influence=0.25)
        self.baseline = self.read()

    def read(self):
        return [(c.name, c.influence, c.target_space) for c in self.stack]

    def measure(self, spec, current):
        return dict(target_pose_id=self.target_id, pose_id=self.effect, geometry_id="mesh",
                    channels={"location": list(self.channel.location)}, stack=[list(x) for x in self.read()])

    def error(self, result, code):
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], code, result)
        return result["error"].get("details", {})

    def plan(self, **kwargs):
        result = bt.plan_constraint_edit(**dict(self.args, **kwargs))
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_invalid_arguments_refused_at_batch_preflight(self):
        for key, value in (("uid", True), ("bone", ""), ("constraint", "bad\0name"), ("constraint", "\ud800"),
                           ("to_index", -1), ("to_index", 1.0), ("target_space", "CUSTOM"),
                           ("target_space", "PARENT"), ("influence", True), ("influence", -1e-40),
                           ("influence", 1e-50), ("influence", 1.000000001), ("influence", float("inf")),
                           ("influence", float("nan")), ("limit", True), ("limit", 101)):
            with self.subTest(key=key, value=value):
                step = {"tool": "plan_constraint_edit", "args": {**self.args, key: value}}
                result = bt.batch([{"tool": "scene"}, step])
                self.error(result, "INVALID_ARGUMENT")
                self.assertEqual((result["phase"], result["completed"]), ("preflight", 0))
        self.error(bt.plan_constraint_edit(uid=1, bone="Root", constraint="A"), "INVALID_ARGUMENT")

    def test_names_indices_and_storage_precision(self):
        for field, value, code in (("to_index", 3, "INDEX_OUT_OF_RANGE"),
                                   ("bone", "Other", "BONE_NOT_FOUND"),
                                   ("constraint", "a", "CONSTRAINT_NOT_FOUND")):
            self.error(bt.plan_constraint_edit(**{**self.args, field: value}), code)
        plan = self.plan(influence=0.500000001, target_space="POSE", to_index=0)
        self.assertEqual(plan["status"], "NO_CHANGE")
        self.error(bt.model(plan=plan), "NO_CHANGE")

    def test_combined_preview_keep_and_restore(self):
        plan = self.plan(limit=1)
        self.assertEqual(plan["changed_count"], 3)
        self.assertTrue(plan["dependencies"]["truncated"])
        self.assertEqual([x["property"] for x in plan["changes"]], ["influence", "target_space", "index"])
        reply = bt.model(plan=json.loads(json.dumps(plan)))
        self.assertTrue(reply["ok"] and reply["data"]["restored"], reply)
        self.assertFalse(reply["data"]["pose_changed"] or reply["data"]["geometry_changed"])
        self.assertEqual(self.read(), self.baseline)
        kept = bt.model(plan=plan, keep=True)["data"]
        self.assertEqual(self.read(), [*self.baseline[1:], ("A", 0.25, "LOCAL")])
        self.assertEqual(json.loads(json.dumps(self.pending, allow_nan=False)), self.pending)
        token = kept["recovery"]
        kept["changes"].clear()
        self.assertEqual(bt.restore_model(token=token)["data"]["baseline"], plan["before"])
        self.error(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        self.assertEqual(self.read(), self.baseline)

    def test_stale_tampered_and_blocked_plans(self):
        plan = self.plan(limit=1)
        self.stack[-1].invert_x = True
        self.error(bt.model(plan=plan), "STALE_PLAN")
        self.stack[-1].invert_x = False
        plan["changes"][-1]["after"] = 1
        self.error(bt.model(plan=plan, keep=True), "STALE_PLAN")
        self.stack[-1].mute = True
        blocked = self.plan(limit=1)
        self.assertIn("MUTED_CONSTRAINT", blocked["blockers"])
        self.error(bt.model(plan=blocked), "CONSTRAINT_BLOCKED")
        self.assertFalse(self.pending)
        self.assertEqual(self.read(), self.baseline)

    def test_silent_move_failure_compensates_only_confirmed_changes(self):
        with patch.object(self.stack, "move", lambda i, j: None):
            details = self.error(bt.model(plan=self.plan(), keep=True), "CHANGE_MISMATCH")
        self.assertTrue(details["restored"])
        self.assertEqual(self.read(), self.baseline)
        self.assertFalse(self.pending)

    def test_preview_undo_exception_after_assignment_continues_without_replaying(self):
        steps = []
        undo = editor._undo

        def stop(p, change):
            steps.append(change["property"])
            undo(p, change)
            if len(steps) == 2:
                raise RuntimeError("after reverse assignment")

        with patch.object(editor, "_undo", stop):
            result = bt.model(plan=self.plan())["data"]
        self.assertTrue(result["restore_interrupted"] and result["restored"])
        self.assertEqual(steps, ["index", "target_space", "influence"])
        self.assertEqual(self.read(), self.baseline)

    def test_unknown_preview_undo_does_not_retry(self):
        with patch.object(editor, "_undo", side_effect=RuntimeError("before assignment")) as undo:
            details = self.error(bt.model(plan=self.plan()), "RESTORE_FAILED")
        self.assertFalse(details["restored"])
        self.assertEqual(undo.call_count, 1)
        self.assertEqual(self.stack.find("A"), 2)

    def test_wrong_order_and_foreign_parameter_even_with_same_pose(self):
        token = bt.model(plan=self.plan(limit=1), keep=True)["data"]["recovery"]
        for field, value in (("invert_z", True), ("influence", 0.75), ("subtarget", "Root")):
            item = self.stack["C"]
            old = getattr(item, field)
            setattr(item, field, value)
            self.error(bt.restore_model(token=token), "RESTORE_CONFLICT")
            self.assertEqual(getattr(item, field), value)
            setattr(item, field, old)
        self.stack.move(0, 1)
        self.error(bt.restore_model(token=token), "RESTORE_CONFLICT")
        self.stack.move(1, 0)
        self.target_id = "foreign"
        self.error(bt.restore_model(token=token), "RESTORE_CONFLICT")
        self.target_id = "source"
        self.assertTrue(bt.restore_model(token=token)["ok"])
        self.assertEqual(self.read(), self.baseline)

    def test_newer_receipt_blocks_identical_values(self):
        first = bt.model(plan=self.plan(), keep=True)["data"]
        second = bt.model(plan=self.plan(influence=0), keep=True)["data"]
        third = bt.model(plan=self.plan(), keep=True)["data"]
        self.assertEqual(first["after"], third["after"])
        self.error(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
        for result in (third, second, first):
            self.assertTrue(bt.restore_model(token=result["recovery"])["ok"])
        self.assertEqual(self.read(), self.baseline)

    def test_failed_move_with_foreign_order_never_rewrites_it(self):
        def move(i, j):
            self.stack.reverse()
            raise QueryError("TIMEOUT", "injected")

        with patch.object(self.stack, "move", move):
            details = self.error(bt.model(plan=self.plan()), "RESTORE_CONFLICT")
        self.assertFalse(details["restored"])
        self.assertEqual([c.name for c in self.stack], ["C", "B", "A"])

    def test_final_gap_unavailable_for_partial_axis_or_offset(self):
        c = self.stack[0]
        c.use_x = False
        self.assertIsNone(state._gap(c, None, None))
        c.use_x, c.mix_mode = True, "OFFSET"
        self.assertIsNone(state._gap(c, None, None))
