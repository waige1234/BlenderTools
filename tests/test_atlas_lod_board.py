"""解析峰、端点和同归属重归一化的独立离线测试。"""

from math import sqrt
import unittest

from tools.review_atlas_lod_board import COLORS, LEVELS, _analytic, _probe
from tools.review_atlas_normal_board import _unit, _angle


class LodBoard(unittest.TestCase):
    def test_gray_zero_error_at_both_endpoints(self):
        rgb = COLORS["ao"]
        self.assertEqual(_probe(rgb, 0), ([0.]*3, [0.]*3, 1.))
        self.assertEqual(_probe(rgb, 1), ([102.]*3, [102.]*3, .625))
        full, ref, weight = _probe(rgb, .5)
        self.assertEqual(weight, .8125)
        self.assertEqual(full, [51.]*3)
        self.assertAlmostEqual(ref[0], 31.875/.8125)
        self.assertGreater(full[0]-ref[0], 11)

    def test_far_normal_is_parallel_not_identical(self):
        rgb = COLORS["normal"]
        a, _, b, c = [[2*x-255 for x in row] for row in rgb]
        self.assertEqual([2*x+3*y for x, y in zip(a, b)], [3*z for z in c])
        self.assertEqual(sum(x*x for x in b), sum(x*x for x in c))
        full, ref, weight = _probe(rgb, 1)
        self.assertEqual(weight, .625)
        self.assertNotEqual(full, ref)
        self.assertAlmostEqual(_angle(_unit(full), _unit(ref)), 0.)

    def test_interior_peak_is_not_midpoint(self):
        for name, d in (("ao", 5/8), ("normal", 9/32)):
            peak = 1/(1+sqrt(d))
            self.assertIn(peak, LEVELS)
            self.assertAlmostEqual(_analytic(name, 0), 0.)
            self.assertAlmostEqual(_analytic(name, 1), 0.)
            self.assertGreater(_analytic(name, peak), _analytic(name, .5))
            self.assertGreater(_analytic(name, peak), _analytic(name, peak-.001))
            self.assertGreater(_analytic(name, peak), _analytic(name, peak+.001))

    def test_analytic_curve_matches_direct_samples(self):
        for i in range(257):
            t = i/256
            whole, own, weight = _probe(COLORS["ao"], t)
            self.assertAlmostEqual(abs(whole[0]-own[0]), _analytic("ao", t), places=10)
            whole, own, w = _probe(COLORS["normal"], t)
            self.assertEqual(weight, w)
            self.assertAlmostEqual(_angle(_unit(whole), _unit(own)), _analytic("normal", t), places=10)


if __name__ == "__main__":
    unittest.main()
