"""单位块验收以正面积为准，区分接触、跨块和无法判定的 UV 面。"""

import math
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError
from BlenderTools._uv_tiles import TILE_BUDGET, covered_tiles, udim


class TileTests(unittest.TestCase):
    def assertCoverage(self, polygon, expected):
        for points in (polygon, polygon[::-1]):
            self.assertEqual(covered_tiles(points, [TILE_BUDGET]), expected)

    def test_numbering(self):
        self.assertEqual([udim(0, 0), udim(9, 0), udim(0, 1), udim(9, 99)],
                         [1001, 1010, 1011, 2000])
        for coords in ((-1, 1), (10, 0), (1, -1), (0, 100), (0.5, 1), (False, 0)):
            self.assertIsNone(udim(*coords))

    def test_full_cells_and_negative_bounds(self):
        self.assertCoverage([(-2, -3), (1, -3), (1, 0), (-2, 0)],
                            {(x, y) for x in range(-2, 1) for y in range(-3, 0)})

    def test_corner_contact_and_narrow_crossing(self):
        self.assertCoverage([(0, 0), (2, 0), (0, 2)], {(0, 0), (0, 1), (1, 0)})
        self.assertCoverage([(0, 0), (2, 0), (0, math.nextafter(2, 3))],
                            {(0, 0), (0, 1), (1, 0), (1, 1), (0, 2)})
        self.assertCoverage([(0, 0), (1, 1), (math.nextafter(1, 2), 1)], {(0, 0), (1, 0)})

    def test_concave_notch_and_interior_cells(self):
        poly = [(0, 0), (5, 0), (5, 4), (4, 4), (4, 3), (1, 3), (1, 4), (0, 4)]
        self.assertCoverage(poly, {(x, y) for x in range(5) for y in range(3)} | {(0, 3), (4, 3)})
        self.assertCoverage([(0.1, 0.1), (0.2, 0.1), (0.1, 0.2)], {(0, 0)})

    def test_collinear_and_repeated_corners(self):
        self.assertCoverage([(0, 0), (0, 0), (1, 0), (2, 0), (0, 1), (0, 0)],
                            {(0, 0), (1, 0)})
        for polygon in ([], [(1, 1)] * 3, [(0, 1), (3, 4), (-1, 0)]):
            self.assertCoverage(polygon, set())

    def test_self_contact_crossing_and_nonfinite_are_unknown(self):
        for polygon in ([(0, 0), (3, 2), (0, 2), (2, 0)],
                        [(0, 0), (2, 0), (1, 0), (1, 1)],
                        [(0, 0), (2, 0), (2, 1), (1, 0), (0, 1)],
                        [(0, 0), (math.nan, 1), (1, 0)]):
            self.assertCoverage(polygon, None)

    def test_shared_budget_and_deadline(self):
        tri = [(0, 0), (1, 0), (0, 1)]
        budget = [10]
        self.assertEqual(covered_tiles(tri, budget), {(0, 0)})
        self.assertIsNone(covered_tiles(tri, budget))
        self.assertCoverage([(0, 0), (1e30, 1), (1e30, 2)], None)
        self.assertCoverage([(i, i % 2) for i in range(2000)], None)
        with patch("BlenderTools._core.check_time", side_effect=QueryError("TIMEOUT", "late")):
            with self.assertRaises(QueryError):
                covered_tiles(tri, [TILE_BUDGET])


if __name__ == "__main__":
    unittest.main()
