"""分量、时间与受限包络的离线检查。"""

from types import SimpleNamespace as NS
import unittest

from BlenderTools import _component_corners as comp
from BlenderTools._core import QueryError


class Components(unittest.TestCase):
    def setUp(self):
        self.axes = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]
        self.info = dict(root="R", axes=self.axes)
        self.start = NS(co=(1., 0.), handle_right=(1.0625, .25))
        self.end = NS(co=(1.25, 1.), handle_left=(1.1875, .875))

    def test_permutation_and_negative_axis(self):
        self.assertEqual(comp.mapping(self.info, "R", [self.axes[1], [-1., 0., 0.], self.axes[2]]), [1, 0, 2])

    def test_mixed_and_duplicate_basis_refused(self):
        for axes in ([self.axes[1]]*3, [[.8, .6, 0.], [-.6, .8, 0.], self.axes[2]]):
            with self.assertRaises(QueryError):
                comp.mapping(self.info, "R", axes)

    def test_bezier_midpoint_and_boundaries(self):
        pts = comp.bezier(self.start, self.end)
        self.assertAlmostEqual(comp._value(pts, 1.125), .546875)
        self.assertAlmostEqual(comp._value(pts, 1.), 0.)
        self.assertAlmostEqual(comp._value(pts, 1.25), 1.)

    def test_backward_handle_and_non_finite(self):
        for h in ((1.21875, .5), (1., .25), (1.125, float("nan"))):
            self.start.handle_right = h
            with self.assertRaises(QueryError):
                comp.bezier(self.start, self.end)

    def test_handoff_segment_bounds(self):
        meta = dict(start=0, end=2, adaptive=dict(shape=True))
        pts = comp.bezier(self.start, self.end)
        self.assertTrue(comp.valid_segments([pts], meta))
        for segments in ([pts, pts], [pts[::-1]], [pts[1:]], [[*pts[:3], [1.5, 1.]]]):
            self.assertFalse(comp.valid_segments(segments, meta))
        meta["adaptive"]["shape"] = False
        self.assertFalse(comp.valid_segments([pts], meta))

    def test_nonuniform_time(self):
        pts = [[1., .5], [1.015625, .25], [1.078125, .75], [1.25, .5]]
        x = sum(k*p[0] for k, p in zip((1, 3, 3, 1), pts))/8
        self.assertAlmostEqual(comp._value(pts, x), .5)
        self.assertGreater(abs(comp._value(pts, 1.125)-.5), .02)

    def test_three_plateaus(self):
        knots = [[2., 0.], [2.5, .5], [3., 0.]]
        ramps = [[2., 3., knots]] + [[x-.03125, x+.03125, [[x, y]]] for x, y in knots]
        (left, right, points), = comp.fuse(ramps)
        self.assertEqual((left, right), (1.96875, 3.03125))
        self.assertEqual([t for t, _ in points], sorted(set(t for t, _ in points)))
        values = dict(points)
        for x, y in knots:
            self.assertEqual(values[x-.03125], y)
            self.assertEqual(values[x+.03125], y)
        u = comp._next(2.46875, -1)
        self.assertEqual(values[u], u-2)
        self.assertEqual(comp._next(u, 1), 2.46875)

    def test_disjoint_plateau(self):
        ramps = [[2., 3., [[2., 0.], [3., 1.]]], [4., 5., [[4., 1.]]]]
        self.assertEqual(comp.fuse(ramps), ramps)

    def test_collapsed_clock_only_corrects_one_tick(self):
        ratio = 2.002000093460083
        rows = [dict(frame=comp._single(t*ratio), value=v)
                for t, v in ((14.75, 0.), (14.875, .5), (15., 1.))]
        args = (dict(holds=[14.875]), rows, {}, {14.875: 1})
        self.assertEqual(comp.shared_edges(*args, 1., ratio), [])
        (a, b, points), = comp.shared_edges(*args, 2., ratio)
        self.assertEqual(a, b)
        self.assertEqual(a, 29.7801513671875)
        self.assertTrue(.50039 < points[0][1] < .50041)

    def test_exact_anchor_in_merged_hold(self):
        a = comp.fuse([[1., 2., [[1., .125], [2., .5]]], [.9, 1.1, [[.9, .125]]]])
        values = dict(a[0][2])
        for t in (comp._next(1., -1), 1., comp._next(1., 1)):
            self.assertEqual(values[t], .125)

    def test_cap_protects_probes_and_shifted_keys(self):
        from BlenderTools._source_neighbors import _cap
        fit = NS(base=[0, 5], frames=[1., 1.99, 1.9995, 2., 2.0005, 3.],
                 probes={1., 1.99, 2., 3.}, shifts={2: 1}, score=lambda path: (1., {}))
        keys = list(range(6))
        self.assertEqual(_cap(fit, keys, 3, [2.], {0, 5}), [0, 1, 2, 3, 5])
        with self.assertRaises(QueryError):
            _cap(fit, keys, 2, [2.], {0, 5})
        fit.score = lambda path: None
        with self.assertRaises(QueryError):
            _cap(fit, keys, 3, [2.], {0, 5})

    def test_shape_keeps_received_middle(self):
        pts = comp.bezier(self.start, self.end)
        rows = [dict(frame=t, value=y) for t, y in ((2., 0.), (2.25, .546875), (2.5, 1.))]
        def plan():
            return comp.shapes([pts], rows, {}, {1.: 0, 1.25: 2}, 2., (0., 1.), .0001)
        (_, _, knots), = plan()
        self.assertEqual(dict(knots)[2.25], .546875)
        rows[1]["value"] = .55
        with self.assertRaises(QueryError):
            plan()
