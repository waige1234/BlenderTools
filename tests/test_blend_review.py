"""解析遮罩、缩小层级和实际灰度成图复核的离线对照。"""

from math import floor, log2
import unittest

from tools import review_atlas_blend as review


class BlendReview(unittest.TestCase):
    def test_box_reference(self):
        for level in range(1, 4):
            for x, y in ((-1, -2), (0, 0), (3, 7), (12, 13), (16, 31)):
                n = 2**level
                total = sum(review._layer(n*x+i, n*y+j, 0) for i in range(n) for j in range(n))
                self.assertEqual(review._layer(x, y, level), total/(n*n))

    def test_periodic_taps(self):
        for level in range(4):
            self.assertEqual(review._sample(0., 0., level), .5)
            a = review._sample(-.125, 1.375, level)
            self.assertEqual(a, review._sample(.875, .375, level))

    def test_mapped_texel_ratio(self):
        for side, rounded in ((64, 1), (48, 2), (32, 2)):
            self.assertEqual(review._lod(side, "BASE"), 0.)
            self.assertEqual(review._lod(side, "NEAREST_MIP"), rounded)
            self.assertEqual(review._lod(side, "TRILINEAR"), log2(160/side))

    def test_interpolation(self):
        lod = review._lod(48, "TRILINEAR")
        u = review._alpha(13, 7, 48, floor(lod))
        v = review._alpha(13, 7, 48, floor(lod)+1)
        self.assertNotAlmostEqual(u, v)
        self.assertAlmostEqual(review._alpha(13, 7, 48, lod), u+(v-u)*(lod-floor(lod)))

    def test_multi_plane_weight(self):
        blank = bytes(128*128*3)
        one, a = review._image(blank, ("one", 48, "TRILINEAR", .7, "BLEND"))
        stack, b = review._image(blank, ("stack", 48, "TRILINEAR", .7, "BLEND"))
        self.assertEqual(one["visible"], stack["partial"])
        self.assertAlmostEqual(stack["effective"], .625*one["effective"])
        self.assertEqual(b[51, 56], .625*a[51, 56])

    def test_hard_edge_and_corruption(self):
        spec = ("clip", 48, "TRILINEAR", .7, "CLIP")
        pixels = bytearray(128*128*3)
        stats, weights = review._image(pixels, spec)
        self.assertEqual(stats["disputed"], stats["visible"])
        self.assertGreater(stats["threshold_pixels"], 0)
        self.assertEqual(set(weights.values()), {0., 1.})
        for (x, y), v in weights.items():
            i = 3*(y*128+x)
            pixels[i:i+3] = bytes([int(255*v)])*3
        stats, _ = review._image(pixels, spec)
        self.assertEqual(stats["max_gap"], 0.)
        self.assertEqual(stats["disputed"], 0)
        pixels[0:3] = b"\1"*3
        with self.assertRaisesRegex(RuntimeError, "目标区域之外"):
            review._image(pixels, spec)
        pixels[0] = 0
        with self.assertRaisesRegex(RuntimeError, "色偏"):
            review._image(pixels, spec)


if __name__ == "__main__":
    unittest.main()
