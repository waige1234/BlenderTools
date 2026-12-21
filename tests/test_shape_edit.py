"""形态键局部写入预检、单精度效果和故障时的副本保护。"""

from dataclasses import dataclass
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _shape_edit as edit
from BlenderTools._core import QueryError, time_budget
from BlenderTools._plans import digest


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.args = dict(uid=42, key="表情", indices=[2, 0], delta=(0, 0, 0.5))

    def test_batch_and_validation_before_host(self):
        info = bt.help("plan_shape_edit")
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertEqual(info["limit"], [1, 100])
        for name, rejected in {
            "uid": [None, True, 0], "key": ["", "  ", "\0", False, "\ud800"],
            "indices": [[], [True], [1.0], [1, 1], [-1], [2**31], list(range(10001))],
            "delta": [False, None, [], [1, 2], [True, 2, 3], [0, 0, float("nan")],
                      [0, 1, float("inf")], [1, -1e39, 0], [10**400, 1, 2]],
            "limit": [0, False, 101],
        }.items():
            for value in rejected:
                result = bt.batch([info["example"], dict(tool="plan_shape_edit",
                                                         args={**self.args, name: value})])
                self.assertEqual(result["completed"], 0)
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_rebuild_and_recovery(self):
        spec = bt._prepare("plan_shape_edit", self.args).spec
        self.assertEqual(spec["indices"], [0, 2])
        self.args["indices"].clear()
        incoming = json.loads(json.dumps(dict(args=spec)))
        with patch.object(edit, "execute", return_value={"changed_count": 2}) as execute:
            self.assertEqual(bt.model(plan=incoming, keep=True)["data"]["changed_count"], 2)
        request, plan, keep, pending = execute.call_args.args
        self.assertIsInstance(request, edit.ShapePlan)
        self.assertTrue(keep)
        self.assertIs(_changes._pending, pending)
        incoming["args"]["delta"].clear()
        self.assertEqual(plan["args"], spec)
        self.assertEqual(request.spec, spec)
        record = dict(kind="shape", spec=spec)
        with patch.dict(pending, test=record), patch.object(edit, "restore", side_effect=[
                QueryError("RESTORE_CONFLICT", "外改"), {"vertices": 3}]):
            self.assertEqual(bt.restore_model(token="test")["error"]["code"], "RESTORE_CONFLICT")
            self.assertIs(pending["test"], record)
            self.assertTrue(bt.restore_model(token="test")["data"]["restored"])
            self.assertEqual(bt.restore_model(token="test")["error"]["code"], "UNKNOWN_RECOVERY")

    def test_failed_plan_does_not_enter_transaction(self):
        plan = dict(args=bt._prepare("plan_shape_edit", self.args).spec, blockers=[], ready=False)
        for status, expected in (("NO_CHANGE", "NO_CHANGE"), ("BLOCKED", "SHAPE_BLOCKED"),
                                 ("forged", "STALE_PLAN")):
            actual = dict(plan, status=status if status != "forged" else "READY")
            with patch.object(edit.ShapePlan, "assess", return_value=(actual, None, None, None)), \
                    patch.object(edit, "transaction") as create:
                self.assertEqual(bt.model(plan=dict(plan, status=status))["error"]["code"], expected)
                create.assert_not_called()


