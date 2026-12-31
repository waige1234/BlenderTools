"""离线验证非恒色图集的供体、权重和先混合再归一的参考值。"""

import unittest

from tools.review_atlas_textures import _axis, _layout, _probe


class AtlasTextures(unittest.TestCase):
    def test_padding_donors(self):
        owners, padded, donors = _layout()
        self.assertEqual(sum(bool(i) for i in owners), 8352)
        self.assertEqual(len(donors), 2360)
        for i, donor in donors.items():
            y, x = divmod(i, 128)
            candidates = ((max(abs(dx), abs(dy)), i+dy*128+dx)
                          for dy in range(-4, 5) for dx in range(-4, 5) if owners[i+dy*128+dx])
            self.assertEqual(min(candidates)[1], donor)
            self.assertEqual(padded[i], owners[donor])
        self.assertFalse(any(padded[52::128]))

    def test_subpixel_kernel(self):
        for x in (16.015625, 47.5, 47.984375, 111.984375):
            for step in (4, 8):
                taps = _axis(x, step)
                self.assertEqual(sum(w for i, w in taps), 1)
                self.assertEqual(sum((i+.5)*w for i, w in taps), x)
                self.assertGreaterEqual(min(w for i, w in taps), 0)
        with self.assertRaises(RuntimeError):
            _axis(1, 8)

    def test_mix_then_normalize(self):
        # 细层只有本归属，粗层有 3/4 本归属。混合前分别归一化将错误地等权平均两种颜色。
        pixels = bytes((10, 0, 0))*48+bytes((210, 0, 0))*4+bytes((0, 224, 0))*76
        owners = bytes([1])*52+bytes([2])*76
        value, reference, weight = _probe(pixels*128, owners*128, 48, 64)
        self.assertEqual(weight, .875)
        self.assertEqual(value, [83.75, 28., 0.])
        self.assertEqual(reference, [83.75/.875, 0., 0.])
        self.assertNotAlmostEqual(reference[0], (110+57.5/.75)/2)

    def test_local_variation_without_contamination(self):
        pixels = bytes((240, 16, 20, 0, 14, 40))*(128*64)
        _, padded, _ = _layout()
        value, reference, weight = _probe(pixels, padded, 35.1875, 64.875)
        self.assertEqual(weight, 1)
        self.assertEqual(value, [120., 15., 30.])
        self.assertEqual(reference, value)
        with self.assertRaises(RuntimeError):
            _probe(pixels, padded, 52.5, 64.5)


if __name__ == "__main__":
    unittest.main()
