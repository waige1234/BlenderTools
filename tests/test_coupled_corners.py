"""不依赖宿主的 XYZ 联合求值、手柄、换基与包络边界。"""

from copy import deepcopy
from math import cos, sin, pi
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from BlenderTools import _coupled_corners as cc
from BlenderTools._core import QueryError
from BlenderTools._keyframe_values import _single

AXES = [[1., 0., 0.], [0., 1., 0.], [0., 0., 1.]]
MIX = [[.8, 0., .6], [0., 1., 0.], [-.6, 0., .8]]
META = dict(start=1, end=9)


def sample():
    curve = dict(bone="Tip", index=0, keys=[[t, t] for t in (1., 4., 4.125, 9.)],
                 values=[0., 0., .02, 0.], bezier=[[[4., 0.], [4.04, .01], [4.085, .02], [4.125, .02]]])
    info = dict(root="Root", separated=[dict(bone="Tip", frame=4.)],
                coupled=dict(regions={"Tip": [[4., 4.125]]}, bases={"Tip": AXES}, unit=.01))
    return dict(components=info, pose=dict(channels=[curve]))


class CoupledTests(TestCase):
    def test_reversed_controls_in_scene_time(self):
        a = SimpleNamespace(co=(2., 0.), handle_right=(2.01, .1))
        b = SimpleNamespace(co=(2.0625, .2), handle_left=(2.04, .15))
        with patch("BlenderTools._source_hints._scene_time", side_effect=lambda strip, t: 19-2*(t-1)):
            seg = cc.mapped(a, b, object())
        self.assertEqual(seg, [[16.875, .2], [16.92, .15], [16.98, .1], [17., 0.]])

    def test_folded_timing_rejected(self):
        a = SimpleNamespace(co=(2., 0.), handle_right=(2.1, .1))
        b = SimpleNamespace(co=(2.125, .2), handle_left=(2.04, .15))
        with self.assertRaises(QueryError):
            cc.mapped(a, b, None)

    def test_rotation_is_composed_before_projection(self):
        channels = [dict(index=i, keys=[[1, 1], [9, 9]], values=[pi/2, pi/2]) for i in (0, 2)]
        actual = cc._local(channels, 5., 1., MIX, None)
        for x, y in zip(actual, (.5, .7, .5, .1), strict=True):
            self.assertAlmostEqual(x, y)

    def test_location_mix_and_unit(self):
        channels = [dict(index=0, keys=[[1, 1], [9, 9]], values=[0., 2.])]
        self.assertEqual(cc._local(channels, 5., 1., MIX, 2.), [1.6, 0., -1.2])

    def test_platform_width_follows_strip(self):
        curve = sample()["pose"]["channels"][0]
        self.assertEqual(cc._component(curve, 4.00015, 2.), 0.)
        self.assertGreater(cc._component(curve, 4.00015, 1.), 0.)
        self.assertAlmostEqual(cc._component(curve, 4.0625, 1.), .01375)

    def test_invalid_basis_curve_and_bounds(self):
        self.assertTrue(cc.validate(sample(), META))
        for field, value in (("unit", 0.), ("bases", {"Tip": [[1., 0., 0.]]*3}),
                             ("regions", {})):
            r = sample()
            r["components"]["coupled"][field] = value
            self.assertFalse(cc.validate(r, META))
        for field, value in (("values", [0., .1, .02, 0.]), ("index", 4), ("keys", [])):
            r = sample()
            r["pose"]["channels"][0][field] = value
            self.assertFalse(cc.validate(r, META))

    def test_constant_end_trimming_preserves_range_and_jumps(self):
        spans = [[1., 1.5, [[1., 1.]]], [1., 3., [[1., 2.], [1.5, 2.], [2., 3.], [3., 3.]]]]
        before = deepcopy(spans)
        self.assertEqual(cc.compact(spans), [[1., 3., [[1.5, 2.], [2., 3.]]]])
        self.assertEqual(before, spans)

    def test_invalid_brackets_rejected(self):
        with self.assertRaises(QueryError):
            cc._component(sample()["pose"]["channels"][0], .5, 1.)
        r = sample()
        r["pose"]["channels"][0]["keys"][0][0] = 3.9999
        self.assertFalse(cc.validate(r, META))

    def test_stashed_original_must_be_distinct_and_unchanged(self):
        from test_fidelity_runner import bindings
        from tools.run_fidelity_test import _active_view
        data = dict(initial={}, corrected={}, plan=dict(timing={}), format="GLB", case="M2_60",
                    roll=dict(points=585, radians=.61, max_m=1e-9, original_users=4, slots=[107, 109]))
        bindings(data)
        for label in ("initial", "corrected"):
            data[label]["actions"].append("Stash")
            for key in ("rig_clips", "mesh_clips"):
                report = data[label][key]
                report["action_total"] = 2
                report["items"][1]["action"] = dict(uid=20, name="Stash")
        self.assertEqual(_active_view(data)["rig_clips"]["total"], 1)
        for changed in ("rig_clips", "mesh_clips"):
            bad = deepcopy(data)
            bad["corrected"][changed]["items"][1]["action"] = dict(uid=31, name="Action")
            with self.assertRaises(RuntimeError):
                _active_view(bad)

    def test_lock_receiver_keys_and_sign(self):
        r = sample()
        info = dict(r["components"], channels=r["pose"]["channels"])
        columns = [[dict(frame=8., value=x), dict(frame=8.25, value=_single(y))]
                   for x, y in zip([-1., 0., 0., 0.], [-cos(.01), -.8*sin(.01), 0., .6*sin(.01)])]
        context = [], {4.: 0, 4.125: 1}, {}, {}
        def run():
            return cc.build(info, "Tip", MIX, 1., columns, context, ([],), 1., 2.)
        basis, spans = run()
        self.assertEqual(basis, MIX)
        points = dict(spans[0])
        self.assertEqual(points[8.25], [c[1]["value"] for c in columns])
        self.assertTrue(all(v[0] < 0 for v in points.values()))
        columns[0][0]["value"] = 1.
        with self.assertRaises(QueryError):
            run()
        context[2][4.0625] = 8.125
        with self.assertRaises(QueryError):
            run()
