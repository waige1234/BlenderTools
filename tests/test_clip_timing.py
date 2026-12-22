"""用相同场景峰形比较三种动作时钟，另查单精度舍入和预检重算。"""

from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _clip_exchange as exchange, _clip_timing as timing
from BlenderTools._core import QueryError
from BlenderTools._keyframe_values import _single
from test_clip_review import channels, inputs


WIDTH = 7/4096


def _curves(*args):
    for index, curve in channels(*args):
        for point in curve.keyframe_points:
            point.co = (point.co[0], index+point.co[0])
        yield index, curve


def _inputs(scale=2.):
    rig, mesh, plan = inputs()
    rig.animation_data.action.times = [[4, 4+WIDTH, 4+2*WIDTH]]
    plan["clips"][1].update(scale=scale, reverse=True, action_range=[1+8/scale, 1])
    rig.animation_data.nla_tracks[0].strips[0].action.times = [
        [1+(5-i*WIDTH)/scale for i in (2, 1, 0)]]
    mesh.data.shape_keys.animation_data.action.times = [[t+i*WIDTH for t in (4.5, 14.5) for i in range(3)]]
    return rig, mesh, plan


def _review(rig, mesh, plan, fps=24, base=1.):
    plan.update(request=dict(receiver_fps=fps, receiver_fps_base=base))
    exchange._review(rig, mesh, plan)
    return [clip["timing_risk"] for clip in plan["clips"]]


@patch.object(exchange, "_curves", _curves)
class ClockTests(unittest.TestCase):
    def test_equal_scene_pulses_reverse_nla_and_separate_shape(self):
        for scale in (.5, 1., 2.):
            for fps in (12, 24, 48):
                with self.subTest(scale=scale, fps=fps):
                    rig, mesh, plan = _inputs(scale)
                    first, other = _review(rig, mesh, plan, fps)
                    self.assertIn("KEY_NEIGHBORHOOD", plan["warnings"])
                    self.assertEqual("KEY_CLOCK_MISMATCH" in plan["warnings"], scale != 1 or fps != 24)
                    for owner, rate in ((first["pose"], 1), (first["shape"], 1),
                                        (other["pose"], scale), (other["shape"], 1)):
                        self.assertAlmostEqual(owner["source_radius"], .0001*rate)
                        self.assertAlmostEqual(owner["target_radius"], .0001*24/fps)
                        self.assertEqual(owner["narrow_segments"], 2)
                        self.assertEqual(owner["mismatched_segments"], 0 if rate == 24/fps else 2)
                        self.assertEqual(owner["max_rounding"], 0)
                        self.assertEqual([row["span"] for row in owner["examples"]], [WIDTH]*2)
                    self.assertEqual(other["pose"]["examples"][0]["scene_range"], [14+WIDTH, 14+2*WIDTH])
                    self.assertEqual(other["shape"]["examples"][0]["scene_range"], [14.5, 14.5+WIDTH])

    def test_projected_drift_and_probe_precision_are_different(self):
        rig, mesh, plan = _inputs()
        source = 30/_single(1.001)
        plan["original"]["sampling"].update(fps=30, fps_base=_single(1.001), fps_effective=source)
        first, other = _review(rig, mesh, plan, 60)
        self.assertIn("FRAME_ROUNDING_RISK", plan["warnings"])
        self.assertEqual(first["source_rate"], source)
        self.assertEqual(first["target_rate"], 60)
        for row, t in ((first["pose"], 4), (other["pose"], 14), (other["shape"], 14.5)):
            projections = [(t+i*WIDTH)/source*60 for i in range(3)]
            expected = max(abs(_single(x)-x)*source/60 for x in projections)
            self.assertGreater(expected, 0)
            self.assertEqual(row["max_rounding"], expected)
            self.assertGreaterEqual(row["max_half_ulp"], expected)
            self.assertEqual(row["rounding_segments"], 2)
        self.assertGreater(other["pose"]["max_half_ulp"], first["pose"]["max_half_ulp"])

    def test_equal_rate_despite_storage_of_base(self):
        rig, mesh, plan = _inputs(1.)
        plan["original"]["sampling"].update(fps=30, fps_base=_single(1.001), fps_effective=30/_single(1.001))
        _review(rig, mesh, plan, 30, 1.001)
        self.assertNotIn("KEY_CLOCK_MISMATCH", plan["warnings"])
        self.assertIn("FRAME_ROUNDING_RISK", plan["warnings"])

    def test_ordinary_motion_and_missing_shape(self):
        rig, mesh, plan = inputs()
        mesh.data.shape_keys = plan["shape"]["action"] = None
        first, other = _review(rig, mesh, plan, 60)
        self.assertIsNone(other["shape"])
        self.assertEqual(first["pose"]["segments"], 2)
        self.assertEqual(first["pose"]["examples"], [])
        self.assertEqual(plan["status"], "CLEAR")

    def test_clipping_does_not_shorten_key_distance(self):
        rig, mesh, plan = inputs()
        rig.animation_data.action.times = [[0, 1+WIDTH], [9-WIDTH, 10]]
        first, _ = _review(rig, mesh, plan)
        self.assertEqual(first["pose"]["segments"], 2)
        self.assertEqual(first["pose"]["narrow_segments"], 0)
        self.assertEqual(first["pose"]["rounding_segments"], 0)

    def test_rounded_probe_risk_even_without_narrow_segments(self):
        rig, mesh, plan = inputs()
        plan["clips"][0].update(scene_range=[8191, 8193], action_range=[8191, 8193])
        rig.animation_data.action.times = [[8191, 8192, 8193]]
        first, _ = _review(rig, mesh, plan)
        self.assertTrue(first["grid_safe"])
        self.assertEqual(first["pose"]["narrow_segments"], 0)
        self.assertEqual(first["pose"]["rounding_segments"], 2)
        self.assertEqual(first["pose"]["max_rounding"], 0)
        self.assertEqual(first["pose"]["max_half_ulp"], 2**-11)
        self.assertEqual(plan["warnings"], ["FRAME_ROUNDING_RISK"])

    def test_flat_segments_and_bounded_examples(self):
        rig, mesh, plan = _inputs()
        rig.animation_data.action.times = [[4, 4+i/4096] for i in range(8, 0, -1)]

        def flat(*args):
            for i, curve in channels(*args):
                curve.keyframe_points[0].interpolation = ("LINEAR" if i == 0 else "CONSTANT" if i == 1 else "BEZIER")
                yield i, curve

        with patch.object(exchange, "_curves", flat):
            first, _ = _review(rig, mesh, plan)
        self.assertEqual(first["pose"]["narrow_segments"], 6)
        self.assertEqual([row["span"] for row in first["pose"]["examples"]], [i/4096 for i in range(1, 5)])

    def test_out_of_range_and_too_close_are_advisory(self):
        for fps, base in ((32767, 1e-5), (1, 1e6)):
            rig, mesh, plan = inputs()
            first, _ = _review(rig, mesh, plan, fps, base)
            self.assertFalse(first["grid_safe"])
            self.assertEqual(plan["status"], "REVIEW")
            self.assertIn("RECEIVER_GRID_RISK", plan["warnings"])
            json.dumps(plan, allow_nan=False)


