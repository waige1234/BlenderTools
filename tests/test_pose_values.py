"""局部姿势绝对目标及逐分量锁，仅使用合成通道。"""

import json
from math import pi, sqrt
from types import SimpleNamespace
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._pose_values import propose, validate


def spec(**args):
    defaults = dict(uid=42, bone='前臂."L', location=None, rotation=None, scale=None, limit=1)
    return validate(**dict(defaults, **args))


class PoseValueTests(unittest.TestCase):
    def setUp(self):
        self.read_only = set()
        self.p = SimpleNamespace(
            bone=SimpleNamespace(use_connect=False), location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
            rotation_mode="XYZ", rotation_euler=(0.0, 0.0, 0.0), rotation_quaternion=(1.0, 0.0, 0.0, 0.0),
            rotation_axis_angle=(0.0, 0.0, 1.0, 0.0), is_property_readonly=self.read_only.__contains__,
            lock_location=(False,)*3, lock_rotation=(False,)*3, lock_scale=(False,)*3,
            lock_rotation_w=False, lock_rotations_4d=False, lock_ik_x=True, lock_ik_y=False, lock_ik_z=True)

    def test_identity_arguments(self):
        with self.assertRaises(QueryError):
            spec()
        for key, invalid in (("uid", (None, False, 0, -1, 2.0)),
                             ("bone", (None, False, "", "  ", "a\0b", "\udfff")),
                             ("limit", (None, False, 0, 101, 2.0))):
            for value in invalid:
                with self.subTest(key=key, value=value), self.assertRaises(QueryError) as raised:
                    spec(location=[1, 2, 3], **{key: value})
                self.assertEqual(raised.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(raised.exception.details["parameter"], key)

    def test_vector_arguments(self):
        for key in ("location", "rotation", "scale"):
            for value in (False, [], "xyz", [1, 2], [1]*5, [1, 2, True], [1, 1, "0"], [1, 2, float("nan")],
                          [1, 1, float("-inf")], [1, 1, 10**400], [1e-60, 1, 1]):
                with self.subTest(key=key, value=value), self.assertRaises(QueryError) as raised:
                    spec(**{key: value})
                self.assertEqual(raised.exception.details["parameter"], key)
        for key in ("location", "scale"):
            with self.assertRaises(QueryError):
                spec(**{key: [1]*4})
        for x in (0, -0.0, -1):
            with self.assertRaises(QueryError):
                spec(scale=[x, 1, 1])

    def test_rna_precision_and_order(self):
        location = [0.1, 0, -1]
        args = spec(location=location, rotation=(pi, 0, 0), scale=[1, 2, 1])
        location[0] = 0
        self.assertEqual(args["action"], "POSE_EDIT")
        self.assertEqual(args["location"], [0.10000000149011612, 0, -1])
        details, blockers, changes = propose(args, self.p)
        self.assertFalse(blockers)
        self.assertEqual(details["locks"]["ik"], [True, False, True])
        self.assertEqual(details["changes"], changes)
        self.assertEqual(details["changed_count"], 3)
        self.assertEqual([x["property"] for x in changes], ["location", "rotation_euler", "scale"])
        self.assertEqual(changes[1]["after"][0], 3.1415927410125732)
        self.assertEqual(json.loads(json.dumps(details, allow_nan=False)), details)
        self.assertEqual(self.p.location, (0, 0, 0))
        self.assertEqual(self.p.rotation_euler, (0, 0, 0))
        self.assertEqual(self.p.scale, (1, 1, 1))

    def test_lock_on_unchanged_component_and_noop(self):
        self.p.lock_location = self.p.lock_rotation = self.p.lock_scale = (True, False, True)
        self.p.location = (1.0, 0, 0)
        details, blockers, changes = propose(spec(location=(1+1e-9, 0, 0)), self.p)
        self.assertFalse(changes or blockers or details["conflicts"])
        _, blockers, changes = propose(spec(location=[1, 2, 0], rotation=[0, 0.5, 0], scale=[1, 3, 1]), self.p)
        self.assertFalse(blockers)
        self.assertEqual(len(changes), 3)

    def test_all_conflicts_survive_limit_one(self):
        self.p.lock_location = self.p.lock_rotation = self.p.lock_scale = (True, False, True)
        self.p.bone.use_connect = True
        self.read_only.update({"rotation_euler", "scale"})
        details, blockers, changes = propose(spec(location=[1, 2, 3], rotation=[0, 1, 1],
                                                   scale=[2, 2, 1]), self.p)
        self.assertEqual(blockers, ["LOCKED_LOCATION", "CONNECTED_LOCATION", "LOCKED_ROTATION",
                                    "READ_ONLY_CHANNEL", "LOCKED_SCALE"])
        self.assertEqual(len(changes), 3)
        self.assertEqual(len(details["conflicts"]), 6)
        self.assertEqual(details["conflicts"][0], dict(property="location", indices=[0, 2],
                                                        reason="LOCKED_LOCATION"))
        self.assertTrue(details["read_only"]["rotation"])
        self.assertTrue(details["connected"])

    def test_connected_bone_can_still_rotate(self):
        self.p.bone.use_connect = True
        self.read_only.add("location")
        _, blockers, changes = propose(spec(location=[0]*3, rotation=[0, 0, 1]), self.p)
        self.assertFalse(blockers)
        self.assertEqual([c["property"] for c in changes], ["rotation_euler"])
        _, blockers, _ = propose(spec(location=[1]*3), self.p)
        self.assertEqual(blockers, ["CONNECTED_LOCATION", "READ_ONLY_CHANNEL"])

    def test_euler_order_and_w_lock(self):
        self.p.lock_rotation_w = True
        for mode in ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"):
            self.p.rotation_mode = mode
            details, blockers, changes = propose(spec(rotation=(1, 2, 3)), self.p)
            self.assertFalse(blockers)
            self.assertEqual(details["rotation_mode"], mode)
            self.assertEqual(details["rotation_property"], "rotation_euler")
            self.assertEqual(changes[0]["after"], [1, 2, 3])
            self.assertEqual(self.p.rotation_mode, mode)

    def test_rotation_dimensions_and_norm(self):
        for mode, invalid in (
                ("XYZ", ([1, 0, 0, 0],)),
                ("QUATERNION", ([1, 0, 0], [0]*4, [1.00001, 0, 0, 0])),
                ("AXIS_ANGLE", ([0, 0, 1], [1, 0, 0, 0], [pi, 0, 2, 0]))):
            self.p.rotation_mode = mode
            for value in invalid:
                with self.subTest(mode=mode, value=value), self.assertRaises(QueryError) as raised:
                    propose(spec(rotation=value), self.p)
                self.assertEqual(raised.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(raised.exception.details["parameter"], "rotation")

    def test_four_dimensional_locks_and_component_order(self):
        self.p.lock_rotations_4d = True
        self.p.lock_rotation_w = True
        self.p.lock_rotation = (False, False, True)
        for mode, prop, target in (("QUATERNION", "rotation_quaternion", [sqrt(0.5), 0, 0, sqrt(0.5)]),
                                   ("AXIS_ANGLE", "rotation_axis_angle", [pi, 0, 0, 1])):
            self.p.rotation_mode = mode
            details, blockers, changes = propose(spec(rotation=target), self.p)
            self.assertEqual(blockers, ["LOCKED_ROTATION"])
            self.assertEqual(details["conflicts"][0]["indices"], [0, 3])
            self.assertEqual(changes[0]["property"], prop)
            self.assertEqual(changes[0]["before"], list(getattr(self.p, prop)))
        self.p.rotation_mode = "QUATERNION"
        self.p.lock_rotation_w = False
        _, blockers, changes = propose(spec(rotation=[0, 1, 0, 0]), self.p)
        self.assertFalse(blockers)
        self.assertEqual(changes[0]["after"], [0, 1, 0, 0])

    def test_non_four_dimensional_rotation_is_guarded_as_a_unit(self):
        self.p.lock_rotation = (False, False, True)
        for mode, target in (("AXIS_ANGLE", [pi, 0, 1, 0]), ("QUATERNION", [0, 1, 0, 0])):
            self.p.rotation_mode = mode
            self.assertEqual(propose(spec(rotation=target), self.p)[1], ["LOCKED_ROTATION"])
        self.assertFalse(propose(spec(rotation=[1, 0, 0, 0]), self.p)[1])

    def test_reject_bad_source_and_expired_call(self):
        args = spec(location=[1, 0, 0])
        with self.assertRaises(QueryError) as raised, time_budget(1e-20):
            propose(args, self.p)
        self.assertEqual(raised.exception.code, "TIMEOUT")
        self.p.scale = (1, 1, float("inf"))
        with self.assertRaises(QueryError) as raised:
            propose(args, self.p)
        self.assertEqual(raised.exception.code, "INVALID_RESULT")
