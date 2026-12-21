"""用独立值和伪求值回调验证写入顺序、补偿、冲突及一次性凭据。"""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _pose_edit as edit, _pose_state
from BlenderTools._core import QueryError
from BlenderTools._pose_values import propose


class PoseEditTests(unittest.TestCase):
    def setUp(self):
        self.p = SimpleNamespace(location=[0, 0, 0], rotation_mode="ZYX", rotation_euler=[0, 0, 0],
                                 scale=[1, 1, 1], lock_location=[False]*3, lock_rotation=[False]*3,
                                 lock_scale=[False]*3, lock_rotations_4d=False, lock_rotation_w=False,
                                 lock_ik_x=False, lock_ik_y=False, lock_ik_z=False,
                                 bone=SimpleNamespace(use_connect=False), is_property_readonly=lambda k: False)
        self.obj = SimpleNamespace(pose=SimpleNamespace(bones={"Bone": self.p}))
        self.layer = SimpleNamespace(update=lambda: None)
        self.context = "frame1"
        self.geometry = "skin"
        self.pending = {}
        for mock in (patch.object(edit, "capture", self.capture), patch.object(edit, "measure", self.measure),
                     patch.object(_changes, "_pending", self.pending)):
            mock.start()
            self.addCleanup(mock.stop)
        self.request = dict(uid=7, bone="Bone", rotation=[0, 0, 1], location=[1, 0, 2], scale=[2, 1, 1])
        self.plan = bt.plan_pose_edit(**self.request)["data"]
        self.before = self.plan["before"]

    def capture(self, spec):
        details, reasons, _ = propose(spec, self.p)
        plan = dict(uid=7, args=spec, action=spec["action"], bone="Bone", blockers=reasons, ready=False,
                    status="BLOCKED", **details)
        return plan, None if reasons else self.context, (None, self.layer, self.obj, [])

    def measure(self, spec, state):
        values = self.capture(spec)[0]["channels"]
        return dict(channels=values, pose_id=str(values), geometry_id=self.geometry)

    def error(self, result, code):
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], code, result)
        return result["error"].get("details", {})

    def baseline(self):
        self.assertEqual(self.before, self.measure(self.plan["args"], None))
        self.assertFalse(self.pending)

    def test_preview_and_keep_roundtrip_and_no_aliasing(self):
        preview = bt.model(plan=json.loads(json.dumps(self.plan)))["data"]
        self.assertTrue(preview["restored"] and preview["pose_changed"])
        self.assertFalse(preview["geometry_changed"])
        self.baseline()
        result = bt.model(plan=self.plan, keep=True)["data"]
        token = result["recovery"]
        self.assertEqual(preview["after"], result["after"])
        self.assertEqual(json.loads(json.dumps(self.pending, allow_nan=False)), self.pending)
        result["before"]["channels"]["location"][0] = 50
        result["changes"].clear()
        result["after"].clear()
        self.assertEqual(bt.restore_model(token=token)["data"]["baseline"], self.before)
        self.error(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        self.baseline()

    def test_modified_plan_and_nonwritten_channel(self):
        for field in ("changes", "guard", "before"):
            plan = deepcopy(self.plan)
            plan[field] = None
            self.error(bt.model(plan=plan), "STALE_PLAN")
        self.context = "frame2"
        self.error(bt.model(plan=self.plan), "STALE_PLAN")
        self.baseline()

    def test_nonfinite_skin_outside_sample_is_refused(self):
        class World:
            def __matmul__(self, value):
                return value

        mesh = SimpleNamespace(vertices=[SimpleNamespace(index=0, co=[0, 0, 0]),
                                         SimpleNamespace(index=1, co=[0, float("inf"), 1])])
        skin = SimpleNamespace(session_uid=20, data=mesh)
        skin.evaluated_get = lambda graph: SimpleNamespace(original=skin, data=mesh, is_evaluated=True,
                                                           type="MESH", matrix_world=World())
        with self.assertRaises(QueryError) as error:
            _pose_state._skin(skin, None, 1)
        self.assertEqual(error.exception.code, "EVALUATION_MISMATCH")
        self.assertEqual(error.exception.details, {"uid": 20, "vertex": 1})

    def test_lock_blocks_all_components_and_batch_is_read_only(self):
        self.p.lock_location[2] = True
        call = {"tool": "plan_pose_edit", "args": self.request}
        plan = bt.batch([call])["results"][0]["data"]
        self.assertEqual(plan["blockers"], ["LOCKED_LOCATION"])
        self.error(bt.model(plan=plan), "POSE_BLOCKED")
        self.error(bt.batch([call, {"tool": "model", "args": {"plan": plan}}]), "WRITE_IN_BATCH")
        self.baseline()

    def test_no_change(self):
        plan = bt.plan_pose_edit(uid=7, bone="Bone", scale=[1, 1, 1])["data"]
        self.assertEqual(plan["status"], "NO_CHANGE")
        self.error(bt.model(plan=plan), "NO_CHANGE")
        self.baseline()

    def test_timeout_or_exception_at_each_boundary(self):
        write = edit._write
        for at in range(3):
            for assigned in (False, True):
                calls = []

                def fail(p, change):
                    if len(calls) == at:
                        if assigned:
                            write(p, change)
                        raise QueryError("TIMEOUT", "injected")
                    write(p, change)
                    calls.append(change)

                with patch.object(edit, "_write", fail):
                    details = self.error(bt.model(plan=self.plan, keep=True), "TIMEOUT")
                self.assertTrue(details["restored"])
                self.baseline()

    def test_foreign_component_not_overwritten_on_failure(self):
        def fail(p, change):
            p.location = [50, 0, 2]
            raise RuntimeError("foreign")

        with patch.object(edit, "_write", fail):
            details = self.error(bt.model(plan=self.plan), "RESTORE_CONFLICT")
        self.assertFalse(details["restored"])
        self.assertEqual(self.p.location, [50, 0, 2])
        self.assertFalse(self.pending)

    def test_callback_changes_context_after_assignment(self):
        def update():
            self.context = "foreign"

        self.layer.update = update
        details = self.error(bt.model(plan=self.plan), "RESTORE_CONFLICT")
        self.assertFalse(details["restored"])
        self.assertEqual(self.p.rotation_euler, [0, 0, 1])

    def test_reentrant_write_refused_on_update(self):
        nested = []
        self.layer.update = lambda: nested.append(bt.model(plan=self.plan))
        self.assertTrue(bt.model(plan=self.plan)["data"]["restored"])
        self.assertEqual(len(nested), 2)
        for result in nested:
            self.error(result, "BUSY")
        self.baseline()

    def test_stale_geometry_and_missing_target_preserve_token(self):
        token = bt.model(plan=self.plan, keep=True)["data"]["recovery"]
        self.geometry = "external"
        self.error(bt.restore_model(token=token), "RESTORE_CONFLICT")
        self.geometry = "skin"
        with patch.object(edit, "capture", side_effect=QueryError("NOT_FOUND", "missing")):
            details = self.error(bt.restore_model(token=token), "RESTORE_CONFLICT")
            self.assertFalse(details["recovery_started"])
        self.assertIn(token, self.pending)
        self.assertEqual(self.p.location, [1, 0, 2])
        self.assertTrue(bt.restore_model(token=token)["data"]["restored"])
        self.baseline()

    def test_interrupted_explicit_restore_reinstates_kept_state(self):
        result = bt.model(plan=self.plan, keep=True)["data"]
        token = result["recovery"]
        assign = edit._assign

        def interrupt(p, name, source, target):
            assign(p, name, source, target)
            if name == "rotation_euler" and target == [0, 0, 0]:
                raise RuntimeError("second reverse assignment failed")

        with patch.object(edit, "_assign", interrupt):
            details = self.error(bt.restore_model(token=token), "RESTORE_FAILED")
        self.assertTrue(details["preserved"])
        self.assertEqual(self.measure(self.plan["args"], None), result["after"])
        self.assertTrue(bt.restore_model(token=token)["data"]["restored"])
        self.baseline()

    def test_final_update_error_requires_fresh_baseline_read(self):
        token = bt.model(plan=self.plan, keep=True)["data"]["recovery"]
        with patch.object(self.layer, "update", side_effect=RuntimeError("end of update")) as update:
            done = bt.restore_model(token=token)["data"]
        self.assertEqual(update.call_count, 1)
        self.assertEqual(done["baseline"], self.before)
        self.assertTrue(done["restored"] and done["restore_interrupted"])
        self.baseline()

    def test_final_update_error_and_foreign_change_cannot_confirm_restore(self):
        token = bt.model(plan=self.plan, keep=True)["data"]["recovery"]

        def interrupt():
            self.p.location = [44, 0, 2]
            raise RuntimeError("foreign change")

        self.layer.update = interrupt
        details = self.error(bt.restore_model(token=token), "RESTORE_FAILED")
        self.assertFalse(details["restored"])
        self.assertEqual(self.p.location, [44, 0, 2])
        self.assertIn(token, self.pending)
