"""不用宿主对照两角色的世界位移、相对旋转、对象带动和支撑点差异。"""

from copy import deepcopy
import json
from math import cos, radians, sin
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._retarget_motion import compare


I = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
X = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]
Z = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]


def side(root=(0, 0, 0), *, axes=I, size=1, origin=(0, 0, 0), rotation=I, supports=()):
    rows = [[*(size*x for x in row), t] for row, t in zip(axes, origin, strict=True)]
    return dict(world=[*rows, [0, 0, 0, 1]], root=list(root), rotation=deepcopy(rotation),
                supports=[list(p) for p in supports])


def sample(source, target, *, frame=1.25, scale=1):
    return dict(frame=frame, source=source, target=target, scale=scale)


class RetargetMotionTests(unittest.TestCase):
    def test_offsets_cancel_and_reference_world_scale_includes_bone_ratio(self):
        first = sample(side((6, -4, 2), size=2, origin=(4, -8, 2)),
                       side((-84, 20, 4), size=3, axes=Z, origin=(-80, 11, 3)), scale=1.5)
        second = deepcopy(first)
        second["frame"] = 10.75
        second["source"]["root"] = [8, -5, 4]
        second["target"]["root"] = [-81.75, 24.5, 8.5]
        preserved = deepcopy((first, second))
        result = compare(first, second, 0)
        self.assertEqual((result["reference_frame"], result["frame"], result["world_scale"]), (1.25, 10.75, 2.25))
        root = result["root"]
        self.assertEqual(root["source_delta"], [2, -1, 2])
        self.assertEqual(root["expected_delta"], [2.25, 4.5, 4.5])
        self.assertEqual(root["target_delta"], root["expected_delta"])
        self.assertEqual(root["source_pose_delta"], root["source_delta"])
        self.assertEqual((root["error"], root["within_tolerance"]), (0, True))
        self.assertEqual(result["supports"], [])
        self.assertEqual(preserved, (first, second))
        json.dumps(result, allow_nan=False)

    def test_distinct_axes_and_world_distance_threshold(self):
        # 源绕 Z 旋转 90°，目标绕 X 旋转 90°。先撤销源轴，再应用目标轴。
        first = sample(side(axes=Z, size=2), side(axes=X))
        second = deepcopy(first)
        second["source"]["root"] = [1, 2, 3]
        second["target"]["root"] = [1, -1.5, -0.25]
        root = compare(first, second, 0.25)["root"]
        self.assertEqual(root["expected_delta"], [1, -1.5, -0.5])
        self.assertEqual(root["error"], 0.25)
        self.assertTrue(root["within_tolerance"])
        self.assertFalse(compare(first, second, 0.249)["root"]["within_tolerance"])

    def test_world_rotations_use_relative_reference_then_change_axes(self):
        first = sample(side(rotation=Z), side(axes=Z, rotation=X))
        second = deepcopy(first)
        # 参考根朝向不同。源绕世界 X 正转 90°，目标应绕世界 Y 正转 90°。
        second["source"]["rotation"] = [[0, -1, 0], [0, 0, -1], [1, 0, 0]]
        second["target"]["rotation"] = [[0, 1, 0], [0, 0, -1], [-1, 0, 0]]
        root = compare(first, second, 0)["root"]
        self.assertEqual((root["source_angle_deg"], root["target_angle_deg"], root["angle_error_deg"]),
                         (90, 90, 0))
        second["target"]["rotation"] = X
        self.assertAlmostEqual(compare(first, second, 0)["root"]["angle_error_deg"], 90)
        # 相同角度、相反方向，不能只做两个角度标量的差。
        second["target"]["rotation"] = [[0, -1, 0], [0, 0, -1], [1, 0, 0]]
        root = compare(first, second, 0)["root"]
        self.assertAlmostEqual(root["angle_error_deg"], 180)
        self.assertTrue(root["within_tolerance"])

    def test_offset_root_carried_by_object_rotation_translation_and_scale(self):
        first = sample(side((12, 5, 1), origin=(10, 5, 0)), side((0, 1, 0)))
        second = sample(side((13, 7, 3), origin=(13, 3, 1), axes=Z, size=2, rotation=Z),
                        side((1, 3, 2), rotation=Z), frame=3)
        result = compare(first, second, 0)
        root = result["root"]
        self.assertEqual(result["world_scale"], 1)
        self.assertEqual(root["source_object_delta"], [3, -2, 1])
        self.assertEqual(root["source_carried_delta"], [1, 2, 2])
        self.assertEqual(root["source_pose_delta"], [0, 0, 0])
        self.assertEqual(root["target_carried_delta"], [0, 0, 0])
        self.assertEqual(root["target_pose_delta"], [1, 2, 2])
        self.assertEqual((root["source_object_angle_deg"], root["source_pose_angle_deg"]), (90, 0))
        self.assertEqual((root["target_object_angle_deg"], root["target_pose_angle_deg"]), (0, 90))
        self.assertEqual((root["error"], root["angle_error_deg"]), (0, 0))

    def test_support_drift_distinguishes_source_motion_sliding_and_signed_height(self):
        first = sample(side(supports=[(1, 2, 3)] * 6), side(axes=Z, supports=[(-2, 1, 0)] * 6), scale=2)
        second = deepcopy(first)
        second["source"]["supports"][4] = [2, 2, 3]
        second["target"]["supports"] = [
            [-2, 1.125, 0], [-1.625, 1.5, 0], [-2, 1, 0.25], [-2, 1, -0.5], [-2, 3, 0], [-1.9, 1, 0.1]]
        fixed, slip, lift, drop, moving, diagonal = compare(first, second, 0.125)["supports"]
        self.assertTrue(fixed["source_planted"] and fixed["target_planted"])
        self.assertEqual(fixed["status"], "PLANTED")
        self.assertTrue(slip["target_sliding"])
        self.assertEqual((slip["target_horizontal"], slip["target_drift"], slip["target_dz"]), (0.625, 0.625, 0))
        self.assertFalse(slip["within_tolerance"])
        self.assertTrue(lift["target_lifted"] and not lift["target_sliding"])
        self.assertTrue(drop["target_dropped"] and not drop["target_lifted"])
        self.assertEqual(drop["target_dz"], -0.5)
        self.assertEqual(moving["status"], "SOURCE_MOVED")
        self.assertEqual((moving["source_horizontal"], moving["target_horizontal"], moving["error"]), (1, 2, 0))
        self.assertFalse(moving["source_planted"] or moving["target_sliding"])
        self.assertEqual(diagonal["status"], "TARGET_DRIFT")
        self.assertFalse(diagonal["target_planted"] or diagonal["target_sliding"] or diagonal["target_lifted"])

    def test_small_rotations_and_half_turn(self):
        first = sample(side(), side())
        second = deepcopy(first)
        for angle in (1e-8, 179.99999999):
            c, s = cos(radians(angle)), sin(radians(angle))
            second["target"]["rotation"] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
            self.assertAlmostEqual(compare(first, second, 1)["root"]["angle_error_deg"], angle, places=10)

    def test_no_silent_truncation_or_division_by_zero(self):
        first = sample(side(), side())
        for current, code in ((sample(side(supports=[(0, 0, 0)]), side()), "SUPPORT_MISMATCH"),
                              (sample(side(size=0), side()), "INVALID_TRANSFORM")):
            with self.assertRaises(QueryError) as error:
                compare(first, current, 0.1)
            self.assertEqual(error.exception.code, code)
        with self.assertRaises(QueryError) as error, time_budget(1e-12):
            compare(first, first, 0.1)
        self.assertEqual(error.exception.code, "TIMEOUT")
