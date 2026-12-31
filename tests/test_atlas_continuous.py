"""离线检验连续坐标、斜边扩展和全体中心的对照上界。"""

import unittest

from tools.review_atlas_continuous import _box, _expected, _mask, _peaks, _sample


def _levels(gap, padding):
    palette = (bytes(3), bytes((255, 0, 0)), bytes((0, 255, 0)))
    image = b"".join(palette[i] for i in _mask(gap, padding))
    return {step: _box(image, step) for step in (4, 8)}


class AtlasContinuous(unittest.TestCase):
    def test_continuous_pixel_coordinates(self):
        levels = {step: [value for y in range(128//step) for x in range(128//step)
                         for value in ((x+.5)*step, (y+.5)*step, step)] for step in (4, 8)}
        for x, y in ((47.5, 64.5), (47.984375, 64.5), (20.015625, 44.015625)):
            self.assertEqual(_sample(levels, x, y), [x, y, 6.])
        self.assertEqual(_sample(levels, 0., 128.), [3., 125., 6.])

    def test_real_slant_and_staircase(self):
        for gap in (9, 25):
            owners = _mask(gap, 0)
            self.assertEqual(owners[43*128+19], 1)
            self.assertEqual(owners[44*128+19], 0)
            self.assertEqual(owners[44*128+20], 1)
            self.assertEqual(owners[44*128+107], 2)
            self.assertEqual(len(set(map(tuple, _expected(gap)))), 32)
            for x, y in _expected(gap):
                outer = 16+(y-16)/8
                label = 1 if outer < x < 48 else 2 if 48+gap < x < 128-outer else 0
                self.assertGreater(label, 0)
                self.assertEqual(owners[int(y)*128+int(x)], label)

    def test_peak_between_centers(self):
        levels = _levels(9, 4)
        center, cell = _peaks(levels, _mask(9, 0))
        # 缩小 8 倍后，第一列绿色占比 3/8，红色内缘左侧 0.5 像素的双线性权重为 3.5/8。
        self.assertEqual(center, 255*(3/8)*(3.5/8)*.5)
        self.assertEqual(cell, 255*(3/8)*.5*.5)
        foreign = _sample(levels, 47.984375, 64.5)[1]
        self.assertLess(center, foreign)
        self.assertLess(foreign, cell)

    def test_safe_control(self):
        levels = _levels(25, 12)
        self.assertEqual(_peaks(levels, _mask(25, 0)), (0., 0.))
        for x, y in _expected(25):
            self.assertEqual(_sample(levels, x, y), [255., 0., 0.] if x < 48 else [0., 255., 0.])


if __name__ == "__main__":
    unittest.main()
