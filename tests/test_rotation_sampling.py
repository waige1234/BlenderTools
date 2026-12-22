"""按独立的等角运动核对补偿键、单精度时间、连续区间误差及拒绝条件。"""

from copy import deepcopy
from math import asin, atan2, cos, dist, hypot, pi, sin
from struct import pack, unpack
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._rotation_sampling import refine


def turn(degrees):
    angle = degrees*pi/360
    return cos(angle), 0, 0, sin(angle)


def f32(x):
    return unpack("f", pack("f", x))[0]


class RotationSamplingTests(unittest.TestCase):
    def reject(self, code, *args):
        with self.assertRaises(QueryError) as error:
            refine(*args)
        self.assertEqual(error.exception.code, code)

    def test_midpoint_misses_true_peak(self):
        keys, stats = refine([0, 1], [turn(0), turn(60)], .005, 0, 0)
        self.assertEqual(keys, [])

        def error(t):
            w, _, _, z = turn(60)
            return abs(2*atan2(t*z, 1-t+t*w) - t*pi/3)

        self.assertLess(error(.5), 1e-14)
        peak = max(error(i/8192) for i in range(8193))
        self.assertGreater(peak, .00466)
        self.assertLessEqual(peak, stats["before_rad"])
        self.assertAlmostEqual(peak, stats["before_rad"], places=9)
        self.assertEqual(stats["before_rad"], stats["after_rad"])

    def test_adapts_only_large_spans_and_preserves_inputs(self):
        frames = [0, 1, 2, 3, 5]
        rotations = [turn(a) for a in (0, 0, 60, 59, -1)]
        before = deepcopy((frames, rotations))
        for depth, tolerance in enumerate((.005, .001, .0001, .00002)):
            n = 2**depth
            keys, stats = refine(frames, rotations, tolerance, 2*(n-1), depth)
            self.assertEqual(stats["depth"], depth)
            self.assertLessEqual(stats["after_rad"], tolerance)
            self.assertEqual([t for t, _ in keys], [1+i/n for i in range(1, n)]
                             + [3+2*i/n for i in range(1, n)])
            for t, q in keys:
                expected = turn(60*(t-1) if t < 2 else 59-30*(t-3))
                self.assertEqual(q, tuple(map(f32, expected)))
        self.assertEqual((frames, rotations), before)

    def test_rounded_time_controls_slerp(self):
        start, end = 262144., 262145.03125
        keys, _ = refine([start, end], [turn(0), turn(60)], .001, 1, 1)
        (time, q), = keys
        self.assertEqual(time, f32((start+end)/2))
        self.assertNotEqual(time, (start+end)/2)
        self.assertEqual(q, tuple(map(f32, turn(60*(time-start)/(end-start)))))

    def test_non_axis_aligned_near_half_turn_with_unequal_norms(self):
        # 两个正交基构成单位四维圆。中间 w 过零，不能按单个分量的符号翻转。
        angle = pi/2 - 1e-5

        def reference(t):
            x, y = cos(angle*t)/2, sin(angle*t)/2
            return x-y, x+y, x+y, x-y

        a = tuple(x*1.000008 for x in reference(0))
        b = tuple(x*.999992 for x in reference(1))
        for tolerance in (.2, .01, .0001, .000001):
            keys, stats = refine([0, 1], [a, b], tolerance, 256, 12)
            rows = [(0, a), *keys, (1, b)]
            peak = 0.
            for (lo, left), (hi, right) in zip(rows, rows[1:]):
                for i in range(129):
                    f = i/128
                    q = [(1-f)*x+f*y for x, y in zip(left, right)]
                    norm = hypot(*q)
                    chord = dist([x/norm for x in q], reference(lo+f*(hi-lo)))
                    peak = max(peak, 4*asin(chord/2))
            self.assertLessEqual(peak, stats["after_rad"])
            self.assertLessEqual(stats["after_rad"], tolerance)

    def test_static_and_nearly_static(self):
        for items in ([turn(1)], [turn(1), turn(1)], [turn(0), turn(.000001)]):
            keys, stats = refine(list(range(len(items))), items, 1e-6, 0, 0)
            self.assertEqual((keys, stats["depth"]), ([], 0))
            self.assertLess(stats["after_rad"], 1e-12)

    def test_budget_depth_and_timeout(self):
        args = ([0, 1], [turn(0), turn(60)], 2e-5)
        self.reject("ROTATION_BUDGET", *args, 0, 0)
        self.reject("ROTATION_BUDGET", *args, 6, 3)
        self.reject("ROTATION_DEPTH", *args, 7, 2)
        with time_budget(1e-18):
            self.reject("TIMEOUT", *args, 7, 3)

    def test_sign_degenerate_or_non_unit(self):
        for q in (turn(180), turn(181), turn(360)):
            self.reject("ROTATION_ARC", [0, 1], [turn(0), q], .001, 4, 3)
        for q in (None, (1, 0, 0), (True, 0, 0, 0), (0,)*4, (1.0001, 0, 0, 0),
                  (0, float("nan"), 0, 0), (0, 0, 0, float("inf"))):
            self.reject("ROTATION_QUATERNION", [0], [q], .001, 4, 3)

    def test_frames_and_arguments(self):
        qs = [turn(0), turn(60)]
        for times in ([0, 0], [1, 0], [False, 1], [0, float("nan")], [0, f32(.00015)],
                      [1048573., 1048573.0625]):
            self.reject("FRAME_PRECISION", times, qs, .001, 4, 3)
        for args in ((0, 1, 1), (float("nan"), 1, 1), (.01, -1, 2), (.01, 4, True)):
            self.reject("INVALID_ARGUMENT", [0, 1], qs, *args)
        self.reject("INVALID_ARGUMENT", [], [], .001, 4, 3)
        self.reject("INVALID_ARGUMENT", [0], qs, .001, 4, 3)
