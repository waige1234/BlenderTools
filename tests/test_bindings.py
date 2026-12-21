"""骨架绑定的静态证据。用缺少求值能力的合成宿主检查只读查询。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt
from test_queries import LayerObjects, block, geometry, instance


class Groups(list):
    def get(self, name):
        return next((g for g in self if g.name == name), None)


def modifier(name, rig):
    return Record(name=name, object=rig, type="ARMATURE", persistent_uid=43,
                  show_viewport=False, show_render=True, use_vertex_groups=True,
                  use_bone_envelopes=False, use_deform_preserve_volume=True,
                  use_multi_modifier=False, vertex_group="", invert_vertex_group=False)


class BindingTests(unittest.TestCase):
    def setUp(self):
        data = geometry(11, users=3)
        data.shape_keys = Record(key_blocks=["Basis", "Smile"])
        self.obj = instance("Target", 1, data)
        self.peer = instance("Outside", 2, data)
        self.obj.use_dynamic_topology_sculpting = self.peer.use_dynamic_topology_sculpting = False
        self.obj.vertex_groups = Groups([Record(name="Main", lock_weight=True),
                                         Record(name="Mask", lock_weight=False)])
        bones = [Record(use_deform=True), Record(use_deform=False)]
        arm = block("Bones", 20, bones=bones, pose_position="REST", is_editmode=False)
        self.rig = instance("Rig", 3, arm)
        self.rig.type = "ARMATURE"
        self.rig.library = block("Lib", 21)
        self.mod = modifier("Skin", self.rig)
        self.obj.modifiers = [Record(type="ARRAY"), self.mod, modifier("Other", None)]
        layer = LayerObjects([self.obj, self.rig])
        layer.active = self.obj
        scene = block("Scene", 30, objects=layer, frame_current=7, frame_subframe=0.25,
                      unit_settings=Record(system="METRIC", scale_length=1))
        self.context = Record(scene=scene, mode="OBJECT", view_layer=Record(objects=layer))
        host = Record(context=self.context, data=Record(objects=[self.peer, *layer]))
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **args):
        reply = bt.bindings(**args)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, code, **args):
        reply = bt.bindings(**args)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code, reply)

    def test_shared_mesh_full_stack_index_and_disabled_modifier(self):
        page = self.read(uid=1, name="Target", limit=1)
        self.assertEqual((page["owner_total"], page["owner_uids"], page["users"]), (2, [1], 3))
        self.assertTrue(page["shared"] and page["owners_truncated"])
        self.assertEqual((page["vertex_groups"], page["locked_groups"], page["shape_keys"]), (2, 1, 2))
        self.assertEqual((page["source"], page["uid"], page["data_uid"]), ("ORIGINAL", 1, 11))
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        first, = page["items"]
        self.assertEqual(first["object"], dict(name="Rig", uid=3, library_uid=21))
        self.assertEqual((first["index"], first["data_uid"], first["pose_position"]), (1, 20, "REST"))
        self.assertEqual((first["bone_total"], first["deform_total"]), (2, 1))
        self.assertTrue(first["available"] and first["show_render"] and not first["show_viewport"])
        self.assertEqual(first["status"], "OK")
        second = self.read(offset=1, fields=["index", "object", "available", "status", "bone_total"])
        self.assertEqual(second["items"], [dict(index=2, object=None, available=False,
                                                status="NO_TARGET", bone_total=None)])
        self.assertIsNone(second["next_offset"])
        self.assertEqual(self.read(offset=2)["items"], [])

    def test_armature_parent_alone_is_not_skinning(self):
        self.obj.parent = self.rig
        self.obj.parent_type, self.obj.parent_bone = "BONE", "Main"
        self.obj.modifiers = []
        self.obj.data.shape_keys = None
        page = self.read()
        self.assertEqual((page["total"], page["items"], page["shape_keys"]), (0, [], 0))
        self.assertEqual((page["parent"]["uid"], page["parent_object_type"], page["parent_type"],
                          page["parent_bone"]), (3, "ARMATURE", "BONE", "Main"))

    def test_mask_and_settings_are_reported_as_configured(self):
        self.mod.use_vertex_groups = False
        self.mod.use_multi_modifier = self.mod.use_bone_envelopes = self.mod.invert_vertex_group = True
        for name, expected in [("", None), ("Mask", True), ("mask", False)]:
            self.mod.vertex_group = name
            row = self.read(fields=bt.help("bindings")["fields"])["items"][0]
            self.assertIs(row["mask_exists"], expected)
            self.assertEqual((row["persistent_uid"], row["vertex_group"]), (43, name))
            self.assertTrue(row["use_multi_modifier"] and row["use_bone_envelopes"])
            self.assertTrue(row["invert_vertex_group"] and not row["use_vertex_groups"])

    def test_unsafe_target_never_reads_bones(self):
        del self.rig.data.bones
        self.rig.data.is_editmode = True
        self.assertEqual(self.read()["items"][0]["status"], "EDIT_ARMATURE")
        self.rig.is_evaluated = True
        self.assertEqual(self.read()["items"][0]["status"], "EVALUATED")
        self.mod.object = self.peer
        self.assertEqual(self.read()["items"][0]["status"], "INVALID_TARGET")

    def test_weight_paint_and_pose_no_mode_switch(self):
        for context, mode in [("PAINT_WEIGHT", "WEIGHT_PAINT"), ("POSE", "OBJECT")]:
            self.context.mode, self.obj.mode = context, mode
            self.assertEqual(self.read()["mode"], mode)
            self.assertEqual((self.context.mode, self.obj.mode), (context, mode))

    def test_reject_wrong_mesh_or_unsafe_owner_beyond_sample(self):
        self.error("NOT_MESH", uid=3)
        self.error("IDENTITY_MISMATCH", uid=1, name="Rig")
        self.peer.use_dynamic_topology_sculpting = True
        self.error("DYNTOPO", limit=1)
        self.peer.use_dynamic_topology_sculpting = False
        self.obj.data.is_editmode = True
        self.error("WRONG_MODE")
        self.obj.data.is_editmode = False
        self.obj.data.is_evaluated = True
        self.error("EVALUATED")

    def test_invalid_arguments(self):
        for args in (dict(offset=-1), dict(uid=False), dict(fields=["weights"]), dict(limit=0),
                     dict(name=" "), dict(fields=["index", "index"]), dict(source="EVALUATED")):
            self.error("INVALID_ARGUMENT", **args)


if __name__ == "__main__":
    unittest.main()
