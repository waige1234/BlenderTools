"""双骨架约束的分页、精确豁免、外部引用和恢复指纹。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._constraint_dependencies import inspect_dependencies, target_state_id
from test_armature import bone
from test_constraints import constraint
from test_pose import Channels, channel, move
from test_pose_dependencies import ID
from test_queries import LayerObjects
from test_shape_drivers import animation, curve, target, variable


CONTROL = '控"制\\左]'


def rig(name, uid):
    root = bone("Root", 0)
    bones = Channels([root, bone(CONTROL, 1, root)])
    channels = Channels()
    for b in bones:
        path = "bones[" + json.dumps(b.name, ensure_ascii=False) + "]"
        b.path_from_id = lambda path=path: path
        b.as_pointer = lambda b=b: id(b)
        b.bbone_segments = 1
        p = channel(b.name, channels[0] if b.parent else None, "pose." + path)
        p.bone, p.constraints, p.select, p.hide = b, [], False, False
        p.rotation_euler, p.rotation_axis_angle = (0, 0, 0), (0, 1, 0, 0)
        p.as_pointer = lambda p=p: id(p)
        channels.append(p)
    data = ID(name + "Data", uid + 1, "ARMATURE", users=1, pose_position="POSE",
              bones=bones, is_editmode=False, as_pointer=lambda: uid + 1)
    return ID(name, uid, data=data, type="ARMATURE", mode="OBJECT", users=2, as_pointer=lambda: uid,
              pose=NS(bones=channels), constraints=[], visible_get=Mock(return_value=True),
              matrix_world=move(1, 2, 3), parent=None, parent_type="OBJECT", parent_bone="",
              matrix_parent_inverse=move(0, 0, 0), matrix_basis=move(1, 2, 3))


def copy(name, source):
    return constraint(name, "COPY_ROTATION", target=source, subtarget=CONTROL,
                      use_x=True, use_y=True, use_z=True, invert_x=False, invert_y=False,
                      invert_z=False, euler_order="XYZ", mix_mode="REPLACE", is_property_readonly=lambda _: False)


class ConstraintDependencyTests(unittest.TestCase):
    def setUp(self):
        self.obj = rig("Rig", 1)
        self.source = rig("Source", 3)
        self.stack = self.obj.pose.bones[0].constraints
        self.stack.append(copy("First", self.source))
        objects = LayerObjects([self.obj, self.source])
        objects.active = self.obj
        scene = NS(objects=objects, frame_current=2, frame_subframe=0,
                   unit_settings=NS(system="METRIC", scale_length=1))
        self.layer = NS(objects=objects)
        ctx = NS(scene=scene, mode="OBJECT", view_layer=self.layer, evaluated_depsgraph_get=Mock())
        self.users = {self.obj: [], self.obj.data: [self.obj],
                      self.source: [self.obj], self.source.data: [self.source]}
        self.bpy = NS(context=ctx, data=NS(objects=list(objects), user_map=Mock(return_value=self.users)))
        modules = patch.dict(sys.modules, {"bpy": self.bpy})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **options):
        result = bt.constraint_dependencies(uid=1, bone="Root", **options)
        self.assertTrue(result["ok"], result)
        json.dumps(result, allow_nan=False)
        self.bpy.context.evaluated_depsgraph_get.assert_not_called()
        return result["data"]

    def state(self):
        return target_state_id(self.bpy, self.layer, self.obj, "Root")

    def test_only_exact_owner_bone_and_current_targets_are_exempt(self):
        self.stack.extend(copy(str(i), self.source) for i in range(15))
        first = self.read(limit=1)
        self.assertEqual((first["total"], first["target_total"], first["blockers"]), (16, 1, []))
        original = bt.pose_dependencies(uid=1, bone="Root", limit=2)["data"]
        self.assertEqual(first["owner_dependency_id"], original["dependency_id"])
        self.assertEqual(first["items"][0]["subtarget"], CONTROL)
        other = self.obj.pose.bones[1].constraints
        other.append(copy("First", self.source))
        later = self.read(offset=15, limit=1, fields=["name", "blockers"])
        self.assertEqual(set(later["blockers"]), {"POSE_CONSTRAINT", "TARGET_EXTERNAL_CONSTRAINT"})
        self.assertEqual(later["items"], [dict(name="14", blockers=["TARGET_EXTERNAL_CONSTRAINT"])])
        other.clear()
        reader = rig("Z", 5)
        reader.pose.bones[0].constraints.append(copy("First", self.source))
        self.users[self.source].append(reader)
        self.assertEqual(self.read(limit=1)["blockers"], ["TARGET_EXTERNAL_CONSTRAINT"])
        self.users[self.source].remove(reader)
        self.assertEqual(first["dependency_id"], self.read(fields=["type"])["dependency_id"])

    def test_full_stack_and_target_blockers_on_empty_page(self):
        self.stack.append(copy("Next", self.source))
        second = self.stack[-1]
        second.mute, second.enabled, second.is_valid = True, False, False
        second.target_space = "CUSTOM"
        second.subtarget = "不存在"
        second.is_property_readonly = lambda key: key == "influence"
        page = self.read(offset=2, limit=1)
        self.assertEqual(page["items"], [])
        self.assertEqual(set(page["blockers"]), {"MUTED_CONSTRAINT", "DISABLED_CONSTRAINT",
                         "INVALID_CONSTRAINT", "READ_ONLY_CONSTRAINT", "UNSUPPORTED_SPACE", "MISSING_SUBTARGET"})
        check = inspect_dependencies(self.bpy, self.layer, self.obj, "Root", 1)
        self.assertEqual(check["items"][0]["blockers"], [])
        self.assertEqual(check["dependency_id"], page["dependency_id"])
        self.assertEqual(check["blockers"], page["blockers"])
        second.invert_y = True
        self.assertNotEqual(self.read(limit=1)["dependency_id"], check["dependency_id"])
        second.target = None
        self.assertIn("MISSING_TARGET", self.read()["blockers"])

    def test_both_rigs_drivers_actions_nla_and_external_consumers(self):
        self.obj.animation_data = animation(curve("location", muted=True))
        self.source.data.animation_data = animation(curve("hidden", valid=False))
        ad = self.source.animation_data = animation()
        ad.action = ID("Act", 7, "ACTION", layers=[])
        strip = NS(type="CLIP", name="S", action=ad.action, action_slot=None, mute=True)
        ad.nla_tracks = [NS(name="T", mute=True, strips=[strip])]
        external = ID("Keys", 8, "KEY", animation_data=animation(
            curve("value", variable(target(self.obj, "location")), variable(target(self.source, "scale")))))
        for obj in (self.obj, self.source):
            self.users[obj].append(external)
        first = self.read()
        self.assertEqual(set(first["owner_blockers"]), {"POSE_DRIVER", "EXTERNAL_DRIVER"})
        self.assertEqual(set(first["items"][0]["blockers"]), {
            "TARGET_POSE_DRIVER", "TARGET_POSE_ACTION", "TARGET_POSE_NLA", "TARGET_EXTERNAL_DRIVER"})
        external.animation_data.drivers[0].mute = True
        self.assertNotEqual(self.read()["dependency_id"], first["dependency_id"])
        self.source.pose = None
        empty = self.read()
        self.assertEqual(set(empty["blockers"]), {*first["blockers"], "MISSING_SUBTARGET"})

    def test_missing_linked_hidden_outside_layer_rest_and_cycles(self):
        c = self.stack[0]
        c.target = ID("Empty", 8, type="EMPTY")
        self.assertIn("NOT_ARMATURE_TARGET", self.read()["blockers"])
        c.target = self.obj
        self.assertIn("SELF_TARGET", self.read()["blockers"])
        c.target = self.source
        self.source.data = self.obj.data
        self.assertIn("SELF_TARGET", self.read()["blockers"])
        self.source.data = next(x for x in self.users if x.session_uid == 4)
        self.source.parent = self.obj
        self.assertIn("TARGET_CYCLE", self.read()["blockers"])
        self.source.parent = None
        self.source.pose.bones[0].constraints.append(copy("Cycle", self.obj))
        self.users[self.obj].append(self.source)
        self.assertEqual(set(self.read()["blockers"]), {"TARGET_CYCLE", "TARGET_POSE_CONSTRAINT",
                                                      "EXTERNAL_CONSTRAINT"})
        self.source.pose.bones[0].constraints.clear()
        self.source.data.pose_position = "REST"
        self.source.visible_get.return_value = False
        self.source.data.library = ID("Library", 9, "LIBRARY")
        self.assertEqual(set(self.read()["blockers"]), {"TARGET_NOT_VISIBLE", "TARGET_ARMATURE_STATE",
                                                      "TARGET_READ_ONLY"})
        self.source.data.pose_position = "POSE"
        self.source.mode = "EDIT"
        self.layer.objects.remove(self.source)
        self.source.visible_get.side_effect = AssertionError
        self.assertIn("TARGET_OUTSIDE_LAYER", self.read()["blockers"])
        self.assertIn("TARGET_ARMATURE_STATE", self.read()["blockers"])

    def test_target_state_ignores_owner_stack_changes_and_includes_non_target_bones(self):
        peer = rig("Another", 5)
        self.bpy.data.objects.append(peer)
        self.stack.append(copy("Follow", peer))
        initial = self.state()
        self.stack.reverse()
        self.stack[0].influence = 0.25
        self.stack[1].target_space = "LOCAL"
        self.assertEqual(initial, self.state())
        self.source.pose.bones[0].scale = (1, 2, 1)
        self.assertNotEqual(initial, self.state())
        self.source.pose.bones[0].scale = (2, 1, 1)
        self.assertEqual(initial, self.state())
        self.source.data.bones[0].tail_local = (0, 2, 0)
        self.assertNotEqual(initial, self.state())
        self.source.data.bones[0].tail_local = (0, 1, 0)
        peer.parent = rig("Parent", 7)
        parented = self.state()
        self.assertNotEqual(initial, parented)
        peer.parent.matrix_world = move(0, 0, 3)
        self.assertNotEqual(parented, self.state())
        peer.parent = None
        self.assertEqual(initial, self.state())
        self.bpy.data.objects.append(ID("Shared", 9, data=self.source.data))
        self.assertNotEqual(initial, self.state())

    def test_validation_empty_stack_and_unsupported_type(self):
        for bone_name in (None, "", "Root\0", 5):
            result = bt.constraint_dependencies(uid=1, bone=bone_name)
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.constraint_dependencies(uid=1, bone="root")["error"]["code"], "BONE_NOT_FOUND")
        self.stack.clear()
        self.assertEqual(self.read()["blockers"], ["EMPTY_STACK"])
        self.stack.append(constraint("Aim", "TRACK_TO", target=self.source, subtarget=CONTROL,
                                     is_property_readonly=lambda _: False))
        self.assertIn("UNSUPPORTED_CONSTRAINT", self.read()["blockers"])