class PreflightTests(unittest.TestCase):
    def test_half_step_boundaries(self):
        for frame, expected in ((0., 2**-150), (2**-148, 2**-150), (-.5, 2**-25),
                                (1., 2**-24), (2.-2**-23, 2**-24), (2., 2**-23)):
            self.assertEqual(timing.half_ulp(frame), expected)

    def test_invalid_arguments_fail_whole_batch_before_read(self):
        args = dict(format="GLB", clips=[dict(name="Test", start=1, end=9)])
        invalid = [dict(receiver_fps=v) for v in (0, -1, 32768, True, 24., 24.5, "30", float("nan"))]
        invalid += [dict(receiver_fps=60, receiver_fps_base=v)
                    for v in (True, None, 0, 1e-6, 1e7, float("inf"), float("nan"), 10**400)]
        invalid += [dict(receiver_fps_base=v) for v in (True, None, 1.001)]
        for settings in invalid:
            with self.subTest(settings=settings):
                reply = bt.batch([dict(tool="scene"), dict(tool="plan_clip_exchange", args=dict(args, **settings))])
                self.assertEqual((reply["completed"], reply["failed_index"], reply["error"]["code"]),
                                 (0, 1, "INVALID_ARGUMENT"))

    def test_help_compatibility_and_freshness(self):
        self.assertIn("receiver_fps_base", bt.help("plan_clip_exchange")["signature"])
        rig, mesh, plan = _inputs()
        plan.update(blockers=[], policy="SCENE_CLIP_FILES")
        host = NS(app=NS(background=True))
        receiver = dict(registered=True, missing=[], incompatible=[])
        args = dict(format="GLB", clips=[dict(name="A", start=1, end=9), dict(name="B", start=11, end=19)])
        with patch.multiple(exchange, _plan=lambda **kw: lambda: deepcopy(plan), _host=lambda: (host, None, None),
                            _receiver=lambda *a: receiver, _objects=lambda *a: (rig, mesh), _curves=_curves,
                            _state=lambda *a: "ok"):
            old = bt.plan_clip_exchange(**args)["data"]
            self.assertNotIn("receiver_fps", old["request"])
            self.assertNotIn("timing_risk", old["clips"][0])
            data = bt.plan_clip_exchange(**args, receiver_fps=60)["data"]
            self.assertEqual(data["request"]["receiver_fps_base"], 1.)
            self.assertEqual(exchange._validate(json.loads(json.dumps(data, allow_nan=False)))(), data)
            for field in (data["request"], data["clips"][1]["timing_risk"]):
                key = "receiver_fps" if "receiver_fps" in field else "target_rate"
                field[key] = 24
                with self.assertRaises(QueryError) as stale:
                    exchange._validate(data)()
                self.assertEqual(stale.exception.code, "STALE_PLAN")
                field[key] = 60
