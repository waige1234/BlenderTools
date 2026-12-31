"""遮罩裁切的子像素覆盖与离线复核。"""

import unittest
from unittest.mock import patch

from tools import review_atlas_coverage as coverage


class CoverageReview(unittest.TestCase):
    def test_threshold_per_sample(self):
        # 均值等于阈值，但只有两个子点能透光。中心恰等于阈值，也应透光。
        with patch.object(coverage, "_alpha", side_effect=[.5, 0., 1., 0., 1.]) as alpha:
            self.assertEqual(coverage._weights(1, 0., 1., 1)[64, 64], 1.)
            self.assertEqual(coverage._weights(1, 0., 1., 2)[64, 64], .5)
            coords = [call.args[:2] for call in alpha.call_args_list]
            self.assertEqual(coords, [(0., 0.), (-.25, -.25), (.25, -.25), (-.25, .25), (.25, .25)])

    def test_real_pattern(self):
        lod = coverage._lod(48, "TRILINEAR")
        centers = coverage._weights(48, lod, .7, 1)
        dense = coverage._weights(48, lod, .7, 4)
        self.assertEqual(sum(centers.values()), 1742.)
        self.assertEqual(sum(dense.values()), 1741.3125)
        self.assertEqual((centers[66, 78], dense[66, 78]), (0., 11/16))

    def test_gray_and_bounds(self):
        data = bytearray(128*128*3)
        data[0] = 1
        with self.assertRaisesRegex(RuntimeError, "色偏"):
            coverage._square(data, 32)
        data[1:3] = bytes([1, 1])
        with self.assertRaisesRegex(RuntimeError, "之外"):
            coverage._square(data, 32)
        data[:3] = bytes(3)
        self.assertEqual(len(coverage._square(data, 32)), 1024)

    def test_disagreements_and_threshold(self):
        image = {(1, 0): 128, (0, 0): 127, (0, 1): 128}
        weights = {(1, 0): .25, (0, 0): .5, (0, 1): .5}
        centers = dict.fromkeys(image, 0.)
        result = coverage._compare(image, weights, centers)
        self.assertEqual(result["missed"], 1)
        self.assertEqual(result["false_positives"], 1)
        self.assertEqual(result["effective"], 1.25)
        self.assertEqual(result["changes"], 3)
        self.assertEqual(result["worst"]["pixel"], [1, 0])
        self.assertEqual(result["max_gap"], 128-255/4)


if __name__ == "__main__":
    unittest.main()
