"""只用合成通道检查姿势字段、坐标空间与依赖图身份。"""

from math import sqrt
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from test_queries import LayerObjects, block, instance


class Channels(list):
    def get(self, name):
        return next((p for p in self if p.name == name), None)


class Vector(tuple):
    def __add__(self, other):
        return Vector(x + y for x, y in zip(self, other, strict=True))

    def __mul__(self, scale):
        return Vector(x * scale for x in self)


class Matrix(tuple):
    @property
    def translation(self):
        return Vector(row[3] for row in self[:3])

    @property
    def col(self):
        return [Record(xyz=Vector(col[:3])) for col in zip(*self)]

    def __matmul__(self, other):
        return Matrix(tuple(sum(a * b for a, b in zip(row, col)) for col in zip(*other)) for row in self)


def move(x, y, z):
    return Matrix(((1, 0, 0, x), (0, 1, 0, y), (0, 0, 1, z), (0, 0, 0, 1)))


def channel(name, parent, path):
    return Record(name=name, parent=parent, path_from_id=Mock(return_value=path),
                  bone=Record(matrix_local=move(0, 2, 0)), constraints=[Record()],
                  matrix_basis=move(1, 2, 3), location=(1, 2, 3), scale=(2, 1, 1),
                  rotation_mode="QUATERNION", rotation_quaternion=(0.5, 0.5, -0.5, 0.5),
                  lock_location=(True, False, False), lock_rotation=(False, False, True),
                  lock_scale=(True, False, True), lock_rotations_4d=True, lock_rotation_w=False,
                  lock_ik_x=True, lock_ik_y=True, lock_ik_z=False)


