"""原始姿势依赖的全量保护、分页证据与不求值约定。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._core import QueryError, time_budget
from BlenderTools._pose_dependencies import inspect_dependencies
from test_constraints import constraint
from test_pose import Channels
from test_queries import LayerObjects
from test_shape_drivers import animation, curve, target, variable


class ID:
    library = override_library = animation_data = None
    is_evaluated = is_missing = False
    is_editable = True

    def __init__(self, name, uid, kind="OBJECT", **attrs):
        self.name, self.session_uid, self.id_type = name, uid, kind
        self.__dict__.update(attrs)


def channel(name, parent=None):
    path = "pose.bones[" + json.dumps(name, ensure_ascii=False) + "]"
    return NS(name=name, parent=parent, path_from_id=lambda: path, constraints=[])


class PoseDependencyTests(unittest.TestCase):
    def setUp(self):
        self.root = channel("Root")
        self.bone = channel('腕 "左"\\A]', self.root)
        self.child = channel("Fingers", self.bone)
        self.tip = channel("Tip", self.child)
        self.other = channel("Other", self.root)
        channels = Channels([self.other, self.bone, self.root, self.child, self.tip])
        rest = [NS(name=c.name, path_from_id=lambda c=c: c.path_from_id()[5:]) for c in reversed(channels)]
        data = ID("RigData", 2, "ARMATURE", users=1, is_editmode=False, pose_position="POSE", bones=rest)
        self.obj = ID("Rig", 1, data=data, type="ARMATURE", mode="POSE", parent=None,
                      pose=NS(bones=channels), constraints=[])
        layer = LayerObjects([self.obj])
        layer.active = self.obj
        scene = NS(objects=layer, frame_current=1, frame_subframe=0,
                   unit_settings=NS(system="METRIC", scale_length=1))
        context = NS(scene=scene, view_layer=NS(objects=layer), mode="POSE", evaluated_depsgraph_get=Mock())
        self.users = {self.obj: [], data: [self.obj]}
        self.bpy = NS(context=context, data=NS(objects=layer, user_map=Mock(return_value=self.users)))
        mocked = patch.dict(sys.modules, {"bpy": self.bpy})
        mocked.start()
        self.addCleanup(mocked.stop)

    def read(self, **opts):
        reply = bt.pose_dependencies(bone=self.bone.name, uid=1, **opts)
        self.assertTrue(reply["ok"], reply)
        json.dumps(reply, allow_nan=False)
        self.bpy.context.evaluated_depsgraph_get.assert_not_called()
        return reply["data"]

    def test_hierarchy_and_owner_scope_do_not_require_animation(self):
        short = self.read(limit=1)
        self.assertEqual(short["ancestors"], ["Root"])
        self.assertEqual((short["descendant_total"], short["descendants"]), (2, ["Fingers"]))
        self.assertTrue(short["descendants_truncated"])
        self.assertEqual((short["total"], short["blockers"]), (0, []))
        self.bpy.data.user_map.assert_called_once_with(subset=[self.obj, self.obj.data])
        self.obj.animation_data = animation()
        self.obj.data.animation_data = animation()
        self.bone.location = [1, 2, 3]
        self.assertEqual(self.read()["dependency_id"], short["dependency_id"])
        self.tip.parent = self.other
        self.assertNotEqual(self.read()["dependency_id"], short["dependency_id"])

    def test_constraints_and_hidden_ik_survive_paging_and_field_filter(self):
        self.obj.constraints.append(constraint("Child", "CHILD_OF"))
        self.root.constraints.append(constraint("Follow", "TRACK_TO"))
        self.bone.constraints.append(constraint("At", "TRACK_TO"))
        ik = constraint("IK", "SPLINE_IK", chain_count=2)
        ik.mute, ik.enabled, ik.is_valid = True, False, False
        self.tip.constraints.append(ik)
        self.other.constraints.append(constraint("Sibling", "TRACK_TO"))
        short = self.read(limit=1, fields=["relation"])
        self.assertEqual(short["items"], [dict(relation="OBJECT")])
        self.assertEqual((short["constraint_total"], short["ik_total"]), (5, 1))
        self.assertEqual(set(short["blockers"]), {"OBJECT_CONSTRAINT", "POSE_CONSTRAINT", "IK_CONSTRAINT"})
        full = self.read()
        self.assertEqual([r["relation"] for r in full["items"]],
                         ["OBJECT", "OTHER", "TARGET", "ANCESTOR", "DESCENDANT"])
        self.assertTrue(full["items"][-1]["mute"])
        self.assertEqual(full["items"][-1]["details"]["chain_count"], 2)
        last = self.read(offset=10)
        self.assertEqual(last["items"], [])
        for result in (full, last, inspect_dependencies(self.bpy, self.obj, self.bone.name, 1)):
            self.assertEqual(result["dependency_id"], short["dependency_id"])
            self.assertEqual(result["blockers"], short["blockers"])
        ik.chain_count = 1
        self.assertNotEqual(self.read(limit=1)["dependency_id"], short["dependency_id"])

    def test_external_constraints_include_other_rig_multi_target_and_space_object(self):
        other = ID("Other", 4, type="ARMATURE", pose=NS(bones=[channel("Else")]), constraints=[])
        targets = [NS(target=other, subtarget="Else", weight=0.5),
                   NS(target=self.obj, subtarget=self.bone.name, weight=0.5)]
        blend = constraint("Blend", "ARMATURE", targets=targets, use_bone_envelopes=False,
                           use_current_location=True, use_deform_preserve_volume=False)
        other.pose.bones[0].constraints.append(blend)
        space = constraint("Space", "TRACK_TO", target=other)
        space.space_object = self.obj
        follower = ID("Z", 6, type="EMPTY", constraints=[space, constraint("Ignore", "TRACK_TO", target=other)])
        self.users[self.obj].extend([follower, other])
        self.users[self.obj.data].append(other)
        data = self.read(limit=1)
        self.assertEqual(data["blockers"], ["EXTERNAL_CONSTRAINT"])
        self.assertEqual((data["external_constraint_total"], data["constraint_total"]), (2, 0))
        row, = data["items"]
        self.assertEqual(row["bone"], "Else")
        settings = row["details"]["settings"]
        self.assertTrue(settings["targets_truncated"])
        self.assertEqual(len(settings["targets"]), 1)
        targets[-1].weight = 0.25
        self.assertNotEqual(self.read(limit=1)["dependency_id"], data["dependency_id"])

    def test_escaped_and_indexed_driver_paths_and_multiple_external_references(self):
        path = self.bone.path_from_id() + ".location"
        self.obj.animation_data = animation(curve(path, muted=True, valid=False), curve("pose.bones[0].scale"))
        self.obj.data.animation_data = animation(curve("bones[0].hide"))
        far = ID("Shape", 8, "KEY")
        target_bone = target(self.obj, bone=self.bone.name)
        far.animation_data = animation(
            curve("value", variable(target(far)), variable(target(self.obj, path)),
                  variable(target_bone, kind="TRANSFORMS"), muted=True),
            curve("other", variable(target(far))),
            curve("hidden", variable(target(self.obj.data, "bones[0].hide"))))
        self.users[self.obj].append(far)
        self.users[self.obj.data].append(far)
        short = self.read(offset=3, limit=1)
        self.assertEqual(short["driver_total"], 3)
        self.assertEqual(short["external_driver_total"], 2)
        self.assertEqual(set(short["blockers"]), {"POSE_DRIVER", "EXTERNAL_DRIVER"})
        self.assertTrue(short["items"][0]["details"]["variables_truncated"])
        full = self.read()
        self.assertEqual(short["dependency_id"], full["dependency_id"])
        first, other, tip, external, hidden = full["items"]
        self.assertEqual([r["relation"] for r in (first, other, tip)], ["TARGET", "OTHER", "DESCENDANT"])
        self.assertFalse(first["details"]["is_valid"])
        self.assertTrue(first["mute"])
        self.assertEqual(hidden["details"]["variables"][0]["targets"][0]["bone"], self.tip.name)
        resolved = [v["targets"][0]["bone"] for v in external["details"]["variables"]]
        self.assertEqual(resolved, [None, self.bone.name, self.bone.name])
        self.assertNotIn("never_call", json.dumps(full))
        target_bone.bone_target = "Missing"
        self.assertNotEqual(self.read(limit=1)["dependency_id"], short["dependency_id"])

    def test_current_slot_only_and_nested_muted_nla(self):
        ad = self.obj.animation_data = animation()
        ad.action_slot = NS(handle=3, identifier="OBRig", target_id_type="OBJECT")
        bags = [NS(slot_handle=4, fcurves=[curve("ignore")]),
                NS(slot_handle=3, fcurves=[curve(self.bone.path_from_id() + ".scale", muted=True)])]
        ad.action = ID("Act", 5, "ACTION", layers=[NS(name="A", strips=[NS(channelbags=bags)])])
        inner = NS(type="CLIP", name="Inner", mute=True, action=ad.action, action_slot=ad.action_slot)
        meta = NS(type="META", name="Outer", mute=True, action=None, action_slot=None, strips=[inner])
        ad.nla_tracks.append(NS(name="T", mute=True, strips=[meta]))
        data = self.read()
        self.assertEqual(data["blockers"], ["POSE_ACTION", "POSE_NLA"])
        self.assertEqual((data["action_total"], data["channel_total"], data["nla_total"]), (1, 1, 2))
        self.assertEqual(data["items"][1]["bone"], self.bone.name)
        self.assertEqual(data["items"][-1]["details"]["slot"]["handle"], 3)
        ad.action_slot = None
        self.assertEqual(self.read()["channel_total"], 0)
        self.assertEqual(self.read()["blockers"], ["POSE_ACTION", "POSE_NLA"])

    def test_validation_hierarchy_and_timeout(self):
        for bone, code in ((None, "INVALID_ARGUMENT"), ("", "INVALID_ARGUMENT"), ("腕", "BONE_NOT_FOUND")):
            self.assertEqual(bt.pose_dependencies(bone=bone)["error"]["code"], code)
        self.root.parent = self.tip
        reply = bt.pose_dependencies(bone=self.bone.name)
        self.assertEqual(reply["error"]["code"], "INVALID_HIERARCHY")
        with self.assertRaises(QueryError) as error, time_budget(1e-12):
            inspect_dependencies(self.bpy, self.obj, self.bone.name, 1)
        self.assertEqual(error.exception.code, "TIMEOUT")
