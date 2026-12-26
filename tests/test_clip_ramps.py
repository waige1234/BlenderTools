"""局部生成器仅在接收动作副本内保持平台并恢复斜坡。"""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _clip_ramps as ramp
from BlenderTools._core import QueryError
from test_clip_conform import request
from tools.review_ramps import sections


def _profile():
    source = 4.
    # 两个相邻短段，每段的中间有一个实际补采键。所有中点另留作保护。
    step = 1/2048
    keys = [source+i*step for i in (4, 8)]
    frames = [source+i*step for i in range(1, 9)]
    selected = frames[1::2]
    info = dict(mode="WINDOW", shifts=[], windows=[[source, 1.], [keys[0], -1.]])
    stats = dict(neighbors=info, hints=dict(keys=keys, frames=frames), local=dict(regions=[]))
    data = dict(stats=stats, stride=128, samples=[dict(frame=t) for t in selected])
    meta = dict(start=4, fps=30, fps_base=1., adaptive=data)
    return meta, dict(count=2, target_rate=60), [(t*2, 0) for t in selected]


def _evaluate(plan, t):
    value = -100.
    for a, b, blend, v in plan:
        if a <= t <= b:
            u = min(1., (t-a)/blend) if blend else 1.
            value += u*(v-value)
    return value


class RampTests(TestCase):
    def test_explicit_scale_only(self):
        self.assertIn("ramp_scale", bt.help("plan_clip_conform")["signature"])
        with patch("BlenderTools._clip_conform._host") as get:
            for scale in (True, False, 0., .25, 3., "2", float("nan"), float("inf")):
                result = bt.batch([dict(tool="plan_clip_conform", args=dict(request(), ramp_scale=scale))])
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
            get.assert_not_called()

    def test_reject_shift_or_unpaired_window(self):
        for overrides in (dict(mode="EDGE"), dict(shifts=[[4., 4.]]), dict(windows=[[4., -1.]]),
                          dict(windows=[[4., 2.]])):
            meta, grid, times = _profile()
            meta["adaptive"]["stats"]["neighbors"].update(overrides)
            with self.assertRaises(QueryError) as error:
                ramp.intervals(meta, grid, times, 1.)
            self.assertEqual(error.exception.code, "ADAPTIVE_CHANNELS")

    def test_merge_and_boundaries(self):
        context = ramp.intervals(*_profile(), 1.)
        rows = [dict(frame=8., value=0.)]
        extras = dict(zip(context[2].values(), (.4, 1., .6, 0.), strict=True))
        before = deepcopy((rows, extras))
        plan = ramp.schedule(context, rows, extras, 2., 1., .001)
        # 五个结点和三个平台。共享拐点上的常量及平台各保留一个。
        self.assertEqual(len(plan), 8)
        self.assertEqual((rows, extras), before)
        for i, v in enumerate((0., .4, 1., .6, 0.)):
            self.assertAlmostEqual(_evaluate(plan, 8+i/512), v)
        self.assertEqual(_evaluate(plan, 8-1/65536), -100.)
        self.assertEqual(_evaluate(plan, 8+1/65536), 0.)
        self.assertEqual(_evaluate(plan, 8+1/256-1/65536), 1.)
        self.assertEqual(_evaluate(plan, 8+1/256+1/65536), 1.)
        self.assertAlmostEqual(_evaluate(plan, 8+1/512-1/65536), .4*127/128)
        self.assertAlmostEqual(_evaluate(plan, 8+1/512+1/65536), .4+.6/128)

    def test_flat_channels_and_midpoint_protection(self):
        context = ramp.intervals(*_profile(), 1.)
        rows = [dict(frame=8., value=0.)]
        extras = dict.fromkeys(context[2].values(), .000001)
        self.assertEqual(ramp.schedule(context, rows, extras, 2., 1., .001), [])
        extras[min(extras)] = 1.
        for collision in (8., 8.00015, min(extras), min(extras)+.00001):
            context[3][4.] = [collision]
            with self.assertRaises(QueryError) as error:
                ramp.schedule(context, rows, extras, 2., 1., .001)
            self.assertEqual(error.exception.code, "FRAME_PRECISION")

    def test_review_partitions_are_independent_of_selection(self):
        first = 14.
        times = [first+i/32768 for i in (-1, 0, 1.625, 1.65625, 6.5, 7, 28, 56, 112, 113)]
        times += [first+.5+i/32768 for i in (2, 4, 56)]
        half, double = (sections(times, 11, scale) for scale in (.5, 2.))
        self.assertEqual(half["shape"], double["shape"])
        self.assertEqual(half["outside"], {times[0], times[9]})
        self.assertEqual(half["pose"]-double["pose"], {times[3], times[4]})
        self.assertEqual(half["plateau"] & half["pose"], set())
        with self.assertRaises(ValueError):
            sections(times+times[:1], 11, 1.)

    def test_one_segment_can_keep_native_interpolation(self):
        context = ramp.intervals(*_profile(), 1.)
        rows = [dict(frame=8., value=0.)]
        for k in list(context[2])[::2]:
            del context[2][k]
        extras = dict.fromkeys(context[2].values(), 1.)
        plan = ramp.schedule(context, rows, extras, 2., 1., .001)
        self.assertEqual(len(plan), 2)
        self.assertTrue(all(row[2] == 0 for row in plan))
        self.assertEqual(_evaluate(plan, 8+1/512), -100.)
