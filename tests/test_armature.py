"""用合成骨架核对静止骨与编辑骨来源、层级和骨骼集合。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt
from test_queries import LayerObjects, block, instance


def bone(name, y, parent=None):
    return Record(name=name, parent=parent, use_connect=bool(parent), use_deform=True,
                  head_local=(0, y, 0), tail_local=(0, y + 1, 0), length=1,
                  head=(0, 0, 0), tail=(0, 1, 0), collections=[],
                  matrix_local=((1, 0, 0, 0), (0, 1, 0, y), (0, 0, 1, 0), (0, 0, 0, 1)),
                  inherit_scale="FULL", use_inherit_rotation=True, use_local_location=False)


def collection(name, bones, parent=None):
    group = Record(name=name, parent=parent, bones=bones, is_visible=True,
                   is_visible_ancestors=True, is_visible_effectively=True,
                   is_solo=False, is_editable=True, is_local_override=False)
    for member in bones:
        member.collections.append(group)
    return group


class ArmatureTests(unittest.TestCase):
    def setUp(self):
        root = bone("Root", 0)
        mid = bone("Mid", 1, root)
        tip = bone("Tip", 2, mid)
        tip.use_deform = False
        body = collection("Body", [root, mid])
        limb = collection("Limb", [mid, tip], body)
        empty = collection("Empty", [], limb)
        body.is_visible = False
        body.is_visible_effectively = False
        limb.is_visible_ancestors = False
        limb.is_solo = True
        self.rig = block("Rig", 11, users=3, pose_position="POSE", is_editmode=False,
                         bones=[root, mid, tip, bone("Other", 0)],
                         collections_all=[empty, body, limb])
        self.obj, peer = instance("A", 1, self.rig), instance("B", 2, self.rig)
        self.obj.type = peer.type = "ARMATURE"
        self.layer = LayerObjects([self.obj, instance("Empty", 3)])
        self.layer.active = self.obj
        scene = Record(objects=self.layer, frame_current=12, frame_subframe=0.5,
                       unit_settings=Record(system="METRIC", scale_length=0.01))
        self.context = Record(scene=scene, mode="OBJECT", view_layer=Record(objects=self.layer))
        host = Record(context=self.context, data=Record(objects=[peer, *self.layer]))
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def data(self, reply):
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, reply, code):
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code, reply)

    def test_original_order_hierarchy_and_ownership(self):
        page = self.data(bt.armature(uid=1, name="A", limit=2))
        self.assertEqual((page["uid"], page["data_uid"], page["source"], page["space"]),
                         (1, 11, "REST", "ARMATURE"))
        self.assertEqual((page["bone_total"], page["root_total"], page["collection_total"]), (4, 2, 3))
        self.assertEqual((page["users"], page["owner_total"], page["owner_uids"]), (3, 2, [1, 2]))
        self.assertTrue(page["shared"])
        self.assertEqual((page["next_offset"], page["total"]), (2, 4))
        self.assertEqual([r["name"] for r in page["items"]], ["Root", "Mid"])
        self.assertNotIn("matrix", page["items"][0])
        second = self.data(bt.armature(offset=page["next_offset"], limit=2))
        self.assertIsNone(second["next_offset"])
        tip, other = second["items"]
        self.assertEqual((tip["parent"], tip["depth"], tip["head"], tip["tail"]),
                         ("Mid", 2, [0, 2, 0], [0, 3, 0]))
        self.assertTrue(tip["connected"] and not tip["deform"])
        self.assertEqual((other["parent"], other["depth"]), (None, 0))

    def test_rest_exact_match_pose_mode_and_optional_fields(self):
        self.context.mode = self.obj.mode = "POSE"
        fields = ["index", "matrix", "inherit_scale", "local_location", "inherit_rotation", "roll"]
        result = self.data(bt.call("armature", bone="Mid", fields=fields))
        self.assertEqual((result["total"], result["bone_total"], result["mode"]), (1, 4, "POSE"))
        row, = result["items"]
        self.assertEqual(set(row), set(fields))
        self.assertEqual((row["index"], row["matrix"][1], row["roll"]), (1, [0, 1, 0, 1], None))
        self.assertEqual((row["inherit_scale"], row["inherit_rotation"], row["local_location"]),
                         ("FULL", True, False))
        self.error(bt.armature(bone="mid"), "BONE_NOT_FOUND")
        self.assertEqual(self.data(bt.armature(bone="Tip", offset=1))["items"], [])

    def test_edit_uses_unsynchronized_data_only(self):
        self.error(bt.armature(source="EDIT"), "WRONG_MODE")
        self.context.mode = "EDIT_ARMATURE"
        self.obj.mode = "EDIT"
        self.rig.is_editmode = True
        fresh = bone("Unsynced", 6)
        fresh.head, fresh.tail = (0, 6, 0), (0, 7, 0)
        fresh.matrix, fresh.roll = fresh.matrix_local, 0.125
        fresh.collections = [self.rig.collections_all[1]]
        del fresh.matrix_local, fresh.head_local, fresh.tail_local, self.rig.bones
        self.rig.edit_bones = [fresh]
        self.error(bt.armature(), "WRONG_MODE")
        self.error(bt.bone_collections(), "WRONG_MODE")
        page = self.data(bt.armature(source="EDIT", fields=["head", "tail", "matrix", "roll", "collections"]))
        self.assertEqual((page["source"], page["bone_total"], page["root_total"]), ("EDIT", 1, 1))
        row, = page["items"]
        self.assertEqual((row["head"], row["tail"], row["roll"]), ([0, 6, 0], [0, 7, 0], 0.125))
        self.assertEqual((row["matrix"][1], row["collections"]), ([0, 1, 0, 6], ["Body"]))
        self.assertEqual((self.obj.mode, self.context.mode), ("EDIT", "EDIT_ARMATURE"))

    def test_nested_membership_counts_and_truncation(self):
        row, = self.data(bt.armature(bone="Mid", limit=1, fields=["collections"]))["items"]
        self.assertEqual(row, {"collections": ["Body"], "collection_total": 2, "collections_truncated": True})
        groups = self.data(bt.bone_collections(offset=1, limit=1, fields=["bones"]))
        self.assertEqual((groups["total"], groups["root_total"], groups["next_offset"]), (3, 2, 2))
        self.assertEqual(groups["items"], [{"bones": ["Root"], "bone_total": 2, "bones_truncated": True}])

    def test_collection_order_direct_members_empty_and_solo(self):
        groups = self.data(bt.bone_collections())
        empty, body, limb = groups["items"]
        self.assertEqual((empty["index"], empty["parent"], empty["depth"], empty["bones"]),
                         (0, "Limb", 2, []))
        self.assertEqual(body["bones"], ["Root", "Mid"])
        self.assertFalse(body["visible"])
        self.assertEqual(limb["bones"], ["Mid", "Tip"])
        self.assertTrue(limb["visible_effectively"] and limb["solo"])
        extras = self.data(bt.bone_collections(offset=2, fields=[
            "visible_ancestors", "editable", "local_override"]))
        self.assertEqual(extras["items"], [{"visible_ancestors": False, "editable": True,
                                           "local_override": False}])

    def test_empty_and_field_selection(self):
        del self.rig.bones[0].collections, self.rig.collections_all[1].bones
        self.assertEqual(self.data(bt.armature(limit=1, fields=["name"]))["items"], [{"name": "Root"}])
        self.assertEqual(len(self.data(bt.bone_collections(fields=["name"]))["items"]), 3)
        self.rig.bones.clear()
        self.rig.collections_all.clear()
        for query in (bt.armature, bt.bone_collections):
            result = self.data(query())
            self.assertEqual((result["total"], result["root_total"], result["items"]), (0, 0, []))

    def test_deep_chain_without_recursion(self):
        rows = []
        for i in range(1100):
            rows.append(Record(name=str(i), parent=rows[-1] if rows else None))
        self.rig.bones = rows
        self.assertEqual(self.data(bt.armature(offset=1099, fields=["depth"]))["items"], [{"depth": 1099}])

    def test_unexpected_cycle_does_not_walk_forever(self):
        self.rig.bones[0].parent = self.rig.bones[2]
        self.rig.collections_all[1].parent = self.rig.collections_all[0]
        self.error(bt.armature(fields=["depth"]), "INVALID_HIERARCHY")
        self.error(bt.bone_collections(fields=["depth"]), "INVALID_HIERARCHY")

    def test_identity_mode_and_source_guards(self):
        for query in (bt.armature, bt.bone_collections):
            self.error(query(name="Empty"), "NOT_ARMATURE")
            self.error(query(uid=1, name="Rig"), "IDENTITY_MISMATCH")
            self.error(query(uid=2), "NOT_FOUND")
        self.obj.is_evaluated = True
        self.error(bt.armature(), "EVALUATED")
        self.obj.is_evaluated = False
        self.rig.is_editmode = True
        self.error(bt.bone_collections(), "WRONG_MODE")
        self.error(bt.armature(source="EDIT"), "WRONG_MODE")

    def test_preflight_rejects_invalid_scope_before_batch(self):
        for args in ({"source": "POSE"}, {"source": []}, {"source": None}, {"bone": ""},
                     {"bone": 0}, {"uid": False}, {"offset": -1}, {"limit": 101},
                     {"fields": ["bones"]}, {"fields": ["name", "name"]}):
            with self.subTest(args=args), patch.object(bt, "_read") as read:
                result = bt.batch([{"tool": "bone_collections"}, {"tool": "armature", "args": args}])
                self.error(result, "INVALID_ARGUMENT")
                self.assertEqual(result["phase"], "preflight")
                read.assert_not_called()
        self.error(bt.bone_collections(fields=["roll"]), "INVALID_ARGUMENT")
        self.error(bt.bone_collections(source="EDIT"), "INVALID_ARGUMENT")


if __name__ == "__main__":
    unittest.main()
