"""纯数值动作传递。用独立逐轴相乘核对按行存储的矩阵、欧拉连续性和根位移。"""

from copy import deepcopy
import json
from math import atan, cos, degrees, dist, pi, radians, sin, tau
from struct import pack, unpack
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._transfer_math import local_rest, transform


IDENTITY = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


def product(a, b):
    return [[sum(a[i][k]*b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def rotation(x=0, y=0, z=0):
    rx = [[1, 0, 0], [0, cos(x), -sin(x)], [0, sin(x), cos(x)]]
    ry = [[cos(y), 0, sin(y)], [0, 1, 0], [-sin(y), 0, cos(y)]]
    rz = [[cos(z), -sin(z), 0], [sin(z), cos(z), 0], [0, 0, 1]]
    return product(rz, product(ry, rx))


def rest(basis, parent=None):
    return dict(parent=parent, matrix=[r + [i+2] for i, r in enumerate(basis)] + [[0, 0, 0, 1]])


def single(x):
    return unpack("!f", pack("!f", x))[0]


def solve(values, src=IDENTITY, dst=IDENTITY, *, location=False, scale=1.0, compensate=True):
    return transform(src, dst, values, location=location, scale=scale, compensate_rest=compensate)


class TransferMathTests(unittest.TestCase):
    def check_rotation(self, actual, expected):
        self.assertLess(max(dist(a, b) for a, b in zip(actual, expected, strict=True)), 2e-6)

    def test_local_rest_removes_only_parent(self):
        root = rotation(0.21, 0.5, -1.1)
        tip = rotation(0.2, -0.33, 0.7)
        bones = {"Root": rest(root), "Tip": rest(product(root, tip), "Root")}
        keep = deepcopy(bones)
        self.check_rotation(local_rest(bones, "Root"), root)
        self.check_rotation(local_rest(bones, "Tip"), tip)
        self.assertEqual(bones, keep)

    def test_twenty_degree_correction_and_turns(self):
        angles = [0, 70, 140, 200, 270, 350, 360, 410, 560, 675, 730]
        values = [[0, 0, radians(x)] for x in angles]
        rows, blockers = solve(values, dst=rotation(z=radians(20)), scale=3)
        self.assertFalse(blockers)
        self.assertEqual(len(rows), len(values))
        for row, source in zip(rows, angles, strict=True):
            self.assertLess(abs(degrees(row[2]) - (source-20)), 5e-5)
            self.assertEqual(row[:2], [0, 0])
        self.assertGreater(rows[-1][2], tau)

    def test_roll_and_noncanonical_euler_branch(self):
        source = [[0, radians(y), 0] for y in (150, 160, 170, 180, 190)]
        rows, blockers = solve(source, dst=rotation(y=radians(20)))
        self.assertFalse(blockers)
        for row, expected in zip(rows, (130, 140, 150, 160, 170), strict=True):
            self.assertLess(dist(row, (0, radians(expected), 0)), 2e-6)

    def test_three_axis_matrix_order_and_independent_input(self):
        src = rotation(-0.23, 0.47, 0.6)
        dst = rotation(0.55, -0.28, 0.08)
        source = [[0.21, -0.43, 0.52], [0.3, -0.4, 0.58], [0.18, -0.3, 0.91]]
        keep = deepcopy((src, dst, source))
        rows, blockers = solve(source, src, dst)
        self.assertFalse(blockers)
        for angles, result in zip(source, rows, strict=True):
            self.check_rotation(product(dst, rotation(*result)), product(src, rotation(*angles)))
            self.assertTrue(all(single(x) == x for x in result))
        rows[0][0] = 99
        self.assertEqual((src, dst, source), keep)

    def test_initial_branch_preserves_turn_count(self):
        angles = [tau*3 + 0.25, tau*3 + 0.45]
        rows, blockers = solve([[t, 0, 0] for t in angles], src=rotation(x=0.2))
        self.assertFalse(blockers)
        self.assertLess(dist([row[0] for row in rows], [t + 0.2 for t in angles]), 2e-6)

    def test_same_rest_or_no_compensation_keeps_explicit_turns(self):
        basis = rotation(0.8, -0.3, 0.4)
        values = [[0, 0, 0], [single(pi), single(pi/2), single(-4*tau)]]
        for dst, enabled in ((basis, True), (IDENTITY, False)):
            rows, blockers = solve(values, basis, dst, compensate=enabled)
            self.assertEqual((rows, blockers), (values, []))
            self.assertIsNot(rows[0], values[0])

    def test_root_translation_rotated_and_scaled(self):
        src, dst = rotation(z=pi/2), rotation(y=pi/2)
        values = [[1, 2, 3], [0, 0, 0], [-2, -4, -6]]
        rows, blockers = solve(values, src, dst, location=True, scale=2)
        self.assertEqual((rows, blockers), ([[-6, 2, -4], [0, 0, 0], [12, -4, 8]], []))
        plain, blockers = solve(values, src, dst, location=True, scale=1.5, compensate=False)
        self.assertEqual((plain, blockers), ([[1.5, 3, 4.5], [0, 0, 0], [-3, -6, -9]], []))

    def test_near_gimbal_lock(self):
        for sign in (-1, 1):
            for error in (0, 1e-7):
                src = rotation(y=sign*radians(20))
                rows, blockers = solve([[0, sign*(radians(70)-error), 0]], src)
                self.assertEqual(blockers, ["GIMBAL_LOCK"])
                self.assertEqual(len(rows), 1)
        rows, blockers = solve([[0, radians(69), 0]], src=rotation(y=radians(20)))
        self.assertFalse(blockers)
        self.assertLess(abs(rows[0][1]-radians(89)), 2e-6)

    def test_large_and_ambiguous_jumps(self):
        for jump in ([0, 0, pi], [0, 0, single(-pi)], [tau, 0, 0], [0, 0, 1.2*pi],
                     [2*pi/3, 2*atan(1/3), -2*pi/3]):  # 各轴均小于 π，合成相对转角仍为 π。
            with self.subTest(jump=jump):
                rows, blockers = solve([[0, 0, 0], jump], src=rotation(z=0.2))
                self.assertIn("EULER_JUMP", blockers)
                self.assertEqual(len(rows), 2)

    def test_storage_range_and_rotation_precision(self):
        rows, blockers = solve([[3e38, 1, 0], [3e38, 0, 0]], location=True, scale=2)
        self.assertEqual(blockers, ["LOCATION_PRECISION"])
        json.dumps(rows, allow_nan=False)
        self.assertEqual(solve([[1e-30, 0, 0]], location=True, scale=1e-30)[1], ["LOCATION_PRECISION"])
        self.assertEqual(solve([[0, 0, 1e12]])[1], ["ROTATION_PRECISION"])

    def test_invalid_rest_and_inputs(self):
        for faulty in ([], None, [[1, 0, 0]]*3, [[-1, 0, 0], *IDENTITY[1:]],
                       [[1, 0.2, 0], *IDENTITY[1:]], [[float("nan"), 0, 0], *IDENTITY[1:]],
                       [[2, 0, 0], [0, 2, 0], [0, 0, 2]]):
            with self.subTest(matrix=faulty), self.assertRaises(QueryError) as exc:
                solve([[0, 0, 0]], src=faulty)
            self.assertEqual(exc.exception.code, "INVALID_REST")
        for bones in ({}, {"A": rest(IDENTITY, "B")}, {"A": rest(IDENTITY, "A")}, {"A": {}}):
            with self.assertRaises(QueryError) as exc:
                local_rest(bones, "A")
            self.assertEqual(exc.exception.code, "INVALID_REST")
        for bad in (None, [()], [[1, True, 0]], [[1, 0, 1e40]], [[0, 0, float("inf")]]):
            with self.assertRaises(QueryError) as exc:
                solve(bad)
            self.assertEqual(exc.exception.code, "INVALID_RESULT")
        for bad in (0, -1, True, 10**400, None, float("nan")):
            with self.assertRaises(QueryError) as exc:
                solve([[0, 0, 0]], scale=bad)
            self.assertEqual(exc.exception.code, "INVALID_RESULT")
        for args in (dict(compensate=1), dict(location=0)):
            with self.assertRaises(QueryError) as exc:
                solve([[0, 0, 0]], **args)
            self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")

    def test_empty_and_timeout(self):
        self.assertEqual(solve([]), ([], []))
        for query in (lambda: solve([[0, 0, 0]]), lambda: local_rest({"A": rest(IDENTITY)}, "A")):
            with self.assertRaises(QueryError) as exc, time_budget(1e-20):
                query()
            self.assertEqual(exc.exception.code, "TIMEOUT")
