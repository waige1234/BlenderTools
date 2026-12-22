"""纯数值验证局部探测、全片预算和独立残差的时间对应。"""

from copy import deepcopy
from math import atan2, cos, pi, sin
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._source_local import regions, select
from BlenderTools._source_refine import refine
from test_source_refine import options, reference, sample


def track(strides, motion=sample):
    times = [16*(n+i/s) for n, s in enumerate(strides) for i in range(s)] + [16*len(strides)]
    return [motion(t) for t in times], [motion((a+b)/2) for a, b in zip(times, times[1:])]


class SourceLocalTests(unittest.TestCase):
    def reject(self, code, action, *args):
        with self.assertRaises(QueryError) as error:
            action(reference(), *args)
        self.assertEqual(error.exception.code, code)

    def test_rules_with_multiple_profiles_and_no_crossing_grid_key(self):
        # 以原采样时刻为界的分段直线有速度跳变，分段内部没有曲率。
        coarse = [sample(i, x=abs(i-16)/8) for i in range(49)]
        self.assertEqual(regions(reference(), coarse, [options(position_m=1e-5)]), [])
        # 首个区间只有形态脉冲，另一个区间的扭转不改变骨尾。
        rows = [sample(i, shape=.25*(i == 1), angle=pi/3*(i == 47), twist=True) for i in range(49)]
        self.assertEqual(regions(reference(), rows, [options(shape=.5)]), [])
        self.assertEqual(regions(reference(), rows, [options(shape=.49), options(angle_rad=.1)]), [0, 2])
        self.assertEqual(regions(reference(), rows, [options(skin_m=1.)]), [2])
        self.assertEqual(regions(reference(), rows, [options(position_m=1e-5)]), [])

    def test_mixed_grid_counts_and_shared_budget(self):
        strides = [16, 32, 32, 128, 16]
        rows, held = track(strides, lambda t: sample(t, x=min(t % 16, 16-t % 16)/8))
        original = deepcopy((rows, held))
        limits = options(position_m=.001, max_keys=5)
        keys, stats = select(reference(), rows, held, strides, limits)
        self.assertEqual(keys, [8, 32, 64, 144, 216])
        self.assertEqual(stats["triggers"]["position_m"], stats["inserted"])
        self.assertEqual((stats["baseline"], stats["probes"], stats["inserted"]), (6, 225, 5))
        self.assertEqual(stats["before"]["position_m"], 1.)
        self.assertEqual(stats["after"]["position_m"], 0.)
        review = stats["independent"]
        self.assertTrue(review["within"])
        self.assertEqual(review["count"], 224)
        self.assertEqual(max(review["peak"].values()), 0.)
        self.assertEqual(set(review["frames"].values()), {held[0]["frame"]})
        self.reject("SOURCE_BUDGET", select, rows, held, strides, dict(limits, max_keys=4))
        self.assertEqual(original, (rows, held))

    def test_holdout_is_never_used_to_pick_keys(self):
        strides = [16, 64, 16]
        rows, held = track(strides)
        limits = options(position_m=.01, max_keys=0)
        keys, stats = select(reference(), rows, held, strides, limits)
        self.assertTrue(stats.pop("independent")["within"])
        held[79] = sample(31.875, x=.3)
        after_keys, after_stats = select(reference(), rows, held, strides, limits)
        independent = after_stats.pop("independent")
        self.assertFalse(independent["within"])
        self.assertAlmostEqual(independent["peak"]["position_m"], .3)
        self.assertEqual(independent["frames"]["position_m"], held[79]["frame"])
        self.assertEqual((keys, stats), (after_keys, after_stats))

    def test_interpolation_uses_final_bracketing_keys_and_full_rotation(self):
        # 角速度恒定，四元数分量插值的误差在四分点附近出现。
        angle = pi/2
        rows, held = track([16], lambda t: sample(t, angle=angle*t/16, twist=True))
        limits = options(angle_rad=.001)
        expected_keys, expected_stats = refine(reference(), rows, 16, limits)
        keys, stats = select(reference(), rows, held, [16], limits)
        review = stats.pop("independent")
        self.assertEqual((keys, stats), (expected_keys, expected_stats))
        self.assertTrue(keys)
        bounds = [0, *keys, 16]
        errors = []
        for lo, hi in zip(bounds, bounds[1:]):
            half = angle*(hi-lo)/32
            for i in range(lo, hi):
                t = (i+.5-lo)/(hi-lo)
                errors.append(abs(2*atan2(t*sin(half), 1-t+t*cos(half))-2*t*half))
        self.assertAlmostEqual(max(errors), review["peak"]["angle_rad"])
        self.assertGreater(review["peak"]["skin_m"], 0.)
        self.assertEqual(review["peak"]["position_m"], 0.)

    def test_residual_decreases_in_dense_curved_interval(self):
        def curved(t):
            return sample(t, shape=(max(0, min(1, (t-16)/16)))**2)

        limits = options(shape=.0001)
        coarse, check = track([16, 16], curved)
        self.assertEqual(regions(reference(), coarse, [limits]), [1])
        prior, original = select(reference(), coarse, check, [16, 16], limits)
        rows, held = track([16, 64], curved)
        keys, stats = select(reference(), rows, held, [16, 64], limits)
        self.assertGreater(len(keys), len(prior))
        self.assertFalse(original["independent"]["within"])
        self.assertTrue(stats["independent"]["within"])
        self.assertAlmostEqual(stats["independent"]["peak"]["shape"], 1/(4*64**2))

    def test_fixed_margin_only_on_dense_selection(self):
        # 同样的脉冲低于原容限且略高于 7/8 容限，只有加密区间需要保留中点。
        limits = options(shape=1., max_keys=1)
        rows, held = track([16, 32], lambda t: sample(t, shape=.9375*min(t % 16, 16-t % 16)/8))
        held[31] = sample(23.75, shape=0.)
        keys, stats = select(reference(), rows, held, [16, 32], limits)
        self.assertEqual(keys, [32])
        self.assertEqual(stats["after"]["shape"], .9375)
        self.assertGreater(stats["independent"]["peak"]["shape"], .875)
        self.assertTrue(stats["independent"]["within"])
        self.reject("SOURCE_BUDGET", select, rows, held, [16, 32], dict(limits, max_keys=0))

    def test_rejects_invalid_grid_or_independent_rows(self):
        rows, held = track([16])
        for bad in ([], [32], [16.], [True], [8, 8]):
            self.reject("INVALID_ARGUMENT", select, rows, held, bad, options())
        for bad in (held[:-1], held+[held[-1]]):
            self.reject("INVALID_ARGUMENT", select, rows, bad, [16], options())
        self.reject("FRAME_PRECISION", select, rows, rows[:-1], [16], options())
        self.reject("FRAME_PRECISION", select, rows, held[::-1], [16], options())
        self.reject("FRAME_PRECISION", regions, rows[::-1], [options()])
        self.reject("INVALID_ARGUMENT", regions, rows, [])
        self.reject("INVALID_ARGUMENT", regions, rows, [options(skin_m=float("nan"))])
        self.reject("INVALID_ARGUMENT", select, rows, held, [16], options(max_keys=False))
        held[0]["vertices"][0][1] += .2
        self.reject("SOURCE_MODEL", select, rows, held, [16], options())
        with time_budget(1e-15):
            self.reject("TIMEOUT", regions, rows, [options()])
            self.reject("TIMEOUT", select, rows, held, [16], options())
