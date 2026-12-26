"""按源通道声明拐点，覆盖时钟压缩、连续采样点与独立留出。"""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _clip_corners as corners
from BlenderTools._core import QueryError
from test_clip_conform import request
from test_clip_ramps import _evaluate
from tools.run_adaptive_test import hint_fixture


class CornerTests(TestCase):
    def test_reject_invalid_declarations_before_host(self):
        item = dict(bone="Tip", holds=[4.25], linear=[4.125])
        self.assertTrue(corners.valid([item, dict(item, bone=None)]))
        bad = [None, [], [item, item], [dict(item, holds=[4.125])], [dict(item, holds=[4.26])],
               [dict(item, bone=False)], [dict(item, linear=[True])], [dict(item, shape=True)],
               [dict(item, holds=[float("nan")])], [dict(item, holds=[4.5, 4.25])]]
        with patch("BlenderTools._clip_conform._host") as host:
            for value in bad:
                args = dict(request(), ramp_scale=1., corner_frames=[item] if value is None else value)
                if value is not None:
                    args.update(pulse_centers=[6.125])
                result = bt.batch([dict(tool="plan_clip_conform", args=args)])
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
            host.assert_not_called()

    def test_channel_and_range_guard(self):
        context = [(4., 4.+1/512)], {4.+i/8: i for i in range(17)}, {4.75+1/2048: 4.75+1/2048}, {}
        clock = [(5., 5.125)], {}, 0
        for name, t in (("Other", 4.25), ("Tip", 4.), ("Tip", 6.), ("Tip", 4.75),
                        ("Tip", 5.125), ("Tip", 6.25), (None, 4.25)):
            with self.assertRaises(QueryError):
                corners.prepare([dict(bone=name, holds=[t], linear=[])], context, clock, {"Tip"})

    def test_continuous_sample_and_actual_corner(self):
        rows = [dict(frame=8.+i/4, value=i/4) for i in range(5)]
        original = deepcopy(rows)
        entry = dict(holds=[4.25], linear=[4.125])
        plan = corners.local(entry, rows, {}, 2., 2., {4.125: 1, 4.25: 2})
        self.assertEqual(rows, original)
        for step in (-1/16384, 0, 1/16384):
            self.assertAlmostEqual(_evaluate(plan, 8.25+step), .25+step, places=6)
            self.assertEqual(_evaluate(plan, 8.5+step), .5)
        self.assertEqual(_evaluate(plan, 8.501), -100.)
        self.assertFalse(corners.local(None, rows, {}, 2., 1., {}))

    def test_incompatible_plateau_or_short_distance(self):
        rows = [dict(frame=4.+i/8, value=i/4) for i in range(5)]
        with self.assertRaises(QueryError):
            corners.local(dict(holds=[4.25], linear=[]), rows, {}, 1., .5, {4.25: 2})
        with self.assertRaises(QueryError):
            corners.local(dict(holds=[], linear=[4.25]), rows, {4.25015: .5}, 1., 1., {4.25: 2})

    def test_compression_preserves_breaks_and_sample_precision(self):
        points = [(1., 0.), (2., .250005), (3., .5), (4., .75), (5., 1.)]
        self.assertEqual(corners.simplify(points, {}, .001), [points[0], points[-1]])
        kept = corners.simplify(points, {2.: .250005}, .001)
        self.assertIn(points[1], kept)
        self.assertLess(len(kept), len(points))
        points[2] = (3., .4)
        self.assertIn(points[2], corners.simplify(points, {}, .001))

    def test_skip_slow_components_and_join_exact_center(self):
        rows = [dict(frame=4.+i/8, value=4.+i/8) for i in range(5)]
        entry = dict(holds=[], linear=[4.25])
        plan = corners.local(entry, rows, {}, 1., 1., {4.25: 2}, .001)
        self.assertEqual(len(plan), 2)
        self.assertEqual(_evaluate(plan, 4.25), 4.25)
        for row in rows:
            row["value"] *= .01
        self.assertFalse(corners.local(entry, rows, {}, 1., 1., {4.25: 2}, .001))

    def test_midpoint_increases_not_hidden_by_lower_peak(self):
        from tools.review_ramps import midpoint_delta
        old = {1: {"skin": 4}, 2: {"skin": 1}}
        new = {1: {"skin": 2}, 2: {"skin": 3}}
        self.assertEqual(midpoint_delta(old, new, [1, 2])["skin"],
                         dict(increased=1, max_increase=2, frame=2))
        with self.assertRaises(ValueError):
            midpoint_delta(old, new, [1, 1])

    def test_independent_points(self):
        for start in (1, 11):
            grid = hint_fixture.corner_audit(start)
            self.assertEqual(len(grid), 384)
            self.assertTrue(all(t*524288 % 2 == 1 for t in grid))
            for func in (hint_fixture.edge_audit, hint_fixture.window_audit, hint_fixture.clock_audit):
                self.assertTrue(grid.isdisjoint(func(start)))
