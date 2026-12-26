"""用手工可解的曲段检查控制点生成，避免依赖宿主的验收网格。"""

from math import cos, hypot, sin
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from BlenderTools._component_corners import _next
from BlenderTools._core import QueryError
from BlenderTools._curve_refinement import quaternion_channels, refine, rotation, uniform_xyz
from BlenderTools._envelope_ranges import _bits, _plateau, combine, schedule


class RotationTests(TestCase):
    def setUp(self):
        self.parts = [dict(index=i, keys=[[1., 0], [2., 0]], values=list(pair))
                      for i, pair in enumerate(((2., 1.), (0., 1.), (0., 0.), (0., 0.)))]
        self.axes = [[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]]

    def test_full_quaternion(self):
        self.assertTrue(quaternion_channels(self.parts[::-1]))
        self.assertFalse(quaternion_channels(self.parts[:-1]))
        self.assertFalse(quaternion_channels(self.parts[:3]+[self.parts[0]]))
        self.parts[3]["keys"][0][0] = 1.125
        self.assertFalse(quaternion_channels(self.parts))

    def test_sign_flip(self):
        self.parts[0]["values"][1] = -1.
        self.assertFalse(quaternion_channels(self.parts))

    def test_zero_norm(self):
        self.parts[0]["values"] = [0., 0.]
        self.assertFalse(quaternion_channels(self.parts))
        self.parts[1]["values"] = [0., 0.]
        with self.assertRaises(QueryError):
            rotation(self.parts, 1.5, 2., self.axes)

    def test_normalize_after_component_interpolation(self):
        result = rotation(self.parts[::-1], 1.5, 2., self.axes)
        self.assertAlmostEqual(hypot(*result), 1.)
        self.assertAlmostEqual(result[2]/result[0], 1/3)
        self.assertEqual([result[1], result[3]], [0., 0.])

    def test_uniform_filter(self):
        seg = [[1., 0.], [1+1/24, .001], [1+2/24, .002], [1.125, .003]]
        parts = [dict(bezier=[seg])]
        self.assertTrue(uniform_xyz(parts, 1., 1.125))
        seg[1][1] = .0015
        self.assertFalse(uniform_xyz(parts, 1., 1.125))
        seg[1] = [1.01, .001]
        self.assertFalse(uniform_xyz(parts, 1., 1.125))
        self.assertTrue(uniform_xyz(parts, 1.125, 2.))

    def test_antisymmetric_bend(self):
        out = []
        refine(1., 1.125, 2., lambda t: [1., 0., 0., 0.], out.append)
        self.assertEqual(out, [])

        def value(t):
            x = (t-1)*8
            a = .0004*x*(x-.5)*(x-1)
            return [cos(a), sin(a), 0., 0.]

        refine(1., 1.125, 2., value, out.append)
        self.assertTrue(1 < len(out) <= 63)
        self.assertTrue(all(1. < t < 1.125 for t in out))
        self.assertEqual(len(out), len(set(out)))

    def test_curvature_limit(self):
        def bend(t):
            a = (8*(t-1))**2
            return [cos(a), sin(a), 0., 0.]
        out = []
        with self.assertRaises(QueryError):
            refine(1., 1.125, 2., bend, out.append)
        self.assertLessEqual(len(out), 63)


class PlanTests(TestCase):
    def test_plain_plan_still_collects_insertions(self):
        # 包络分支不能遮蔽所有档位共用的补采列表。
        from BlenderTools import _source_conform as plan

        root = "Root"
        rows = {("location", i): [dict(interpolation="LINEAR")]*2 for i in range(3)}
        additions = {}
        rig = SimpleNamespace(users_scene=[SimpleNamespace(unit_settings=SimpleNamespace(scale_length=1.))])
        axes = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]
        point = dict(root=[.3, .5, .7], rotations={})
        meta = dict(start=1., fps=30, fps_base=1., shape_animated=False,
                    adaptive=dict(root=root, samples=[point], shape=False))
        with (patch.object(plan, "_times", return_value=[(1.5, 0)]),
              patch.object(plan, "_slot", return_value=(1, rows, additions)),
              patch.object(plan, "_channels", return_value=({root: object()}, {root: "location"})),
              patch.object(plan, "_rest", return_value=(axes, 1., [0., 0., 0.])),
              patch.object(plan, "review", return_value={})):
            result = plan.source_plan(rig, None, meta, dict(count=2, target_rate=30), {})
        self.assertEqual(result["scalar_keys"], 3)
        self.assertEqual(len(additions), 3)


class EnvelopeTests(TestCase):
    def test_binary_partition(self):
        a, b = 1., 1.+13*2**-23
        points = [a, *_plateau(a, b, .5), b]
        self.assertEqual([_bits(y)-_bits(x) for x, y in zip(points, points[1:])], [8, 4, 1])
        self.assertIsNone(_plateau(a, b, _next(.5, 1)))
        self.assertIsNone(_plateau(1., 2., .5))

    def test_gap_preserves_input(self):
        a = [1., 1.25, [[1., 4.], [1.25, 5.]]]
        b = [1.5, 2., [[1.5, 6.], [2., 7.]]]
        merged, = combine([b, a])
        self.assertEqual(merged[:2], [1., 2.])
        self.assertEqual(merged[2][2:4], [[_next(1.25, 1), 0., 1.], [_next(1.5, -1), 0., 1.]])
        self.assertEqual(len(a[2]), 2)

    def test_keep_motion_ranges_short(self):
        dynamic = [1., 1.125, [[1., 4.], [1.125, 5.]]]
        data = [dynamic, [1.25, 1.375, [[1.25, 0.]]], [1.5, 1.625, [[1.5, 0.]]]]
        result = schedule(data, shape=False)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0], dynamic)
        self.assertEqual(len(schedule(data, shape=True)), 1)

    def test_overlap_preserves_layer_order(self):
        data = [[1., 1.25, [[1., 1.]]], [1., 2., [[1., 4.], [2., 5.]]],
                [1.75, 2., [[1.75, 3.]]]]
        self.assertEqual(schedule(data, shape=False), data)

    def test_unsafe_ranges(self):
        a = [1., 1.25, [[1., 4.], [1.25, 5.]]]
        self.assertEqual(len(combine([a, [3., 4., [[3., 6.], [4., 7.]]]])), 2)
        self.assertEqual(combine([a, a]), [a, a])
        self.assertEqual(combine([]), [])

    def test_single_tick_wins(self):
        spans = [[1., 2., [[1., 4.]]], [2., 2., [[2., 5.]]]]
        left, right = combine(spans)
        self.assertEqual(left[1], _next(2., -1))
        self.assertEqual(right, [2., 2., [[2., 5., 5.]]])
        self.assertEqual(spans[0][1], 2.)

    def test_odd_terminal_hold(self):
        v = _next(.5, 1)
        row, = combine([[1., 1.5, [[1., 0.], [1.25, v], [1.5, v]]]])
        self.assertEqual(row, [1., 1.5, [[1., 0., 0.], [1.25, v, v]]])
