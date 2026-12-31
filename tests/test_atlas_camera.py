"""对固定相机样本做离线几何、导数和 RGB8 覆盖交叉校验。"""

from math import log2
import unittest

from tools.review_atlas_camera import SETUPS, _image, _intersection


class AtlasCamera(unittest.TestCase):
    def test_visible_pixels(self):
        for setup, expected in zip(SETUPS, (4096, 1024, 256, 4096, 4096, 3072, 5618), strict=True):
            w, h = (160, 96) if setup[3] else (128, 128)
            count = sum(_intersection(setup, x, y) is not None for y in range(h) for x in range(w))
            self.assertEqual(count, expected, setup[0])

    def test_uv_directions_and_lod(self):
        a, b, c = (_intersection(s, 64, 64) for s in SETUPS[:3])
        self.assertEqual(a["dx"], (.75/64, -.125/64))
        self.assertEqual(a["dy"], (.0625/64, .5625/64))
        self.assertGreater(a["distance"], a["depth"])
        self.assertAlmostEqual(a["axis_lod"], log2(2*(.75**2+.125**2)**.5))
        self.assertGreater(a["lod"], a["axis_lod"])
        self.assertAlmostEqual(b["lod"]-a["lod"], 1.)
        self.assertAlmostEqual(c["lod"]-b["lod"], 1.)

    def test_orthographic_control(self):
        near, far = (_intersection(s, 48, 72) for s in SETUPS[3:5])
        self.assertGreater(far["distance"], near["distance"])
        self.assertEqual(far["depth"]-near["depth"], 12)
        for key in ("uv", "dx", "dy", "lod"):
            self.assertEqual(near[key], far[key])

    def test_tilt_derivatives(self):
        step = .001
        for x, y in ((55, 38), (85, 50), (100, 61)):
            actual = _intersection(SETUPS[-1], x, y)
            for key, dx, dy in (("dx", step, 0), ("dy", 0, step)):
                right = _intersection(SETUPS[-1], x+dx, y+dy)
                left = _intersection(SETUPS[-1], x-dx, y-dy)
                for k in (0, 1):
                    slope = (right["uv"][k]-left["uv"][k])/(2*step)
                    self.assertAlmostEqual(actual[key][k], slope, places=9)

    def test_subpixel_coverage_is_separate(self):
        rgb = bytearray(160*96*3)
        for y in range(96):
            for x in range(160):
                sample = _intersection(SETUPS[-1], x, y)
                if sample:
                    u, v = sample["uv"]
                    pos = 3*((95-y)*160+x)
                    rgb[pos:pos+3] = bytes((round(u*255), round(v*255), 255))
        pos = 3*((95-89)*160+71)
        rgb[pos:pos+3] = bytes((8, 11, 16))
        stats = _image(rgb, SETUPS[-1], 160, 96)
        self.assertEqual(stats["rendered_pixels"], 5618)
        self.assertEqual(stats["partial_pixels"], 1)
        rgb[:3] = bytes((8, 11, 16))
        with self.assertRaises(RuntimeError):
            _image(rgb, SETUPS[-1], 160, 96)

    def test_plate_origin_and_mask(self):
        rgb = bytearray(128**2*3)
        for y in range(56, 72):
            for x in range(56, 72):
                u, v = _intersection(SETUPS[2], x, y)["uv"]
                offset = 3*((127-y)*128+x)
                rgb[offset:offset+3] = bytes((round(255*u), round(255*v), 255))
        self.assertEqual(_image(rgb, SETUPS[2], 128, 128)["rendered_pixels"], 256)
        rgb[offset+2] = 0
        with self.assertRaises(RuntimeError):
            _image(rgb, SETUPS[2], 128, 128)


if __name__ == "__main__":
    unittest.main()
