"""用几何关系和逐轴旋转独立核对支撑点、位移对齐与根位置修正。"""

from copy import deepcopy
from math import cos, dist, pi, radians, sin
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._support_fk import map_offset, position, prepare, root_offset
from test_retarget_map import bone
from test_transfer_math import rotation


ZERO = [0, 0, 0]


def world(offset=ZERO, scale=1, **angles):
    return [[scale*x for x in row] + [offset[i]] for i, row in enumerate(rotation(**angles))] + [[0, 0, 0, 1]]


class SupportFKTests(unittest.TestCase):
    def setUp(self):
        self.rest = {"Root": bone(), "Tip": bone("Root", (0, 1, 0), length=2)}

    def chain(self, matrix=None, point="TAIL", name="Tip"):
        return prepare(self.rest, world() if matrix is None else matrix, "Root", name, point)

    def near(self, actual, expected):
        self.assertIsInstance(actual, list)
        self.assertLess(dist(actual, expected), 1e-11)

    def test_planted_keys_and_linear_midpoint(self):
        chain = self.chain()
        step = radians(7.5)
        x, y = 2*sin(step), 2*(1-cos(step))
        self.near(position(chain, ZERO, {}), [0, 3, 0])
        self.near(position(chain, [x, y, 0], {"Tip": [0, 0, step]}), [0, 3, 0])
        p = position(chain, [x/2, y/2, 0], {"Tip": [0, 0, step/2]})
        self.assertAlmostEqual(dist(p, [0, 3, 0]), 2*(1-cos(step/2)), places=13)

    def test_three_axis_pose(self):
        x, y, z = 0.62, -0.35, 0.3
        # 先绕局部 X，再 Y，最后 Z。
        a, b, c = sin(y)*sin(x), cos(x), cos(y)*sin(x)
        expected = [2*(a*cos(z)-b*sin(z)), 1+2*(a*sin(z)+b*cos(z)), 2*c]
        self.near(position(self.chain(), ZERO, {"Tip": [x, y, z]}), expected)
        self.near(position(self.chain(point="HEAD"), ZERO, {"Tip": [x, y, z]}), [0, 1, 0])

    def test_roll_and_disconnected_offset(self):
        self.rest = {"Root": bone(head=(1, 2, 3), roll=90),
                     "Middle": bone("Root", (3, 4, 3), angle=90, length=2),
                     "Tip": bone("Middle", (1, 4, 3), roll=-90)}
        self.rest["Middle"]["connected"] = False
        old = deepcopy(self.rest)
        chain = self.chain()
        self.assertEqual(old, self.rest)
        self.near(position(chain, ZERO, {}), [1, 5, 3])
        # 末骨局部 X 轴为 +Z，旋转后末端位于 (0,4,3)。中骨局部 Z 为 +Z，
        # 再绕 (3,4,3) 得 (3,1,3)。根局部 X 为 -Z，绕 (1,2,3) 得 (0,0,3)。
        pose = {"Root": [pi/2, 0, 0], "Middle": [0, 0, pi/2], "Tip": [pi/2, 0, 0]}
        self.near(position(chain, ZERO, pose), [0, 0, 3])
        self.rest.clear()
        self.near(position(chain, [1, 0, 0], pose), [0, 0, 2])

    def test_root_position_uses_rest_axes_only(self):
        self.rest["Root"] = bone(head=(1, 0, 3), angle=90)
        matrix = world([7, 4, 2], scale=2, z=pi/2)
        chain = self.chain(matrix, "HEAD", "Root")
        # 根静止朝向和对象朝向合成 180°，根姿势旋转不会再旋转位移。
        self.near(position(chain, [2, 3, 1], {"Root": [0.3, 0.4, 0.5]}), [3, 0, 10])
        self.near(root_offset(chain, [-4, -6, 2]), [2, 3, 1])

    def test_world_delta_roundtrip(self):
        self.rest["Root"] = bone(roll=32)
        chain = self.chain(world([8, 2, -1], 2.5, x=0.3, y=0.6, z=-0.7))
        pose = {"Root": [0.31, 0.23, 0.6], "Tip": [-0.22, 0.11, -0.13]}
        delta = [0.37, -0.1, 0.7]
        start = position(chain, ZERO, pose)
        end = position(chain, root_offset(chain, delta), pose)
        self.near(end, [a+b for a, b in zip(start, delta, strict=True)])

    def test_map_world_displacement_once_without_rest_roll(self):
        src = self.chain(world([7, 0, 0], 2, z=pi/2))
        self.rest["Root"] = bone(roll=57)
        dst = self.chain(world([4, 0, 0], 3, x=pi/2))
        # 两个世界增量分别对应骨架空间 (1,2,3) 和 1.5 × (1,2,3)。
        out = map_offset(src, dst, 1.5, [-4, 2, 6])
        self.near(out, [4.5, -13.5, 9])
        self.near(map_offset(dst, src, 1/1.5, out), [-4, 2, 6])
        self.near(map_offset(src, dst, 1.5, ZERO), ZERO)

    def test_invalid_world_transforms(self):
        for i, j, value in ((0, 0, -1), (0, 0, 0), (0, 0, 2), (0, 1, 0.2),
                            (3, 0, 1), (2, 3, float("inf"))):
            matrix = world()
            matrix[i][j] = value
            with self.subTest(i=i, j=j, value=value), self.assertRaises(QueryError) as e:
                self.chain(matrix)
            self.assertEqual(e.exception.code, "INVALID_TRANSFORM")

    def test_hierarchy_and_inheritance_rejected(self):
        for change in (dict(parent="Gone"), dict(parent="Tip"), dict(parent=None), dict(parent=[]),
                       dict(matrix=[]), dict(tail=[0, 1, 0]), dict(head=[0, 1]),
                       dict(inherit_scale="NONE"), dict(inherit_rotation=False), dict(local_location=False)):
            rest = deepcopy(self.rest)
            rest["Tip"].update(change)
            with self.subTest(change=change), self.assertRaises(QueryError):
                prepare(rest, world(), "Root", "Tip", "TAIL")
        self.rest["Root"]["parent"] = "Tip"
        with self.assertRaises(QueryError):
            self.chain()

    def test_invalid_vectors_and_timeout(self):
        chain = self.chain()
        for bad in (None, (False, 1, 2), [0, float("nan"), 0], [0, 0]):
            with self.subTest(bad=bad), self.assertRaises(QueryError):
                position(chain, ZERO, {"Root": bad})
        for value in (-1, 0, True, float("inf")):
            with self.subTest(value=value), self.assertRaises(QueryError):
                map_offset(chain, chain, value, ZERO)
        for call in (self.chain, lambda: position(chain, ZERO, {}), lambda: root_offset(chain, ZERO),
                     lambda: map_offset(chain, chain, 1, ZERO)):
            with self.assertRaises(QueryError) as e, time_budget(1e-30):
                call()
            self.assertEqual(e.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
