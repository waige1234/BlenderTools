"""材质计划、插口保护和事务边界的无宿主测试。"""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _material_edit as edit, _material_state as state
from BlenderTools._core import QueryError


def pin(node, identifier):
    return NS(node=node, identifier=identifier, enabled=True, is_unavailable=False, links=[],
              is_multi_input=False, bl_idname="NodeSocketColor", type="RGBA", link_limit=4095)


def node(name):
    n = NS(name=name, type="GROUP", mute=False)
    n.inputs, n.outputs = [pin(n, "in")], [pin(n, "one"), pin(n, "two")]
    return n


class MaterialEdit(unittest.TestCase):
    def setUp(self):
        self.args = dict(uid=7, slot=0, material_uid=9, path=["A", "B"], node="sink",
                         identifier="in", replacement=dict(node="new", identifier="two"))
        self.a, self.b, self.c = [node(n) for n in ("old", "sink", "new")]
        edge = NS(from_node=self.a, to_node=self.b, from_socket=self.a.outputs[1], to_socket=self.b.inputs[0])
        self.b.inputs[0].links = [edge]
        self.tree = NS(nodes={n.name: n for n in (self.a, self.b, self.c)}, links=[edge])

    def error(self, code, fn, *args):
        with self.assertRaises(QueryError) as raised:
            fn(*args)
        self.assertEqual(raised.exception.code, code)

    def test_unsafe_arguments(self):
        for k, v in (("uid", True), ("material_uid", -1), ("slot", False), ("slot", -1),
                     ("slot", 1.0), ("node", ""), ("identifier", "a\0b"), ("path", "A/B"),
                     ("path", ["A"]*9), ("path", [None]), ("replacement", {}),
                     ("replacement", dict(node="x", identifier="y", path=[])),
                     ("replacement", dict(node="x", identifier=False))):
            with self.subTest(k=k, v=v):
                result = bt.plan_material_edit(**dict(self.args, **{k: v}))
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_disconnect_requires_explicit_choice(self):
        self.args.pop("replacement")
        self.assertEqual(bt.plan_material_edit(**self.args)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.plan_material_edit(**self.args, replacement=None)["error"]["code"], "NO_HOST")

    def test_detached_arguments(self):
        plan = edit.plan_material_edit(**self.args)
        self.args["path"].clear()
        self.args["replacement"]["identifier"] = "one"
        self.assertEqual(plan.spec["path"], ["A", "B"])
        self.assertEqual(plan.spec["replacement"]["identifier"], "two")
        self.assertEqual(bt.model(plan={"args": plan.spec})["error"]["code"], "NO_HOST")

    def test_batch_rejects_before_read(self):
        steps = [dict(tool="plan_material_edit", args=self.args), dict(tool="model")]
        out = bt.batch(steps)
        self.assertEqual((out["completed"], out["error"]["code"]), (0, "WRITE_IN_BATCH"))

    def test_link_identity(self):
        self.assertEqual(edit._inspect(self.tree, self.args), dict(node="old", identifier="two"))
        self.c.outputs[0].identifier = "two"
        self.error("NOT_FOUND", edit._inspect, self.tree, self.args)

    def test_socket_flags(self):
        for name, value in (("is_multi_input", True), ("enabled", False), ("is_unavailable", True),
                            ("bl_idname", "NodeSocketVirtual")):
            with patch.object(self.b.inputs[0], name, value):
                self.error("UNSAFE_SOCKET", edit._inspect, self.tree, self.args)
        self.c.mute = True
        self.error("UNSAFE_SOCKET", edit._inspect, self.tree, self.args)

    def test_cycle(self):
        other = node("branch")
        self.tree.links.extend([NS(from_node=self.b, to_node=other), NS(from_node=other, to_node=self.c)])
        self.error("LINK_CYCLE", edit._inspect, self.tree, self.args)
        self.assertTrue(edit._cycle(self.tree, "sink", "sink"))

    def test_limit_type_and_empty(self):
        self.c.outputs[1].link_limit = 0
        self.error("LINK_LIMIT", edit._inspect, self.tree, self.args)
        self.c.outputs[1].type = "VECTOR"
        self.error("TYPE_MISMATCH", edit._inspect, self.tree, self.args)
        self.b.inputs[0].links.clear()
        self.error("NOT_LINKED", edit._inspect, self.tree, self.args)

    def test_no_change_and_stale(self):
        plan = dict(ready=False, guard="initial")
        self.error("NO_CHANGE", edit.execute, lambda: plan, plan, False, {})
        self.error("STALE_PLAN", edit.execute, lambda: plan, dict(plan, ready=True), True, {})

    def test_read_only_data(self):
        item = NS(library=None, override_library=None, is_editable=True, is_missing=False,
                  is_evaluated=False, is_runtime_data=False)
        state.local(item)
        for attr in vars(item):
            with patch.object(item, attr, attr != "is_editable"):
                self.error("READ_ONLY", state.local, item)

    def test_changed_or_missing_blocks_stop_restore(self):
        record = dict(spec={}, copies=[2, 3], expected="same")
        with patch.object(edit, "_rollback") as rollback:
            with patch.object(edit, "snapshot", return_value="changed"):
                self.error("RESTORE_CONFLICT", edit.restore, record)
            with patch.object(edit, "snapshot", side_effect=ReferenceError):
                self.error("RESTORE_CONFLICT", edit.restore, record)
            with patch.object(edit, "snapshot", side_effect=QueryError("TIMEOUT", "expired")):
                self.error("TIMEOUT", edit.restore, record)
            rollback.assert_not_called()

    def test_no_force_remove(self):
        blocks = NS(materials=NS(), node_groups=NS())
        for item in (NS(users=1, use_fake_user=False), NS(users=0, use_fake_user=True)):
            with patch.object(edit, "resolve", return_value=item):
                self.error("CHANGE_MISMATCH", edit._remove, NS(data=blocks), [12])
