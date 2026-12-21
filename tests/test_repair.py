"""离线检查网格预检与事务分派，真实数据重映射在工厂后台验证。"""

from copy import deepcopy
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _mesh_edit, _repair


class RepairTests(unittest.TestCase):
    def setUp(self):
        host = patch.dict(sys.modules, {"bpy": None})
        host.start()
        self.addCleanup(host.stop)

    def test_planners_and_arguments(self):
        for name in ("plan_single_user", "plan_weld"):
            info = bt.help(name)
            self.assertTrue(info["read_only"] and info["batch"])
            self.assertEqual(bt.call(name, uid=8)["error"]["code"], "NO_HOST")
            for uid in (None, True, 0, 1.5, "1"):
                self.assertEqual(bt.call(name, uid=uid)["error"]["code"], "INVALID_ARGUMENT")
        for value in (True, -1, "a", 10**400, float("inf"), float("nan")):
            self.assertEqual(bt.plan_weld(uid=1, epsilon=value)["error"]["code"], "INVALID_ARGUMENT")
        for value in (0, True, 1.25, 101):
            self.assertEqual(bt.plan_weld(uid=1, limit=value)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.plan_weld(uid=1, epsilon=0, limit=100)["error"]["code"], "NO_HOST")

    def test_invalid_batch_has_no_reads(self):
        with patch.object(bt, "_read") as read:
            reply = bt.batch([{"tool": "scene"}, {"tool": "plan_weld", "args": {"uid": 1, "epsilon": -1}}])
            read.assert_not_called()
            self.assertEqual(reply["failed_index"], 1)
            self.assertEqual(reply["phase"], "preflight")

    def test_blocked_noop_or_altered_plan_cannot_start_copy(self):
        for status, code in (("NO_CHANGE", "NO_CHANGE"), ("BLOCKED", "REPAIR_BLOCKED")):
            plan = {"args": {"action": "WELD", "uid": 1}, "status": status, "ready": False}
            with patch.object(_repair.MeshPlan, "assess", return_value=(plan, {}, None, {})), \
                    patch.object(_mesh_edit.DataEdit, "_check") as check:
                self.assertEqual(bt.model(plan=plan)["error"]["code"], code)
                altered = deepcopy(plan)
                altered["ready"] = True
                self.assertEqual(bt.model(plan=altered, keep=True)["error"]["code"], "STALE_PLAN")
                check.assert_not_called()

    def test_mesh_recovery_consumed_only_on_success(self):
        token = "local"
        record = {"kind": "mesh", "spec": {"uid": 1}, "copy": ((7,),)}
        with patch.dict(_changes._pending, {token: record}):
            with patch.object(_mesh_edit.DataEdit, "_restore", side_effect=RuntimeError("private")):
                failure = bt.restore_model(token=token)
                self.assertEqual(failure["error"]["code"], "RESTORE_FAILED")
                self.assertFalse(failure["error"]["details"]["restored"])
                self.assertNotIn("private", str(failure))
            self.assertIn(token, _changes._pending)
            with patch.object(_mesh_edit.DataEdit, "_restore", return_value={"vertices": 3}):
                self.assertTrue(bt.restore_model(token=token)["data"]["restored"])
            self.assertEqual(bt.restore_model(token=token)["error"]["code"], "UNKNOWN_RECOVERY")


if __name__ == "__main__":
    unittest.main()
