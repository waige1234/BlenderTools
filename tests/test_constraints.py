"""普通 Python 验证约束所属、求值身份、字段筛选和各类约束设置。"""

from copy import copy
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt


def block(name, uid, **props):
    return Record(name=name, session_uid=uid, library=None, override_library=None,
                  is_editable=True, is_evaluated=False, **props)


def constraint(name, kind, **props):
    return Record(name=name, type=kind, owner_space="LOCAL", target_space="POSE", active=False,
                  space_object=None, space_subtarget="", is_override_data=False, influence=0.5,
                  mute=False, enabled=True, is_valid=True, error_location=0.0, error_rotation=0.0,
                  **props)


class Objects(list):
    active = None


class ConstraintTests(unittest.TestCase):
    def setUp(self):
        data = block("RigData", 10, users=1, is_editmode=False, pose_position="POSE")
        self.target = block("Target", 7, type="EMPTY", data=None)
        self.target.library = block("External", 42)
        self.location = constraint(
            "Follow", "COPY_LOCATION", target=self.target, subtarget="Guide", head_tail=0.25,
            use_bbone_shape=False, use_offset=True, use_x=True, use_y=True, use_z=False,
            invert_x=True, invert_y=False, invert_z=False,
        )
        self.stack = [constraint("First", "TRACK_TO", target=None, subtarget=""), self.location]
        self.obj = block("Rig", 1, data=data, parent=None, mode="POSE", type="ARMATURE",
                         constraints=[constraint("Parent", "CHILD_OF", target=self.target, subtarget="")],
                         pose=Record(bones={"Hand.L": Record(constraints=self.stack)}))
        self.evaluated_stack = [copy(row) for row in self.stack]
        self.evaluated = Record(type="ARMATURE", original=self.obj, is_evaluated=True,
                                data=Record(original=data), constraints=[copy(self.obj.constraints[0])],
                                pose=Record(bones={"Hand.L": Record(constraints=self.evaluated_stack)}))
        self.obj.evaluated_get = Mock(return_value=self.evaluated)
        self.graph = Mock(return_value=object())
        self.layer = Record(objects=Objects([self.obj]))
        self.layer.objects.active = self.obj
        objects = [self.obj, self.target]
        scene = Record(objects=objects, frame_current=8, frame_subframe=0.25,
                       unit_settings=Record(system="METRIC", scale_length=1.0))
        self.context = Record(scene=scene, view_layer=self.layer, mode="POSE",
                              evaluated_depsgraph_get=self.graph)
        mocked = patch.dict(sys.modules, {"bpy": Record(context=self.context, data=Record(objects=objects))})
        mocked.start()
        self.addCleanup(mocked.stop)

    def read(self, **args):
        result = bt.constraints(**args)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_object_and_pose_stack_are_distinct(self):
        data = self.read()
        self.assertEqual((data["source"], data["owner"], data["bone"]), ("ORIGINAL", "OBJECT", None))
        self.assertEqual([row["name"] for row in data["items"]], ["Parent"])
        page = self.read(name="Rig", uid=1, bone="Hand.L", limit=1)
        self.assertEqual((page["owner"], page["bone"], page["total"]), ("POSE_BONE", "Hand.L", 2))
        first, = page["items"]
        self.assertEqual((first["index"], first["name"], first["settings"]), (0, "First", None))
        self.assertIsNone(first["target"])
        self.assertTrue(page["truncated"])
        second = self.read(bone="Hand.L", offset=page["next_offset"], limit=1)
        row, = second["items"]
        self.assertEqual(row["index"], 1)
        self.assertEqual(row["target"], {"uid": 7, "library_uid": 42, "name": "Target"})
        self.assertEqual((row["owner_space"], row["target_space"], row["subtarget"]), ("LOCAL", "POSE", "Guide"))
        self.assertEqual((row["settings"]["head_tail"], row["settings"]["invert_x"]), (0.25, True))
        self.assertFalse(row["settings"]["use_z"])
        self.assertIsNone(second["next_offset"])
        self.assertEqual(self.context.mode, "POSE")
        self.assertIs(self.layer.objects.active, self.obj)

    def test_state_comes_from_matching_evaluated_constraint(self):
        row = self.evaluated_stack[1]
        row.influence, row.mute, row.enabled, row.is_valid = 0.125, True, False, False
        row.error_location, row.error_rotation = 0.75, 0.25
        original, = self.read(bone="Hand.L", offset=1)["items"]
        self.graph.assert_called_once_with()
        self.obj.evaluated_get.assert_called_once_with(self.graph.return_value)
        self.assertEqual((original["influence"], original["mute"], original["enabled"]), (0.5, False, True))
        self.assertEqual(original["evaluated"], {"influence": 0.125, "mute": True, "enabled": False,
                                                 "is_valid": False, "error_location": 0.75,
                                                 "error_rotation": 0.25})

    def test_configuration_only_and_empty_pages_skip_evaluation(self):
        self.layer.objects.clear()
        self.assertEqual(self.read(uid=1, bone="Hand.L", offset=1, fields=["name", "type"])["items"],
                         [{"name": "Follow", "type": "COPY_LOCATION"}])
        self.assertEqual(self.read(uid=1, bone="Hand.L", offset=30)["items"], [])
        self.obj.constraints.clear()
        self.assertEqual(self.read(uid=1)["total"], 0)
        self.graph.assert_not_called()
        self.assertEqual(bt.constraints(uid=1, bone="Hand.L")["error"]["code"], "NOT_IN_VIEW_LAYER")

    def test_stack_differences_do_not_pair_unrelated_constraints(self):
        for replacement in ([], list(reversed(self.evaluated_stack)),
                            [self.evaluated_stack[0], Record(name="Follow", type="IK")]):
            self.evaluated.pose.bones["Hand.L"].constraints = replacement
            reply = bt.constraints(bone="Hand.L", offset=1, fields=["evaluated"])
            self.assertEqual(reply["error"]["code"], "EVALUATION_MISMATCH")

    def test_armature_targets_are_bounded_and_keep_weights(self):
        refs = [Record(target=self.target, subtarget="Guide", weight=0.75), Record()]
        self.stack[:] = [constraint("Blend", "ARMATURE", targets=refs, use_bone_envelopes=False,
                                   use_current_location=True, use_deform_preserve_volume=False)]
        row, = self.read(bone="Hand.L", limit=1, fields=["target", "subtarget", "settings"])["items"]
        self.assertIsNone(row["target"])
        self.assertIsNone(row["subtarget"])
        settings = row["settings"]
        self.assertEqual((settings["target_total"], settings["targets_truncated"]), (2, True))
        target, = settings["targets"]
        self.assertEqual((target["target"]["uid"], target["subtarget"], target["weight"]), (7, "Guide", 0.75))

    def test_ik_pole_and_copy_settings(self):
        self.stack[:] = [
            constraint("Inverse", "IK", chain_count=2, iterations=64, ik_type="COPY_POSE",
                       use_tail=True, use_stretch=False, use_location=True, use_rotation=False,
                       weight=1.0, orient_weight=0.0, reference_axis="BONE", distance=2.0,
                       limit_mode="LIMITDIST_INSIDE", pole_target=self.target, pole_subtarget="Pole",
                       pole_angle=0.5, lock_location_x=False, lock_location_y=False, lock_location_z=False,
                       lock_rotation_x=False, lock_rotation_y=True, lock_rotation_z=False),
            constraint("Twist", "COPY_ROTATION", use_x=True, use_y=False, use_z=True, invert_x=False,
                       invert_y=False, invert_z=True, euler_order="XYZ", mix_mode="AFTER"),
            constraint("Copy", "COPY_TRANSFORMS", head_tail=0.0, use_bbone_shape=False,
                       mix_mode="REPLACE", remove_target_shear=True),
        ]
        ik, rotation, transform = [row["settings"] for row in self.read(bone="Hand.L", fields=["settings"])["items"]]
        self.assertEqual((ik["chain_count"], ik["pole_target"]["uid"], ik["pole_subtarget"]), (2, 7, "Pole"))
        self.assertTrue(ik["lock_rotation_y"])
        self.assertEqual((rotation["mix_mode"], rotation["invert_z"]), ("AFTER", True))
        self.assertEqual((transform["mix_mode"], transform["remove_target_shear"]), ("REPLACE", True))

    def test_invalid_scope_and_missing_bone(self):
        for args in (dict(bone=" "), dict(bone=True), dict(limit=0), dict(offset=-1),
                     dict(uid=True), dict(fields=["owner"]), dict(fields=["type", "type"])):
            self.assertEqual(bt.constraints(**args)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.constraints(bone="Hand")["error"]["code"], "BONE_NOT_FOUND")
        self.context.mode = "EDIT_ARMATURE"
        self.assertEqual(bt.constraints()["error"]["code"], "WRONG_MODE")
        self.graph.assert_not_called()

    def test_unknown_evaluation_or_nonfinite_residual_rejected(self):
        self.evaluated_stack[0].error_rotation = float("nan")
        self.assertEqual(bt.constraints(bone="Hand.L")["error"]["code"], "INVALID_RESULT")
        self.evaluated.original = self.target
        self.assertEqual(bt.constraints()["error"]["code"], "EVALUATION_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