class Values(unittest.TestCase):
    def setUp(self):
        self.obj = NS(data=object(), vertex_groups={"Mask": 2}, show_only_shape_key=False)
        self.block = NS(name="Leaf", vertex_group="Mask", lock_shape=False,
                        data=[NS(co=[0, 0, 1]), NS(co=[2, 0, 1]), NS(co=[1, 0, 1])])
        self.mesh = NS(vertices=[NS(groups=[NS(group=2, weight=0.5)]),
                                 NS(groups=[]), NS(groups=[NS(group=2, weight=0)])])
        self.keys = NS(reference_key=object(), use_relative=True, is_editable=True, user=self.obj.data,
                       library=None, override_library=None)
        self.graph = {"Leaf": {"status": "OK", "dependents": []}}
        self.spec = dict(indices=[0, 1, 2], delta=[0, 0, 0.25], limit=1)

    def test_structural_protections(self):
        args = self.keys, self.block, self.graph, self.obj, dict(incoming=0, outgoing=0)
        self.assertEqual(edit._key_blockers(*args), [])
        self.keys.reference_key = self.block
        self.keys.use_relative = self.keys.is_editable = False
        self.obj.show_only_shape_key = self.block.lock_shape = True
        self.obj.vertex_groups.clear()
        self.graph["Leaf"]["dependents"].append("Child")
        self.graph["Other"] = {"status": "CYCLE"}
        args[-1].update(incoming=1, outgoing=1)
        self.assertEqual(set(edit._key_blockers(*args)),
                         {"BASIS", "ABSOLUTE_KEYS", "KEY_OWNERSHIP", "LOCKED_SHAPE", "PINNED_SHAPE",
                          "DEPENDENT_KEYS", "INVALID_RELATIONS", "MISSING_MASK", "DRIVEN_KEYS", "DRIVER_TARGET"})

    def test_mask_never_multiplies_storage(self):
        details, changes = edit._propose(self.spec, self.mesh, self.block, 2, 1)
        self.assertEqual(details["changed_count"], 3)
        self.assertTrue(details["changes_truncated"])
        self.assertEqual(details["zero_mask_count"], 2)
        self.assertEqual([c["mask_weight"] for c in changes], [0.5, 0, 0])
        self.assertTrue(all(c["after"][2] == 1.25 for c in changes))
        self.assertEqual(edit._propose(self.spec, self.mesh, self.block, None, 1)[0]["zero_mask_count"], 0)
        self.spec.update(indices=[3])
        with self.assertRaises(QueryError) as caught:
            edit._propose(self.spec, self.mesh, self.block, None, 1)
        self.assertEqual(caught.exception.code, "INDEX_OUT_OF_RANGE")

    def test_precision_timeout_overflow_and_no_change(self):
        self.spec.update(delta=[0, 0, 1e-10])
        self.assertEqual(edit._propose(self.spec, self.mesh, self.block, None, 1)[1], [])
        after = edit._point([0.0, 0.0, 0.0], [0.1, 0.5, -2.0])
        self.assertEqual(after, [0.10000000149011612, 0.5, -2.0])
        with self.assertRaises(QueryError):
            edit._point([0, 0, 3e38], [0, 0, 3e38])
        with self.assertRaises(QueryError) as caught, time_budget(1e-20):
            edit._propose(self.spec, self.mesh, self.block, None, 1)
        self.assertEqual(caught.exception.code, "TIMEOUT")

    def test_snapshot_protects_unselected_coordinate_after_write_error(self):
        @dataclass
        class Data:
            keys: tuple

            def signature(self):
                return digest(vars(self))

        def read(copy):
            return Data(((), tuple(tuple(p.co) for p in copy.shape_keys.key_blocks[1].data)))

        copy = NS(shape_keys=NS(key_blocks=[None, self.block]), update=lambda: None)
        data = read(copy)
        changes = edit._propose(self.spec, self.mesh, self.block, None, 1)[1]
        record = dict(source_id=data.signature(), copy_id=data.signature())

        def interrupt(mesh, change):
            edit._write(mesh, change)
            mesh.shape_keys.key_blocks[1].data[2].co[1] = 12
            raise RuntimeError

        with self.assertRaises(RuntimeError):
            edit.prepare_copy(copy, data, record, changes, read=read, expected=edit._expected, write=interrupt)
        self.assertEqual(record["source_id"], record["copy_id"])
        self.assertNotEqual(record["copy_id"], read(copy).signature())

    def test_skipped_assignment_cannot_be_claimed(self):
        change = edit._propose(self.spec, self.mesh, self.block, None, 1)[1][0]
        copy = NS(shape_keys=NS(key_blocks=[None, self.block]))
        self.block.lock_shape = True
        with self.assertRaises(QueryError):
            edit._write(copy, change)
        self.assertEqual(self.block.data[0].co, change["before"])
