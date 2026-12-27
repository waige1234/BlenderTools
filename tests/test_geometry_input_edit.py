"""几何输入计划、字段绑定、局部写入和恢复边界。"""

from copy import deepcopy
from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _changes, _geometry_input_edit as edit
from BlenderTools._core import QueryError
from BlenderTools._geometry_input_state import selected


ARGS = dict(uid=1, modifier_uid=2, group_uid=3, identifier="Socket_2")


class InputEditTests(unittest.TestCase):
    def setUp(self):
        self.socket = Row(identifier="A", socket_type="NodeSocketFloat", min_value=-2., max_value=5.,
                          force_non_field=False, hide_value=False, hide_in_modifier=False, default_input="VALUE")
        self.attr = Row(name="strength", domain="POINT", is_internal=False, data_type="FLOAT", data=[1, 2])
        self.port = Row(identifier="A", is_linked=True, display_shape="DIAMOND")

        class Modifier(dict):
            pass
        self.mod = Modifier(A=1., A_use_attribute=False, A_attribute_name="previous", B=7.)
        self.mod.node_group = Row(nodes=[Row(type="GROUP_INPUT", outputs=[self.port])])
        self.obj = Row(modifiers=[self.mod], data=Row(attributes={"strength": self.attr}),
                       vertex_groups={}, update_tag=Mock())
        self.target = (None, None, Row(update=Mock()), self.obj, 0, self.mod, self.socket)
        self.record = dict(expected=selected(self.mod, "A"), spec={"identifier": "A", "uid": 1}, guard="base")

    def invalid(self, **kwargs):
        r = bt.plan_geometry_input_edit(**dict(ARGS, **kwargs))
        self.assertEqual(r["error"]["code"], "INVALID_ARGUMENT")

    def test_offline_help(self):
        doc = bt.help("plan_geometry_input_edit")
        self.assertTrue(doc["read_only"] and doc["batch"] and not doc["writes_files"])
        self.assertEqual((doc["execute"], doc["restore"]), ("model", "restore_model"))

    def test_invalid_ids(self):
        for key in ("uid", "modifier_uid", "group_uid"):
            for val in (False, 0, -1, 1.2):
                self.invalid(**{key: val}, value=1.)

    def test_names(self):
        for val in ("", " ", "x"*256, "a\0b", "\udcff", True, []):
            self.invalid(identifier=val, value=1)
            self.invalid(attribute=val)

    def test_exclusive(self):
        self.invalid()
        self.invalid(value=False, attribute="a")
        for value in ("1", {}, [1, 2], [True, 0, 0], 10**500, float("nan"), float("inf"), 1e50):
            self.invalid(value=value)

    def test_preflight(self):
        r = bt.batch([dict(tool="geometry_nodes", args=dict(uid=1)),
                      dict(tool="plan_geometry_input_edit", args=dict(ARGS, value=1, attribute="test"))])
        self.assertEqual((r["phase"], r["failed_index"], r["completed"]), ("preflight", 1, 0))

    def test_numeric(self):
        self.assertEqual(edit._constant(self.socket, "INT", 5), 5)
        self.assertEqual(edit._constant(self.socket, "FLOAT", 1.23), 1.2300000190734863)
        self.assertIs(edit._constant(self.socket, "BOOLEAN", False), False)
        for k, v in (("INT", 2.), ("INT", True), ("BOOLEAN", 1), ("FLOAT", False), ("FLOAT", -3)):
            with self.assertRaises(QueryError):
                edit._constant(self.socket, k, v)

    def test_vector(self):
        args = edit.plan_geometry_input_edit(**ARGS, value=(1, 2, 3)).spec
        self.assertEqual(args["value"], [1., 2., 3.])
        with self.assertRaises(QueryError):
            edit._constant(self.socket, "FLOAT_COLOR", args["value"])
        with self.assertRaises(QueryError):
            edit._constant(self.socket, "FLOAT_VECTOR", [0., 6., 0.])

    def test_visibility(self):
        for field in ("hide_value", "hide_in_modifier"):
            with patch.object(self.socket, field, True), self.assertRaises(QueryError):
                edit._request(self.target, dict(attribute=None, value=1.))

    def test_attribute_checks(self):
        for field, value in (("data_type", "INT"), ("domain", "EDGE"), ("is_internal", True), ("data", [])):
            with patch.object(self.attr, field, value), self.assertRaises(QueryError):
                edit._request(self.target, dict(attribute="strength"))
        self.obj.vertex_groups["strength"] = object()
        with self.assertRaises(QueryError):
            edit._request(self.target, dict(attribute="strength"))

    def test_field(self):
        for field, value in (("is_linked", False), ("display_shape", "LINE")):
            with patch.object(self.port, field, value), self.assertRaises(QueryError):
                edit._request(self.target, dict(attribute="strength"))
        self.socket.force_non_field = True
        with self.assertRaises(QueryError):
            edit._request(self.target, dict(attribute="strength"))

    def test_missing_key_never_created(self):
        del self.mod["A_attribute_name"]
        with self.assertRaises(QueryError):
            selected(self.mod, "A")
        self.assertNotIn("A_attribute_name", self.mod)

    def test_roundtrip(self):
        before = deepcopy(dict(self.mod))
        original, bound, source = edit._request(self.target, dict(attribute="strength"))
        self.assertEqual(source["count"], 2)
        edit._write(self.record, self.target, bound)
        self.assertEqual(self.mod, dict(A=1., A_use_attribute=True, A_attribute_name="strength", B=7.))
        _, literal, _ = edit._request(self.target, dict(value=2., attribute=None))
        edit._write(self.record, self.target, literal)
        self.assertEqual(self.mod["A_attribute_name"], "strength")
        edit._write(self.record, self.target, original)
        self.assertEqual(dict(self.mod), before)

    def test_restore_precheck(self):
        with patch.object(edit, "locate", return_value=self.target), patch.object(edit, "protected", return_value=("base", [])):
            self.mod["A"] = 2.
            with self.assertRaises(QueryError) as caught:
                edit.restore(self.record)
            self.assertFalse(caught.exception.details["recovery_started"])
            self.obj.update_tag.assert_not_called()

    def test_effect_conflict(self):
        self.record["after"] = dict(geometry_id="before")
        with patch.object(edit, "_checked_target", return_value=self.target), patch.object(edit, "effect", return_value={}):
            with self.assertRaises(QueryError) as caught:
                edit.restore(self.record)
            self.assertEqual(caught.exception.code, "RESTORE_CONFLICT")
            self.obj.update_tag.assert_not_called()

    def test_timeout_before_restore(self):
        with patch.object(edit, "locate", side_effect=QueryError("TIMEOUT", "test")):
            with self.assertRaises(QueryError) as caught:
                edit.restore(self.record)
            self.assertEqual(caught.exception.code, "TIMEOUT")
            self.obj.update_tag.assert_not_called()

    def test_pending_order(self):
        self.record["kind"] = "geometry_input"
        with patch.dict(_changes._pending, dict(first=self.record, second=self.record), clear=True):
            r = bt.restore_model(token="first")
            self.assertEqual(r["error"]["code"], "RESTORE_CONFLICT")
            self.assertEqual(list(_changes._pending), ["first", "second"])

    def test_retained_on_preview_conflict(self):
        pending = {}
        with patch.object(edit, "restore", side_effect=QueryError("RESTORE_CONFLICT", "test")):
            with self.assertRaises(QueryError) as caught:
                edit._compensate(self.record, pending, "PREVIEW")
        token = caught.exception.details["recovery"]
        self.assertEqual(pending[token], self.record)
        self.assertIsNot(pending[token], self.record)

    def test_failed_restore_distinct(self):
        with patch.object(edit, "_checked_target", return_value=self.target):
            self.record["original"] = self.record["expected"].copy()
            with patch.object(edit, "_write", side_effect=RuntimeError()), self.assertRaises(QueryError) as caught:
                edit.restore(self.record)
            self.assertTrue(caught.exception.details["recovery_started"])
            self.assertEqual(caught.exception.code, "RESTORE_FAILED")
