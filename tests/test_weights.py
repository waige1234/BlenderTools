"""用合成组与稀疏权重检查绑定定位、顶点问题、分类分页与锁定组预览。"""

from copy import deepcopy
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt
from test_bindings import Groups, modifier
from test_queries import LayerObjects, block, geometry, instance


def vertex(index, pairs):
    return Record(index=index, groups=[Record(group=i, weight=w) for i, w in pairs])


class WeightTests(unittest.TestCase):
    def setUp(self):
        mesh = geometry(11, users=1)
        mesh.shape_keys = None
        rows = [
            [], [(0, 0.0), (3, 0.25), (4, 0.75)], [(0, 0.25), (1, 0.25), (2, 0.25), (3, 1.0)],
            [(0, 0.5), (1, 0.5), (4, 1.0)], [(1, 1.0), (2, 0.25)], [(0, 0.5)],
            [(1, 0.25), (2, 0.5)], [(0, 0.0), (1, 1.0), (2, 0.0)], [(0, 1.0)],
        ]
        mesh.vertices = [vertex(i, row) for i, row in enumerate(rows)]
        self.obj = instance("Skin", 1, mesh)
        self.obj.use_dynamic_topology_sculpting = False
        names = ["A", "B", "C", "Helper", "Ghost", "Empty"]
        self.obj.vertex_groups = Groups(Record(index=i, name=name, lock_weight=i in (0, 5))
                                        for i, name in enumerate(names))
        bones = [Record(name=name, use_deform=name != "Helper") for name in names[:4]]
        arm = block("Bones", 20, bones=bones, pose_position="POSE", is_editmode=False)
        self.rig = instance("Rig", 3, arm)
        self.rig.type = "ARMATURE"
        self.mod = modifier("Suit", self.rig)
        self.mod.show_viewport = True
        self.obj.modifiers = [self.mod]
        layer = LayerObjects([self.obj, self.rig])
        layer.active = self.obj
        scene = block("Scene", 30, objects=layer, frame_current=7, frame_subframe=0.25,
                      unit_settings=Record(system="METRIC", scale_length=1))
        context = Record(scene=scene, mode="OBJECT", view_layer=Record(objects=layer))
        self.host = Record(context=context, data=Record(objects=list(layer)))
        modules = patch.dict(sys.modules, {"bpy": self.host})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, tool="weights", **args):
        reply = bt.call(tool, **args)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, code, tool="weights", **args):
        reply = bt.call(tool, **args)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code, reply)

    def test_argument_validation(self):
        for tool in ("weights", "weight_groups"):
            for args in (dict(uid=0), dict(armature_uid=True), dict(armature_uid=-1), dict(limit=101),
                         dict(modifier=" "), dict(offset=1.0), dict(fields=["unknown"]), dict(source="EDIT")):
                self.error("INVALID_ARGUMENT", tool, **args)
        for args in (dict(issue="unknown"), dict(issue=[]), dict(max_influences=False),
                     dict(max_influences=1.0), dict(max_influences=0), dict(tolerance=True),
                     dict(tolerance=float("nan")), dict(tolerance=float("inf")), dict(tolerance=-1),
                     dict(max_influences=2**31), dict(tolerance=1)):
            self.error("INVALID_ARGUMENT", **args)
        for args in (dict(kind="deform"), dict(kind=[]), dict(locked=0), dict(locked="yes")):
            self.error("INVALID_ARGUMENT", "weight_groups", **args)

    def test_batch_preflight_before_read(self):
        with patch.object(bt, "_read") as read:
            report = bt.batch([{"tool": "weight_groups"}, {"tool": "weights", "args": {"tolerance": -1}}])
            read.assert_not_called()
        self.assertEqual((report["phase"], report["failed_index"], report["completed"]), ("preflight", 1, 0))
        self.assertEqual(report["error"]["code"], "INVALID_ARGUMENT")

    def test_binding_is_never_guessed_from_parent_or_first_modifier(self):
        self.obj.parent, self.obj.parent_type = self.rig, "OBJECT"
        self.obj.modifiers = []
        self.error("NO_BINDING")
        self.obj.modifiers = [modifier("None", None)]
        self.error("BINDING_UNAVAILABLE", "weight_groups")
        self.obj.modifiers = [self.mod, modifier("Second", self.rig)]
        self.error("AMBIGUOUS_BINDING")
        self.error("AMBIGUOUS_BINDING", "weight_groups", armature_uid=3)
        self.error("MODIFIER_NOT_FOUND", modifier="suit")
        self.error("IDENTITY_MISMATCH", modifier="Suit", armature_uid=20)
        selected = self.read(modifier="Second", armature_uid=3)
        self.assertEqual((selected["modifier_index"], selected["armature_data_uid"]), (1, 20))
        self.assertFalse(selected["show_viewport"])

    def test_target_selection_changes_group_mapping_for_same_mesh(self):
        other = instance("Other", 5, block("Empty", 22, bones=[], pose_position="REST", is_editmode=False))
        other.type = "ARMATURE"
        self.host.data.objects.append(other)
        self.obj.modifiers.append(modifier("Other", other))
        self.error("IDENTITY_MISMATCH", armature_uid=5, modifier="Suit")
        report = self.read(armature_uid=5)
        self.assertEqual((report["armature_uid"], report["modifier_index"]), (5, 1))
        self.assertEqual(report["unbound"]["count"], 9)
        self.assertEqual(report["group_counts"], dict(DEFORM=0, AUXILIARY=0, UNMATCHED=6))
        self.assertEqual(self.read(armature_uid=3)["unbound"]["count"], 2)

    def test_group_flags_samples_and_empty_group(self):
        self.mod.vertex_group = "Ghost"
        page = self.read("weight_groups", kind="UNMATCHED", locked=False)
        self.assertEqual(page["group_counts"], dict(DEFORM=3, AUXILIARY=1, UNMATCHED=2))
        self.assertEqual(page["items"], [dict(index=4, name="Ghost", kind="UNMATCHED",
                                               locked=False, mask=True, assignments=2, positive=2)])
        fields = ["index", "vertices", "assignments", "max_weight"]
        page = self.read("weight_groups", locked=True, fields=fields, limit=1)
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.assertEqual(page["items"], [dict(index=0, assignments=6, positive=4,
                                               max_weight=1.0, vertices=[2], vertices_truncated=True)])
        empty = self.read("weight_groups", locked=True, fields=fields, offset=1)
        self.assertEqual(empty["items"], [dict(index=5, assignments=0, positive=0,
                                                max_weight=None, vertices=[], vertices_truncated=False)])

    def test_filters_use_positive_entries_and_original_vertex_numbers(self):
        cases = dict(UNBOUND=[0, 1], SUM=[2, 4, 5, 6], OVER_LIMIT=[2], LOCKED=[2, 3, 5, 8],
                     UNMATCHED=[1, 3], AUXILIARY=[1, 2], ANY=[0, 1, 2, 4, 5, 6])
        for issue, indices in cases.items():
            with self.subTest(issue=issue):
                page = self.read(issue=issue, fields=["index"], max_influences=2)
                self.assertEqual(page["items"], [{"index": i} for i in indices])
                self.assertEqual((page["total"], page["affected"], page["vertices"]), (len(indices), 6, 9))
        row = self.read()["items"][7]
        self.assertEqual((row["influences"], row["weight_sum"], row["issues"]), (1, 1.0, []))

    def test_filtered_page_keeps_whole_mesh_counts_and_whole_vertex(self):
        page = self.read(issue="SUM", fields=["index", "issues", "entries", "preview"],
                         max_influences=2, limit=1)
        self.assertEqual((page["total"], page["next_offset"]), (4, 1))
        self.assertEqual(page["unbound"], dict(count=2, indices=[0], truncated=True))
        self.assertEqual(page["sum_anomalies"], dict(count=4, indices=[2], truncated=True))
        self.assertEqual(page["over_limit"], dict(count=1, indices=[2], truncated=False))
        row, = page["items"]
        self.assertEqual(row["issues"], ["SUM", "OVER_LIMIT"])
        self.assertEqual(row["preview"]["blockers"], ["OVER_LIMIT"])
        self.assertEqual((row["entry_total"], len(row["entries"]), row["entries_truncated"]), (4, 1, True))
        end = self.read(issue="SUM", offset=4)
        self.assertEqual((end["items"], end["next_offset"], end["affected"]), ([], None, 6))

    def test_preview_uses_all_deform_entries_and_protects_locked_group(self):
        before = deepcopy(self.obj)
        page = self.read(issue="SUM", fields=["preview", "locked_sum"], limit=1)
        row, = page["items"]
        proposal = row["preview"]
        self.assertEqual((proposal["status"], row["locked_sum"], proposal["before_sum"],
                          proposal["after_sum"]), ("READY", 0.25, 0.75, 1.0))
        self.assertEqual(proposal["changes"], [dict(index=1, name="B", before=0.25, after=0.375)])
        self.assertTrue(proposal["changes_truncated"] and proposal["change_total"] == 2)
        rows = self.read(fields=["preview"])["items"]
        self.assertEqual(rows[1]["preview"]["blockers"], ["UNBOUND"])
        self.assertEqual(rows[5]["preview"]["blockers"], ["NO_ADJUSTABLE"])
        self.assertEqual(rows[8]["preview"]["status"], "NO_CHANGE")
        self.assertEqual(self.obj, before)

    def test_inclusive_tolerance_and_limit(self):
        page = self.read(max_influences=3, tolerance=0.25)
        self.assertEqual(page["sum_anomalies"]["indices"], [5])
        self.assertEqual(page["over_limit"]["count"], 0)
        self.assertEqual(page["affected"], 3)

    def test_bad_members_outside_page_are_not_hidden(self):
        vertices = self.obj.data.vertices
        for pairs, error in [
                ([(99, 1.0)], "INVALID_GROUP"), ([(0, 0.25), (0, 0.75)], "INVALID_GROUP"),
                ([(4, float("nan"))], "INVALID_WEIGHT"), ([(1, -0.5)], "INVALID_WEIGHT"),
                ([(0, 1.25)], "INVALID_WEIGHT"), ([(3, float("inf"))], "INVALID_WEIGHT")]:
            vertices[-1] = vertex(8, pairs)
            self.error(error, limit=1, issue="UNBOUND")
            self.error(error, "weight_groups", kind="AUXILIARY", limit=1)
        self.obj.vertex_groups[-1].index = 1
        self.error("INVALID_GROUP", "weight_groups", fields=["name"])

    def test_empty_mesh_and_no_groups(self):
        self.obj.data.vertices = []
        report = self.read()
        self.assertEqual((report["affected"], report["total"], report["items"]), (0, 0, []))
        self.obj.vertex_groups.clear()
        self.obj.data.vertices = [vertex(0, [])]
        self.assertEqual(self.read("weight_groups")["items"], [])
        self.assertEqual(self.read()["unbound"]["indices"], [0])


if __name__ == "__main__":
    unittest.main()
