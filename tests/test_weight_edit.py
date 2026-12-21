"""离线核对可恢复权重计划、保护范围与中断时的副本归属。"""

from dataclasses import dataclass
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _weight_edit as edit
from BlenderTools._core import QueryError
from BlenderTools._plans import digest


class WeightPlanTests(unittest.TestCase):
    def setUp(self):
        self.args = dict(uid=4, modifier="Bind", armature_uid=8, indices=[2, 0],
                         operation="SET", values={"B": 0.25})

    def test_discovery_batch_and_identity(self):
        doc = bt.help("plan_weight_edit")
        self.assertTrue(doc["batch"] and doc["read_only"])
        self.assertEqual(doc["operations"], ["SET", "NORMALIZE"])
        self.assertEqual(doc["limit"], [1, 100])
        for key in ("uid", "modifier", "armature_uid", "indices", "operation", "values"):
            args = dict(self.args)
            del args[key]
            result = bt.batch([doc["example"], dict(tool="plan_weight_edit", args=args)])
            self.assertEqual(result["completed"], 0)
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        result = bt.batch([doc["example"], dict(tool="model", args={})])
        self.assertEqual(result["error"]["code"], "WRITE_IN_BATCH")

    def test_rebuild_copy_and_dispatch(self):
        request = bt._prepare("plan_weight_edit", self.args)
        plan = json.loads(json.dumps(dict(args=request.spec, status="READY")))
        with patch.object(edit, "execute", return_value={"changed_count": 1}) as execute:
            self.assertEqual(bt.model(plan=plan, keep=True)["data"]["changed_count"], 1)
        rebuilt, supplied, keep, pending = execute.call_args.args
        self.assertIsInstance(rebuilt, edit.WeightPlan)
        self.assertIs(pending, _changes._pending)
        self.assertTrue(keep)
        plan["args"]["values"].clear()
        self.assertEqual(rebuilt.spec, request.spec)
        self.assertEqual(supplied["args"], request.spec)

    def test_stale_and_blocked_never_create_a_copy(self):
        request = bt._prepare("plan_weight_edit", self.args)
        for status, incoming, code in (("READY", "OLD", "STALE_PLAN"),
                                       ("NO_CHANGE", "NO_CHANGE", "NO_CHANGE"),
                                       ("BLOCKED", "BLOCKED", "WEIGHT_BLOCKED")):
            current = dict(args=request.spec, status=status, ready=status == "READY", blockers=[])
            with patch.object(edit.WeightPlan, "assess", return_value=(current, None, None, None)), \
                    patch.object(edit, "_transaction") as transaction:
                result = bt.model(plan=dict(current, status=incoming), keep=True)
                self.assertEqual(result["error"]["code"], code)
                transaction.assert_not_called()

    def test_conflict_preserves_recovery_for_retry(self):
        record = dict(kind="weight", spec={"uid": 4})
        conflict = QueryError("RESTORE_CONFLICT", "外部修改")
        with patch.dict(_changes._pending, {"private": record}), \
                patch.object(edit, "restore", side_effect=[conflict, {"count": 3}]):
            restore = lambda: bt.restore_model(token="private")
            self.assertEqual(restore()["error"]["code"], "RESTORE_CONFLICT")
            self.assertIs(_changes._pending["private"], record)
            self.assertTrue(restore()["data"]["restored"])
            self.assertEqual(restore()["error"]["code"], "UNKNOWN_RECOVERY")

    def test_muted_dependency_outside_sample_and_modifier_mask(self):
        keys = NS(key_blocks=[NS(name="One", vertex_group="Mask"),
                              NS(name="Two", vertex_group="B", mute=True, value=0)])
        mesh, mod = NS(shape_keys=keys), NS(vertex_group="A", invert_vertex_group=True)
        details, reasons = edit._dependencies(mesh, mod, [{"name": "A"}, {"name": "B"}], 1)
        self.assertEqual(reasons, ["MODIFIER_MASK", "SHAPE_KEY_MASK"])
        self.assertEqual(details["shape_mask_hits"], [{"key": "Two", "group": "B"}])
        self.assertEqual(details["shape_mask_total"], 2)
        self.assertEqual(edit._dependencies(mesh, mod, [{"name": "C"}], 1)[1], [])

    def test_unsupported_bindings(self):
        rig = NS(mode="OBJECT", data=NS(bones=[NS(use_deform=True, bbone_segments=1)],
                                         pose_position="POSE"))
        mod = NS(object=rig, show_viewport=True, use_vertex_groups=True, use_bone_envelopes=False,
                 use_multi_modifier=False, use_deform_preserve_volume=False, vertex_group="")
        obj = NS(modifiers=[mod], data=NS(shape_keys=None), vertex_groups={})
        layer = NS(objects=[rig])
        self.assertEqual(edit._unsupported(obj, mod, layer), [])
        for name in ("show_viewport", "use_vertex_groups", "use_bone_envelopes",
                     "use_multi_modifier", "use_deform_preserve_volume"):
            with patch.object(mod, name, not getattr(mod, name)):
                self.assertIn("UNSUPPORTED_BINDING", edit._unsupported(obj, mod, layer))
        obj.modifiers.append(mod)
        mod.vertex_group = "Missing"
        obj.data.shape_keys = NS(use_relative=False)
        rig.data.pose_position = "REST"
        rig.data.bones[0].bbone_segments = 3
        self.assertEqual(set(edit._unsupported(obj, mod, NS(objects=[]))),
                         {"MODIFIER_STACK", "MISSING_MASK", "UNSUPPORTED_SHAPE_KEYS",
                          "ARMATURE_STATE", "SEGMENTED_BONE", "ARMATURE_OUTSIDE_LAYER"})


