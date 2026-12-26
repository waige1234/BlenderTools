"""独立核对浮点时钟的缺口、重合、平台宽度与整数帧裁剪。"""

from unittest import TestCase
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _pulse_clock as clk
from BlenderTools._core import QueryError
from test_clip_conform import request
from test_clip_ramps import _evaluate
from tools.run_adaptive_test import hint_fixture


class ClockTests(TestCase):
    def test_arguments(self):
        with patch("BlenderTools._clip_conform._host") as host:
            for args in ({"integer_preview": True}, {"integer_preview": 1}, {"pulse_centers": [6.125]},
                         *[dict(ramp_scale=1., pulse_centers=c) for c in
                           ([], True, [True], [6.126], [6.125, 6.25], [7., 6.], [float("inf")], [1, 2, 3, 4, 5])]):
                result = bt.batch([dict(tool="plan_clip_conform", args=dict(request(), **args))])
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
            host.assert_not_called()
        self.assertTrue(clk.valid([6.125, 16.125]))

    def test_projection_uses_representable_scene_frames(self):
        a, b = 14., 14+56/32768
        ratio = 2.002000093460083
        knots, collisions = clk._breaks(a, b, ratio)
        self.assertEqual(collisions, 1)
        self.assertEqual(clk._breaks(a, b, 1.), ([], 0))
        grid = {}
        for j in range(1793):
            t = a+j/1048576
            grid.setdefault(clk.project(t, ratio), []).append(t)
        points = [(clk.project(a, ratio), a), *knots, (clk.project(b, ratio), b)]
        for (x, t), (y, u) in zip(points, points[1:]):
            for i, times in grid.items():
                if x <= i <= y:
                    self.assertAlmostEqual(t+(u-t)*(i-x)/(y-x), sum(times)/len(times), places=11)
        with self.assertRaises(QueryError):
            clk._breaks(1., 1.00390625, 2.)

    def test_clock_requires_constant_source_spacing(self):
        for a, b in ((0., 1/2048), (4-1/2048, 4+1/2048)):
            with self.assertRaises(QueryError) as caught:
                clk._breaks(a, b, 1.)
            self.assertEqual(caught.exception.code, "FRAME_PRECISION")
        self.assertEqual(clk._breaks(4-1/2048, 4., 1.), ([], 0))

    def test_reject_plateau_at_protected_midpoint(self):
        ranges = [(4., 4.+1/512)]
        context = ranges, {4.: 0}, {4.+1/512: 4.+1/512}, {4.: [4.+1/16384]}
        with self.assertRaises(QueryError) as caught:
            clk.schedule(context, ([], {4.: []}, 0), [dict(frame=4., value=0.)],
                         {4.+1/512: 1.}, 1., 1., .001)
        self.assertEqual(caught.exception.code, "FRAME_PRECISION")

    def test_integer_preview_equivalence(self):
        rows = [(1.1, 1.9, .8, 3.), (1.9, 2., 0., 4.), (2., 3.5, 1., 5.), (3.1, 3.6, 0., 7.)]
        preview = clk.integer_spans(rows)
        self.assertEqual(preview, rows[1:3])
        self.assertEqual([_evaluate(preview, t) for t in range(5)], [_evaluate(rows, t) for t in range(5)])
        self.assertNotEqual(_evaluate(preview, 1.5), _evaluate(rows, 1.5))

    def test_wide_peak_and_slow_channel(self):
        context = [], {6.: 0, 6.125: 1, 6.25: 2}, {6.0625: 6.0625, 6.1875: 6.1875}, {}
        clock = clk.prepare(context, [6.125], 1.)
        rows = [dict(frame=t, value=y) for t, y in ((6., 0.), (6.125, 1.), (6.25, 0.))]
        extras = {6.0625: .5, 6.1875: .5}
        plan = clk.schedule(context, clock, rows, extras, 1., 2., .001)
        for t in (6., 6.125, 6.25):
            for sign in (-1, 1):
                self.assertEqual(_evaluate(plan, t+sign/8192), float(t == 6.125))
        self.assertAlmostEqual(_evaluate(plan, 6.0625-1/32768), .5-8/32768)
        for r in rows:
            r["value"] *= .01
        self.assertFalse(clk.schedule(context, clock, rows, {k: .005 for k in extras}, 1., 2., .001))
        for invalid in ([5.875], [7.125]):
            with self.assertRaises(QueryError):
                clk.prepare(context, invalid, 1.)

    def test_independent_grid_and_collision_rejection(self):
        for start in (1, 11):
            grid = hint_fixture.clock_audit(start)
            self.assertEqual(len(grid), 384)
            self.assertTrue(all(t*524288 % 2 == 1 for t in grid))
            self.assertTrue(grid.isdisjoint(hint_fixture.window_audit(start)))
        with self.assertRaises(QueryError):
            clk._breaks(14., 14.+56/32768, .7)