class PoseTests(unittest.TestCase):
    def setUp(self):
        self.root = channel("Base", None, 'pose.bones["Base"]')
        self.path = r'pose.bones["Hand.\"L\\1"]'
        self.child = channel('Hand."L\\1', self.root, self.path)
        rig = block("Arm", 90, users=2, pose_position="POSE", is_editmode=False)
        self.obj, peer = instance("Rig", 4, rig), instance("Peer", 7, rig)
        self.obj.type = peer.type = "ARMATURE"
        self.obj.pose = Record(bones=Channels([self.root, self.child]))
        self.obj.animation_data = None
        self.obj.parent = instance("Parent", 1)

        base = move(3, 2, -1)
        base.inverted = Mock(return_value=move(-3, -2, 1))
        self.parent = Record(name=self.root.name, parent=None, matrix=base, bone=Record(length=3))
        pose = Matrix(((1, -2, 0, 3), (0, 1, 0, 5), (0, 0, 1, -1), (0, 0, 0, 1)))
        self.final = Record(name=self.child.name, parent=self.parent, matrix=pose, bone=Record(length=2),
                            matrix_basis=move(2, 0, 0), matrix_channel=move(-1, 1, 0))
        world = Matrix(((2, 1, 0, 10), (0, 3, 0, -8), (0, 0, 1, 5), (0, 0, 0, 1)))
        # 求值骨列表故意倒序，防止按下标错配。
        self.evaluated = Record(type="ARMATURE", original=self.obj, data=Record(original=rig),
                                matrix_world=world, is_evaluated=True, convert_space=Mock(),
                                pose=Record(bones=Channels([self.final, self.parent])))
        self.obj.evaluated_get = Mock(return_value=self.evaluated)
        self.layer = LayerObjects([self.obj])
        self.layer.active = self.obj
        scene = Record(objects=[self.obj, self.obj.parent], frame_current=12, frame_subframe=0.5,
                       unit_settings=Record(system="METRIC", scale_length=0.01))
        self.context = Record(scene=scene, mode="OBJECT", view_layer=Record(objects=self.layer),
                              evaluated_depsgraph_get=Mock(return_value=object()))
        host = Record(context=self.context, data=Record(objects=[peer, *scene.objects]))
        mocked = patch.dict(sys.modules, {"bpy": host})
        mocked.start()
        self.addCleanup(mocked.stop)

    def read(self, **args):
        reply = bt.pose_bones(**args)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def row(self, **args):
        row, = self.read(bone=self.child.name, **args)["items"]
        return row

    def error(self, code, **args):
        reply = bt.pose_bones(**args)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code, reply)

    def test_exact_bone_or_full_stack_with_original_indices(self):
        self.context.mode = self.obj.mode = "POSE"
        page = self.read(name="Rig", uid=4, limit=1)
        self.assertEqual((page["uid"], page["data_uid"], page["object_parent"]["uid"]), (4, 90, 1))
        self.assertEqual((page["mode"], page["pose_position"], page["source"]), ("POSE", "POSE", "EVALUATED"))
        self.assertEqual((page["owner_uids"], page["owner_total"], page["owners_truncated"]), ([4], 2, True))
        self.assertTrue(page["shared"])
        self.assertEqual((page["bone_total"], page["total"], page["next_offset"]), (2, 2, 1))
        self.assertIsNone(page["items"][0]["parent"])
        self.assertNotIn("matrix", page["items"][0])
        fields = ["name", "parent", "index", "constraint_total"]
        second = self.read(offset=1, fields=fields)
        exact = self.read(bone=self.child.name, fields=fields)
        self.assertEqual((exact["total"], exact["bone_total"]), (1, 2))
        self.assertEqual(second["items"], exact["items"])
        self.assertEqual(second["items"], [dict(name=self.child.name, parent="Base", index=1, constraint_total=1)])
        self.assertIsNone(second["next_offset"])
        self.assertEqual(self.read(offset=1, bone=self.child.name)["items"], [])
        self.assertEqual((self.obj.mode, self.context.mode), ("POSE", "POSE"))
        self.assertIs(self.layer.active, self.obj)

    def test_pose_selection_is_per_original_channel(self):
        self.child.select, self.child.hide = True, False
        self.final.select, self.final.hide = False, True
        self.assertEqual(self.row(fields=["selected", "hidden"]), {"selected": True, "hidden": False})

    def test_world_space_includes_evaluated_scale_shear_and_translation(self):
        fields = ["matrix", "head", "tail", "length"]
        pose = self.row(fields=fields)
        self.assertEqual((pose["head"], pose["tail"]), ([3, 5, -1], [-1, 7, -1]))
        self.assertAlmostEqual(pose["length"], sqrt(20))
        world = self.row(space="WORLD", fields=fields)
        self.assertEqual((world["head"], world["tail"]), ([21, 7, 4], [15, 13, 4]))
        self.assertEqual(world["matrix"][0], [2, -3, 0, 21])
        self.assertAlmostEqual(world["length"], sqrt(72))
        self.evaluated.convert_space.assert_not_called()
        self.obj.evaluated_get.assert_called_with(self.context.evaluated_depsgraph_get.return_value)

    def test_parent_space_and_singular_parent(self):
        base, tip = self.read(space="PARENT", fields=["head", "tail"])["items"]
        self.assertEqual(base, dict(head=[3, 2, -1], tail=[3, 5, -1]))
        self.assertEqual(tip, dict(head=[0, 3, 0], tail=[-4, 5, 0]))
        self.parent.matrix.inverted.side_effect = ValueError
        self.error("SINGULAR_TRANSFORM", bone=self.child.name, space="PARENT", fields=["head"])
        self.assertEqual(self.row(space="PARENT", fields=["name"]), {"name": self.child.name})

    def test_local_spaces_delegate_to_evaluated_object(self):
        convert = self.evaluated.convert_space
        for space, y in (("LOCAL", 1), ("LOCAL_WITH_PARENT", 7)):
            convert.return_value = move(0, y, 0)
            self.assertEqual(self.row(space=space, fields=["head", "tail"]),
                             dict(head=[0, y, 0], tail=[0, y + 2, 0]))
            convert.assert_called_once_with(pose_bone=self.final, matrix=self.final.matrix,
                                            from_space="POSE", to_space=space)
            convert.reset_mock()

    def test_basis_channels_locks_and_rest_stay_in_native_space(self):
        fields = ["location", "rotation", "scale", "matrix_basis", "evaluated_basis",
                  "matrix_channel", "rest_matrix", "locks"]
        row = self.row(space="WORLD", fields=fields)
        self.assertEqual(row, self.row(space="LOCAL", fields=fields))
        self.evaluated.convert_space.assert_not_called()
        self.assertEqual(row["location"], [1, 2, 3])
        self.assertEqual(row["scale"], [2, 1, 1])
        self.assertEqual(row["rotation"], [0.5, 0.5, -0.5, 0.5])
        self.assertEqual(row["locks"], dict(location=[True, False, False], rotation=[False, False, True],
                                            scale=[True, False, True], rotations_4d=True, rotation_w=False,
                                            ik=[True, True, False]))
        for key, xyz in (("matrix_basis", [1, 2, 3]), ("evaluated_basis", [2, 0, 0]),
                         ("matrix_channel", [-1, 1, 0]), ("rest_matrix", [0, 2, 0])):
            self.assertEqual([r[3] for r in row[key][:3]], xyz)

    def test_axis_angle_and_euler_follow_active_rotation_mode(self):
        self.child.rotation_axis_angle = (1.57, 0, 0, 1)
        self.child.rotation_euler = (0.1, 0.2, -0.3)
        for mode, expected in (("AXIS_ANGLE", [1.57, 0, 0, 1]), ("ZXY", [0.1, 0.2, -0.3])):
            self.child.rotation_mode = mode
            self.assertEqual(self.row(fields=["rotation_mode", "rotation"]),
                             dict(rotation_mode=mode, rotation=expected))

    def test_driver_paths_are_exact_and_samples_do_not_limit_counts(self):
        self.obj.animation_data = Record(drivers=[
            Record(data_path='pose.bones["Base"].scale'),
            Record(data_path=self.path + '.constraints["Copy"].influence'),
            Record(data_path=self.path + '["custom"]'),
            Record(data_path=self.path + ".rotation_quaternion", array_index=2, mute=True, is_valid=False),
            Record(data_path=self.path + ".location", array_index=1, mute=False, is_valid=True),
        ])
        self.assertEqual(self.row(limit=1, fields=["drivers"]), {
            "driver_total": 2, "drivers_truncated": True,
            "drivers": [dict(property="rotation_quaternion", index=2, mute=True, is_valid=False)]})
        self.assertEqual(self.row(fields=["driver_total"]), {"driver_total": 2})
        self.root.path_from_id.assert_not_called()
        self.obj.animation_data = None
        self.assertEqual(self.row(fields=["drivers"]), dict(driver_total=0, drivers_truncated=False, drivers=[]))

    def test_no_pose_and_missing_channels(self):
        self.error("BONE_NOT_FOUND", bone="Hand")
        self.evaluated.pose = None
        self.error("EVALUATION_MISMATCH", bone=self.child.name)
        self.obj.pose = None
        self.assertEqual(self.read()["items"], [])
        self.error("BONE_NOT_FOUND", bone="Base")

    def test_invalid_options_before_host(self):
        for args in (dict(name=" "), dict(uid=True), dict(bone=0), dict(bone=""), dict(offset=-1),
                     dict(limit=0), dict(fields=["uid"]), dict(fields=["head", "head"]),
                     dict(space="ARMATURE"), dict(space=None), dict(space=[]), dict(source="REST")):
            self.error("INVALID_ARGUMENT", **args)
        self.context.evaluated_depsgraph_get.assert_not_called()

    def test_original_mode_scope_and_identity_guards(self):
        self.error("IDENTITY_MISMATCH", uid=4, name="Peer")
        self.error("NOT_ARMATURE", uid=1)
        self.obj.data.is_editmode = True
        self.error("WRONG_MODE")
        self.obj.data.is_editmode = False
        self.obj.is_evaluated = True
        self.error("EVALUATED")
        self.obj.is_evaluated = False
        self.layer.clear()
        self.error("NOT_IN_VIEW_LAYER", uid=4)
        self.context.evaluated_depsgraph_get.assert_not_called()

    def test_bad_evaluated_identity_and_invalid_numbers(self):
        self.final.matrix = move(float("inf"), 0, 0)
        self.error("INVALID_RESULT", fields=["head"])
        self.evaluated.data.original = None
        self.error("EVALUATION_UNAVAILABLE", fields=["name"])

    def test_driver_walk_honors_timeout(self):
        def delayed():
            clock.return_value = 2.0
            yield Record(data_path=self.path + ".scale")
            raise AssertionError("超时后继续访问驱动")

        self.obj.animation_data = Record(drivers=delayed())
        with patch("BlenderTools._core.monotonic", return_value=0.0) as clock:
            self.error("TIMEOUT", timeout=1.0, fields=["drivers"])


if __name__ == "__main__":
    unittest.main()