@dataclass
class Sample:
    weights: list
    other: int = 0

    def signature(self):
        return digest(vars(self))


class CopyTests(unittest.TestCase):
    def setUp(self):
        self.data = Sample([((1, 0.125), (3, 0.375)), ((1, 0.5),)])
        self.copy = NS(vertices=[NS(groups=[NS(group=g, weight=w) for g, w in row])
                                 for row in self.data.weights], other=0, update=lambda: None)
        self.changes = [dict(vertex=0, index=i, before=b, after=a)
                        for i, b, a in ((1, 0.125, 0.25), (3, 0.375, 0.75))]
        self.record = dict(source_id=self.data.signature(), copy_id=self.data.signature())
        mock = patch.object(edit, "snapshot", self.snapshot)
        mock.start()
        self.addCleanup(mock.stop)

    @staticmethod
    def snapshot(mesh):
        return Sample([tuple((g.group, g.weight) for g in v.groups) for v in mesh.vertices], mesh.other)

    def prepare(self):
        return edit._prepare(self.copy, self.data, self.record, self.changes)

    def test_full_write_and_no_reuse_of_old_weight(self):
        wanted = self.prepare()
        self.assertEqual(wanted, Sample([((1, 0.25), (3, 0.75)), ((1, 0.5),)]).signature())
        self.assertEqual(self.data.signature(), self.record["source_id"])
        with self.assertRaisesRegex(QueryError, "分组记录"):
            edit._write(self.copy, self.changes[0])

    def test_interruption_before_second_write_recognizes_only_first(self):
        write = edit._write
        def stop(copy, change):
            if change["index"] == 3:
                raise QueryError("TIMEOUT", "模拟超时")
            write(copy, change)

        with patch.object(edit, "_write", side_effect=stop), self.assertRaises(QueryError) as ctx:
            self.prepare()
        self.assertEqual(ctx.exception.code, "TIMEOUT")
        self.assertEqual(self.record["copy_id"], edit._expected(self.data, self.changes[:1]))
        self.assertEqual(self.record["copy_id"], self.snapshot(self.copy).signature())

    def test_unrelated_edit_never_claims_copy(self):
        def external():
            self.copy.other += 1
        self.copy.update = external
        with self.assertRaisesRegex(QueryError, "受保护属性"):
            self.prepare()
        self.assertEqual(self.record["copy_id"], self.record["source_id"])
        self.assertNotEqual(self.record["copy_id"], self.snapshot(self.copy).signature())
