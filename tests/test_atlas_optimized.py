"""双低模排布、实际面角覆盖和边距供体的离线交叉核验。"""

from hashlib import sha256
from math import ceil
import unittest

from BlenderTools._atlas_margin import donors
from BlenderTools._uv_pack_layout import _PAD, _place
from tools.review_atlas_optimized import _MARGINS, _bounds, _optimization, _read_pixels


def placement(p):
    boxes = {(1, 0): (0, 0, 69/128, 1), (2, 0): (0, 0, 59/128, 1)}
    edge, gap = (p/128+_PAD,)*2, (2*p/128+_PAD,)*2
    _, baseline = _place(boxes, set(), edge, gap, [10000])
    details = {}
    result, scale = _place(boxes, set(), edge, gap, [10000], details)
    triangles = []
    for key in sorted(boxes):
        a, b, c, d = [128*v for v in result[key]]
        triangles.append([[(a, b), (c, b), (c, d)], [(a, b), (c, d), (a, d)]])
    return triangles, scale, baseline, details


class OptimizedAtlas(unittest.TestCase):
    def test_scales_and_evidence(self):
        for p in _MARGINS:
            groups, scale, baseline, details = placement(p)
            options = dict(levels=[2.5], max_error=8) if p == 9 else dict(margin_px=p)
            row = dict(baseline_scale=baseline, scale=scale, optimization=details,
                       pack_args=dict(options, optimize=True))
            _optimization(row, p)
            self.assertGreater(scale, baseline)
            self.assertAlmostEqual(scale, 1-4*p/128, delta=.0001)
            _bounds(groups, p, scale)
            with self.assertRaises(RuntimeError):
                _optimization(dict(row, baseline_scale=scale), p)
            with self.assertRaises(RuntimeError):
                _optimization(dict(row, pack_args={}), p)
            with self.assertRaises(RuntimeError):
                _bounds([groups[1], groups[0]], p, scale)
            with self.assertRaises(RuntimeError):
                _bounds([groups[0], groups[1][:1]], p, scale)

    def test_collision_free_coverage_and_padding(self):
        for p in _MARGINS:
            groups, scale, _, _ = placement(p)
            bounds = _bounds(groups, p, scale)
            owners = bytearray(128*128)
            for index, box in enumerate(bounds, 1):
                left, bottom, right, top = [ceil(v-.5) for v in box]
                for y in range(bottom, top):
                    owners[y*128+left:y*128+right] = bytes([index])*(right-left)
            self.assertEqual(sum(1 for v in owners if v), (128-4*p)**2)
            seeds = donors(owners, 128, 128, p)
            pixels = bytearray(len(owners)*3)
            core = sha256()
            for i, seed in enumerate(seeds):
                if seed < 0:
                    continue
                x, y = i%128, i//128
                pos = 3*((127-y)*128+x)
                color = bytes([(seed*13+seed//128)%255])*3
                pixels[pos:pos+3] = color
                if owners[i]:
                    core.update(color)
            profile = dict(core_sha256=core.hexdigest())
            count = _read_pixels(pixels, owners, bounds, p, "AO", profile)
            self.assertEqual(count, sum(seed >= 0 and not owners[i] for i, seed in enumerate(seeds)))
            # 首行第一列属于左侧矩形的扩边角。单像素错写必须被独立复核发现。
            pixels[3*127*128] ^= 1
            with self.assertRaises(RuntimeError):
                _read_pixels(pixels, owners, bounds, p, "AO", profile)
