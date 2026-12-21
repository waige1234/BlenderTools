"""离线核对建模计划、写入参数及批量调用的预检边界。"""

import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _core


class ModelingTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {"bpy": None})
        modules.start()
        self.addCleanup(modules.stop)

    def assert_error(self, result, code="INVALID_ARGUMENT"):
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], code)

    def test_read_only_flags(self):
        flags = {row["name"]: row["read_only"] for row in bt.catalog()}
        for tool, expected in (("plan_move", True), ("plan_boolean", True), ("plan_bevel", True),
                               ("model", False), ("restore_model", False)):
            with self.subTest(tool=tool):
                self.assertIs(flags[tool], expected)
                self.assertIs(bt.help(tool)["read_only"], expected)

    def test_plan_move(self):
        self.assert_error(bt.plan_move(uid=1, modifier="倒角.001", to_index=0), "NO_HOST")
        for name in ("", None, 1, ["倒角"]):
            with self.subTest(modifier=name):
                self.assert_error(bt.plan_move(uid=1, modifier=name, to_index=0))
        for index in (-1, True, 1.0, "1", None):
            with self.subTest(to_index=index):
                self.assert_error(bt.plan_move(uid=1, modifier="倒角", to_index=index))

    def test_plan_boolean(self):
        self.assert_error(bt.plan_boolean(uid=1, operand_uid=2), "NO_HOST")
        for operation in ("DIFFERENCE", "UNION", "INTERSECT"):
            with self.subTest(operation=operation):
                self.assert_error(bt.plan_boolean(uid=1, operand_uid=2, operation=operation,
                                                  name="切割"), "NO_HOST")
        self.assert_error(bt.plan_boolean(uid=1, operand_uid=1))
        for operation in ("", "ADD", "union", None, []):
            with self.subTest(operation=operation):
                self.assert_error(bt.plan_boolean(uid=1, operand_uid=2, operation=operation))

    def test_plan_bevel(self):
        self.assert_error(bt.plan_bevel(uid=1, width=0.1), "NO_HOST")
        for segments in (1, 1000):
            with self.subTest(segments=segments):
                self.assert_error(bt.plan_bevel(uid=1, width=1, segments=segments, name="倒角"),
                                  "NO_HOST")
        for width in (0, -1, True, None, "0.1", float("nan"), float("inf"), -float("inf")):
            with self.subTest(width=width):
                self.assert_error(bt.plan_bevel(uid=1, width=width))
        for segments in (0, 1001, 2.0, True, "2", None):
            with self.subTest(segments=segments):
                self.assert_error(bt.plan_bevel(uid=1, width=0.1, segments=segments))

    def test_plan_identity_and_names(self):
        for uid in (0, -1, True, 1.0, "1", None):
            with self.subTest(uid=uid):
                self.assert_error(bt.plan_move(uid=uid, modifier="倒角", to_index=0))
                self.assert_error(bt.plan_boolean(uid=uid, operand_uid=2))
                self.assert_error(bt.plan_boolean(uid=2, operand_uid=uid))
                self.assert_error(bt.plan_bevel(uid=uid, width=0.1))
        for name in ("", None, 1, "a\0b", chr(0xd800), "形" * 22):
            with self.subTest(name=name):
                self.assert_error(bt.plan_boolean(uid=1, operand_uid=2, name=name))
                self.assert_error(bt.plan_bevel(uid=1, width=0.1, name=name))

    def test_write_arguments_before_host_access(self):
        for plan in ({}, None, [], "plan", 1):
            with self.subTest(plan=plan):
                self.assert_error(bt.model(plan=plan))
        for keep in (0, 1, None, "false", []):
            with self.subTest(keep=keep):
                self.assert_error(bt.model(plan={"uid": 1}, keep=keep))
        for token in ("", 1, None, {}, []):
            with self.subTest(token=token):
                self.assert_error(bt.restore_model(token=token))

    def test_batch_rejects_each_write_before_any_read(self):
        for tool, args in (("model", {"plan": {"uid": 1}}), ("restore_model", {"token": "test"})):
            with self.subTest(tool=tool), patch.object(bt, "_read") as read:
                report = bt.batch([{"tool": "scene"}, {"tool": tool, "args": args},
                                   {"tool": "objects"}])
                read.assert_not_called()
                self.assert_error(report, "WRITE_IN_BATCH")
                self.assertEqual(report["phase"], "preflight")
                self.assertEqual((report["requested"], report["completed"], report["failed_index"]),
                                 (3, 0, 1))
                self.assertEqual([row["status"] for row in report["results"]],
                                 ["skipped", "error", "skipped"])
                self.assert_error(report["results"][1], "WRITE_IN_BATCH")

    def test_restore_checks_deadline_before_writing(self):
        row = {"after": {"vertices": 8}}
        with patch.dict(_changes._pending, {"sample": row}), \
                patch.object(_core, "monotonic", return_value=0) as clock, \
                patch.object(_changes, "_verified_base", return_value=(None, None, None)), \
                patch.object(_changes, "_check_state"), patch.object(_changes, "_reverse") as reverse:
            def delayed(record):
                clock.return_value = 6
                return record["after"]
            with patch.object(_changes, "_verify_change", side_effect=delayed):
                reply = bt.restore_model(token="sample")
            self.assert_error(reply, "TIMEOUT")
            self.assertFalse(reply["error"]["details"]["recovery_started"])
            reverse.assert_not_called()
            self.assertIn("sample", _changes._pending)

    def test_recovery_failure_is_not_reported_as_query_error(self):
        with patch.dict(_changes._pending, {"sample": {"spec": {"uid": 1}}}), \
                patch.object(_changes, "_verified_base", return_value=(None, None, None)), \
                patch.object(_changes, "_reverse", side_effect=RuntimeError("private")):
            reply = bt.restore_model(token="sample")
            self.assert_error(reply, "RESTORE_FAILED")
            self.assertTrue(reply["error"]["details"]["recovery_started"])
            self.assertFalse(reply["error"]["details"]["restored"])
            self.assertNotIn("private", str(reply))

    def test_recovery_defers_interrupt_and_releases_outer_budget(self):
        with patch.object(_core, "monotonic", return_value=0) as clock, _core.time_budget(1):
            clock.return_value = 2
            with _core.recovery_scope():
                _core.check_time()
            with self.assertRaises(_core.QueryError):
                _core.check_time()

    def test_nested_write_refused(self):
        with _changes._exclusive():
            self.assert_error(bt.restore_model(token="sample"), "BUSY")
        self.assert_error(bt.restore_model(token="sample"), "UNKNOWN_RECOVERY")


if __name__ == "__main__":
    unittest.main()
