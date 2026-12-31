"""离线检查法线分量、遮蔽差值、区域坐标和两次烘焙的执行记录。"""

import unittest

from tools.review_atlas_conventions import _ao_delta, _normal_delta, _regions, _verify_calls


class AtlasConventions(unittest.TestCase):
    def test_y_complements_with_neutral_rounding(self):
        positive = bytes((128, 218, 218, 128, 128, 255))
        negative = bytes((128, 37, 218, 128, 128, 255))
        self.assertEqual(_normal_delta(positive, negative),
                         dict(green_changed=1, max_green_delta=181, max_complement_error=1))
        for modified in (positive, bytes((127,))+negative[1:], negative[:-1]+bytes((254,)), negative[:-3]):
            with self.assertRaises(RuntimeError):
                _normal_delta(positive, modified)

    def test_ao_difference(self):
        reference = bytes((0, 250, 3, 255))
        self.assertEqual(_ao_delta(reference, reference), dict(changed_vs_64=0, mae_vs_64=0, rmse_vs_64=0))
        self.assertEqual(_ao_delta(bytes((6, 242, 3, 255)), reference),
                         dict(changed_vs_64=2, mae_vs_64=3.5, rmse_vs_64=5))
        with self.assertRaises(RuntimeError):
            _ao_delta(bytes((0,)), reference)

    def test_centers_from_bottom_left(self):
        raw = bytearray(512*512*3)
        for x, y, v in ((131, 136, 2), (131, 376, 3), (380, 136, 4), (380, 376, 5)):
            for j in range(y-16, y+16):
                i = 3*((511-j)*512+x-16)
                raw[i:i+96] = bytes((v, 0, 255))*32
        for row, v in zip(_regions(raw), (2, 3, 4, 5), strict=True):
            self.assertEqual(row["sums"], [1024*v, 0, 1024*255])
            self.assertEqual(row["squares"], [1024*v*v, 0, 1024*255*255])

    def test_effective_controls_for_both_targets(self):
        first = dict(seed=0, normal_g="NEG_Y", operator_y="NEG_Y", operator_space="TANGENT")
        _verify_calls([first, first], "NEG_Y", None)
        for change in (dict(normal_g="POS_Y"), dict(operator_y="POS_Y"), dict(operator_space="OBJECT")):
            with self.assertRaises(RuntimeError):
                _verify_calls([first, {**first, **change}], "NEG_Y", None)
        sample = dict(seed=0, samples=4, adaptive=False)
        _verify_calls([sample, sample], None, 4)
        for change in (dict(seed=1), dict(samples=16), dict(adaptive=True)):
            with self.assertRaises(RuntimeError):
                _verify_calls([sample, {**sample, **change}], None, 4)
        with self.assertRaises(RuntimeError):
            _verify_calls([sample], None, 4)


if __name__ == "__main__":
    unittest.main()
