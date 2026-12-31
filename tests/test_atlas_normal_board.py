"""独立法线板的浮点解包、夹角、符号和同归属控制。"""

from math import hypot
import unittest

from tools.review_atlas_normal_board import _angle, _angles, _unit
from tools.review_atlas_textures import _probe


class NormalBoard(unittest.TestCase):
    def test_unreliable_direction(self):
        for color in ((127.5,)*3, (128,)*3, (127,)*3, (127, 128, 128)):
            with self.assertRaises(RuntimeError):
                _unit(color)
        self.assertAlmostEqual(hypot(*_unit((127., 128., 129.))), 1.)

    def test_sphere_and_sign(self):
        self.assertAlmostEqual(_angle((1., 0., 0.), (-1., 0., 0.)), 180.)
        a = (127.5, 255., 127.5)
        b = (127.5, 127.5, 255.)
        for value, expected in zip(_angles(a, b), (90., 90., 180.)):
            self.assertAlmostEqual(value, expected)
        for value, expected in zip(_angles(a, a), (0., 180., 180.)):
            self.assertAlmostEqual(value, expected)

    def test_normalize_after_filtering(self):
        # 同一射线上的不同长度应给出零偏差，近零不可解包的方向另测。
        a, b = (127.5, 227.5, 227.5), (127.5, 157.5, 157.5)
        filtered, flipped, convention = _angles(a, b)
        self.assertAlmostEqual(filtered, 0.)
        self.assertAlmostEqual(flipped, 90.)
        self.assertAlmostEqual(convention, 90.)

    def test_foreign_slope_and_interior(self):
        row = bytes((128, 218, 218))*52+bytes((128, 128, 255))+bytes((128, 37, 218))*75
        members = bytes((1,))*52+bytes(1)+bytes((2,))*75
        values = []
        for x in (35.1875, 47.5, 47.984375):
            whole, isolated, weight = _probe(row*128, members*128, x, 64.5)
            self.assertEqual(isolated, [128., 218., 218.])
            angle, combined, convention = _angles(whole, isolated)
            self.assertLessEqual(convention, combined)
            self.assertLessEqual(combined, convention+angle+1e-10)
            values.append((angle, weight))
        self.assertEqual(values[0], (0., 1.))
        self.assertLess(values[0][0], values[1][0])
        self.assertLess(values[1][0], values[2][0])
        self.assertLess(values[2][1], values[1][1])


if __name__ == "__main__":
    unittest.main()
