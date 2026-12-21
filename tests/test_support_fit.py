"""多支撑点共用根平移。以对称性、勾股关系和等距条件独立核对解。"""

from copy import deepcopy
from math import dist, inf, nan, sqrt
from sys import float_info
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._support_fit import fit


X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)


class SupportFitTests(unittest.TestCase):
    def expect(self, vectors, center, radius, axes=None):
        original = deepcopy((vectors, axes))
        actual, error = fit(vectors, axes=axes)
        self.assertIsInstance(actual, list)
        self.assertIsInstance(error, float)
        self.assertLessEqual(dist(actual, center), 2e-14*radius)
        self.assertLessEqual(abs(error-radius), 2e-14*radius)
        self.assertEqual(error, max(dist(actual, v) for v in vectors))
        self.assertEqual(original, (vectors, axes))
        self.assertEqual(fit(vectors[::-1], axes), (actual, error))

    def test_single_coincident_and_collinear(self):
        self.expect([(2, -1, 3)], [2, -1, 3], 0)
        self.expect([X]*8, X, 0)
        self.expect([(-2, 1, 0), (4, 1, 0), (-1, 1, 0)] + [(0, 1, 0)]*5, [1, 1, 0], 3)
        self.expect([(-2, 0, 0), (2, 0, 0), (0, 1, 0)], [0, 0, 0], 2)

    def test_pairwise_compatible_but_no_shared_translation(self):
        # 边长 2 的等边三角形。每对均可在容差 1 内兼顾，三点的共同半径却更大。
        triangle = [(1, 0, 0), (-1, 0, 0), (0, sqrt(3), 0)]
        for i in range(3):
            self.assertLessEqual(fit([triangle[i], triangle[i-1]])[1], 1)
        self.expect(triangle, [0, 1/sqrt(3), 0], 2/sqrt(3))
        self.assertGreater(fit(triangle)[1], 1)

    def test_coplanar_and_four_active(self):
        self.expect([(2, 2, 7), (2, -2, 7), (-2, -2, 7), (-2, 2, 7)], [0, 0, 7], sqrt(8))
        # 平移后的正四面体，另一个内部点不能改变球心。
        points = [(3, 4, 5), (1, 2, 5), (3, 2, 3), (1, 4, 3), (2, 3, 3)]
        self.expect(points, [2, 3, 4], sqrt(3))
        self.expect(points, [2, 3, 4], sqrt(3), [Z, X, Y])

    def test_perpendicular_error_is_not_free(self):
        self.expect([(0, 0, 5), (1, 0, 0)], [0, 0, 0], 5, [X, Y])
        self.expect([(2, 5, 0), (2, -1, 0)], [2, 0, 0], 5, [X])
        self.expect([(0, 0, 7)], [0, 0, 0], 7, [X])

    def test_line_equal_world_distances(self):
        # x² + 9 = (5-x)²，投影的中点 2.5 无法达到最小世界残差。
        self.expect([(0, 3, 0), (5, 0, 0)], [1.6, 0, 0], 3.4, [X])
        self.expect([(-2.4, 1.8, 0), (3, 4, 0)], [0.96, 1.28, 0], 3.4, [(0.6, 0.8, 0)])

    def test_plane_three_active_with_different_heights(self):
        # 关于 Y 轴对称，25 + y² = (6-y)²。再将平面和点同时绕 Y 轴倾斜。
        self.expect([(-3, 0, 4), (3, 0, 4), (0, 6, 0)], [0, 11/12, 0], 61/12, [X, Y])
        self.expect([(-5, 0, 0), (-1.4, 0, 4.8), (0, 6, 0)], [0, 11/12, 0], 61/12,
                    [Y, (0.6, 0, 0.8)])

    def test_large_and_small_scales(self):
        for scale in (1e-250, 1e250):
            self.expect([(0, 3*scale, 0), (5*scale, 0, 0)], [1.6*scale, 0, 0], 3.4*scale, [X])
            self.expect([(-scale, 0, 0), (scale, 0, 0), (0, 2*scale, 0)], [0, 0.75*scale, 0], 1.25*scale)
        self.expect([(1e290, 0, 0), (1e290, 2e-290, 0)], [1e290, 1e-290, 0], 1e-290)
        self.expect([(float_info.max, 0, 0), (-float_info.max, 0, 0)], [0, 0, 0], float_info.max)

    def test_almost_coplanar(self):
        # 各点到原点的距离相同且重心为零，即使高度平方在双精度下已下溢。
        h = 1e-190
        points = [(1, 0, h), (-1, 0, h), (0, 1, -h), (0, -1, -h)]
        self.assertEqual(fit(points), ([0, 0, 0], 1))

    def test_invalid_inputs(self):
        bad = (None, [], [X]*9, [1], [[1, 2]], [[nan, 1, 0]], [[inf, 1, 0]], [[10**600, 1, 0]],
               [[True, 1, 0]], [[0, 1, "z"]])
        for vectors in bad:
            with self.subTest(vectors=vectors), self.assertRaises(QueryError):
                fit(vectors)
        for axes in ([], [X, X], [X, Y, Z, X], [X, (0.6, 0.8, 0)], [(0, 0, 0)], [(1, 0, 1)], [(0, nan, 0)]):
            with self.subTest(axes=axes), self.assertRaises(QueryError):
                fit([X], axes)
        with self.assertRaises(QueryError) as error:
            fit([[float_info.max]*3, [-float_info.max]*3])
        self.assertEqual(error.exception.code, "INVALID_RESULT")

    def test_timeout(self):
        with self.assertRaises(QueryError) as error, time_budget(1e-30):
            fit([X, Y, Z])
        self.assertEqual(error.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
