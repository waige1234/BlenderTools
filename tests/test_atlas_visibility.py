"""矩形遮挡、坐标映射、寻址和实际板颜色判定的离线对照。"""

from collections import Counter
from math import hypot, sqrt
import unittest

from tools.review_atlas_visibility import BOTH, _address, _coord, _front, _image, _linear, _matrix


class AtlasVisibility(unittest.TestCase):
    def test_depth_order(self):
        hits = Counter(_front(x, y, BOTH) for y in range(128) for x in range(128))
        self.assertEqual(hits, {None: 12288, "A": 2304, "B": 1024, "target": 768})
        self.assertEqual(_front(67, 64, ("B", "A")), "B")
        self.assertEqual(_front(67, 64, ("back",)), "target")
        self.assertEqual(_front(67, 64, ("full",)), "full")
        self.assertIsNone(_front(96, 64, BOTH))

    def test_map_order(self):
        matrix = _matrix("clear")
        self.assertEqual(_coord(matrix, 31.5, 31.5), [.125, -.25])
        u, v = _coord(matrix, 95.5, 31.5)
        self.assertAlmostEqual(u, 1.25*sqrt(3)/2+.125)
        self.assertAlmostEqual(v, .375)
        self.assertAlmostEqual(hypot(matrix[0][0], matrix[1][0]), 1.25)
        self.assertAlmostEqual(hypot(matrix[0][1], matrix[1][1]), .75)

    def test_address_is_not_linear_reconstruction(self):
        self.assertEqual(_address(-.25, "REPEAT"), .75)
        self.assertEqual(_address(-.25, "MIRROR"), .25)
        self.assertEqual(_address(-.25, "EXTEND"), 0.)
        self.assertEqual(_address(1., "REPEAT"), 0.)
        self.assertEqual(_linear(1., "REPEAT"), .5)
        self.assertEqual(_linear(1., "MIRROR"), 127.5/128)
        self.assertEqual(_linear(-1., "EXTEND"), .5/128)
        self.assertEqual(_linear(-.25/128, "REPEAT"), 1-_linear(.25/128, "REPEAT"))

    def test_high_scale(self):
        large, local = _matrix("coarse"), _matrix("coarse_local")
        self.assertEqual(_coord(local, 32, 64), [4.25/128, .5390625])
        for x in range(32, 96):
            u, v = _coord(large, x, 64)
            a, b = _coord(local, x, 64)
            self.assertEqual((u-a, v-b), (1., 0.))
            self.assertEqual(_linear(a, "REPEAT"), _linear(u, "REPEAT"))
        self.assertEqual(_coord(local, 33, 64)[0]-_coord(local, 32, 64)[0], 16/128)

    def test_foreground_color_is_checked(self):
        pixels = bytearray(128*128*3)
        for y in range(32, 96):
            for x in range(32, 96):
                i = 3*(y*128+x)
                pixels[i:i+3] = bytes((255, 255, 0))
        self.assertEqual(_image(pixels, ("full",), _matrix("full"), "REPEAT")["visible"], 0)
        pixels[i] = 0
        with self.assertRaises(RuntimeError):
            _image(pixels, ("full",), _matrix("full"), "REPEAT")


if __name__ == "__main__":
    unittest.main()
