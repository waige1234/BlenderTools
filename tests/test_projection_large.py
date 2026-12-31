"""投射大图复核器的小尺寸反例，不启动 Blender。"""

from base64 import b64encode
from hashlib import sha256
import unittest
import zlib

from tools.review_projection_large import _coverage, _pixels, _regions


class ProjectionReviewTests(unittest.TestCase):
    def test_member_identity(self):
        row = bytes(16)+bytes([1])*7+bytes(18)+bytes([2])*7+bytes(16)
        owners = bytes(1024)+row*32+bytes(1024)

        def profile(data):
            return dict(version=1, size=[64, 64], margin_px=8, coverage_sha256=sha256(data).hexdigest(),
                        coverage=b64encode(zlib.compress(data)).decode("ascii"), core_sha256="", png_sha256="")

        _coverage(64, profile(owners))
        with self.assertRaises(RuntimeError):
            _coverage(64, profile(owners[::-1]))

    def test_core_margin_background(self):
        left, right = bytes([255])*3, bytes([127])*3
        line = bytes(24)+left*23+bytes(6)+right*23+bytes(24)
        raw = bytes(8*64*3)+line*48+bytes(8*64*3)
        profile = dict(core_sha256=sha256((left*7+right*7)*32).hexdigest())
        self.assertEqual(_pixels(raw, 64, "AO", profile), 2*(23*48-7*32))
        for x in (0, 8, 16, 31, 32, 40, 41, 55):
            changed = bytearray(raw)
            changed[(x+32*64)*3] ^= 1
            with self.subTest(x=x), self.assertRaises(RuntimeError):
                _pixels(changed, 64, "AO", profile)

    def test_slopes_and_occlusion(self):
        def strips(a, b, c, d):
            return b"".join(bytes(color)*64 for color in (a, b, c, d))*256

        up, left, right = (128, 128, 255), (218, 128, 218), (37, 128, 218)
        _regions(strips(up, left, right, up), 256, "NORMAL")
        with self.assertRaises(RuntimeError):
            _regions(strips(up, right, left, up), 256, "NORMAL")
        bright, dark = (255,)*3, (190,)*3
        _regions(strips(bright, dark, dark, bright), 256, "AO")
        with self.assertRaises(RuntimeError):
            _regions(strips(bright, dark, bright, bright), 256, "AO")
