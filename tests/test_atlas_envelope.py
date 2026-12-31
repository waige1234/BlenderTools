"""独立枚举像素、子像素位置和两层 BOX，检查保守半径与紧性。"""

from fractions import Fraction
from functools import lru_cache
from math import ceil, floor, nextafter
import unittest

from BlenderTools._atlas_envelope import _weight, bound


@lru_cache(maxsize=512)
def _samples(n, level, nearest, p, continuous):
    """从实际零一信号逐级平均，再对不同位置查表，不使用库内相位或权重公式。"""
    values = set()
    for i in range(n):
        signal = [int(abs(x-i) <= p) for x in range(n)]
        layers = [signal]
        for _ in range(ceil(level)):
            if len(signal) > 1:
                signal = [(a+b)/2 for a, b in zip(signal[::2], signal[1::2])]
            layers.append(signal)
        if nearest:
            # 两边界取格内极限，故和中心一致。
            offsets = (.125, .5, .875) if continuous else (.5,)
        else:
            offsets = (0, .25, .5, .75, 1) if continuous else (.5,)
        for t in offsets:
            pair = []
            for k in (floor(level), ceil(level)):
                samples = layers[k]
                x = (i+t)/min(n, 2**k)
                if nearest:
                    pair.append(samples[floor(x)])
                else:
                    pos = min(len(samples)-1, max(0, x-.5))
                    a, b = samples[floor(pos)], samples[ceil(pos)]
                    pair.append(a+(b-a)*(pos-floor(pos)))
            values.add(tuple(pair))
    return values


def _reference(size, level, mode, p, continuous):
    axes = [_samples(n, level, mode == "NEAREST", p, continuous) for n in size]
    # 本组层级和位置均是小分母二进制分数，在双精度中可精确表示。
    blend = level-floor(level)
    return max(1-((1-blend)*a*c+blend*b*d) for a, b in axes[0] for c, d in axes[1])


class AtlasEnvelopeTests(unittest.TestCase):
    def test_exhaustive_stencils(self):
        for size, last in (((1, 1), 0), ((3, 5), 0), ((6, 4), 1), ((8, 12), 2),
                           ((1, 8), 3), ((4, 8), 3), ((16, 24), 3), ((32, 8), 5)):
            for step in range(4*last+1):
                level = step/4
                modes = ("TRILINEAR",) if step % 4 else ("NEAREST", "BILINEAR", "TRILINEAR")
                for mode in modes:
                    for continuous in (False, True):
                        previous = 256
                        for p in range(max(size)):
                            expected = _reference(size, level, mode, p, continuous)
                            num, den = _weight(size, level, mode, p, continuous)
                            self.assertEqual(num/den, expected, (size, level, mode, p, continuous))
                            threshold = ceil(255*expected)
                            if threshold < previous:
                                row = bound(size, level, mode, threshold, continuous)
                                self.assertEqual(row["margin_px"], p)
                                self.assertEqual(row["max_weight"], expected)
                                self.assertEqual(row["error_bound"], threshold)
                                self.assertEqual(row["previous_error_bound"], previous if p else None)
                            previous = threshold
                            if not threshold:
                                break
                        self.assertEqual(previous, 0)

    def test_all_tolerances_share_the_same_phase(self):
        # 2.5 层，分别取两层最差位置会放大上界。连续模式和中心模式不能混用。
        for continuous, errors in (
            (False, [252, 230, 188, 126, 87, 66, 42, 20, 12, 6, 2, 0]),
            (True, [253, 233, 193, 133, 96, 68, 44, 23, 16, 8, 4, 0]),
        ):
            for tolerance in range(256):
                p = next(i for i, value in enumerate(errors) if value <= tolerance)
                row = bound((2048, 2048), 2.5, "TRILINEAR", tolerance, continuous)
                self.assertEqual((row["margin_px"], row["tested_margin_px"], row["error_bound"]),
                                 (p, p, errors[p]))
                self.assertEqual(row["previous_margin_px"], p-1 if p else None)
                if p:
                    self.assertGreater(row["previous_error_bound"], tolerance)
                    self.assertGreater(row["previous_max_weight"], row["max_weight"])
                else:
                    self.assertIsNone(row["previous_max_weight"])

    def test_rounding_and_collapsed_axes(self):
        for level, radius in ((0, 0), (nextafter(0., 1.), 2), (2, 5), (nextafter(2., 3.), 11)):
            row = bound((128, 128), level, "TRILINEAR", 0, False)
            self.assertEqual(row["margin_px"], radius)
            if radius:
                self.assertGreater(row["previous_max_weight"], 0)
                self.assertGreater(row["previous_error_bound"], 0)
        for level in (.1, .9, 1.2, 2.3, 3.9999999999999996):
            row = bound((512, 1), level, "TRILINEAR", 30, True)
            num, den = _weight((512, 1), level, "TRILINEAR", row["margin_px"], True)
            self.assertGreaterEqual(Fraction(row["max_weight"]), Fraction(num, den))
            self.assertEqual(row["error_bound"], ceil(Fraction(255*num, den)))

    def test_high_lod_and_budget(self):
        for mode in ("NEAREST", "BILINEAR", "TRILINEAR"):
            row = bound([2**22, 1], 22, mode, 254, True)
            self.assertIsNone(row["margin_px"])
            self.assertEqual(row["tested_margin_px"], 64)
            self.assertEqual(row["error_bound"], 255)
            self.assertEqual(row["max_weight"], 1-65/2**22)
            self.assertEqual(bound([2**22, 1], 22, mode, 255, True)["margin_px"], 0)
        self.assertEqual(bound([8, 2], 3, "BILINEAR", 0, True)["margin_px"], 7)
        self.assertEqual(bound([1024, 1], 6, "NEAREST", 0, True)["margin_px"], 63)
