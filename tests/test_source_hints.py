"""对实际片段预检结果离线核对关键帧时间映射，无宿主求值。"""

import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._source_hints import mapping
from test_animation import slot
import test_exchange_plan as exchange


def keys(link, *frames):
    bag = link.action.layers[0].strips[0].channelbags[0]
    bag.fcurves[0].keyframe_points = [NS(co=NS(x=float(t))) for t in frames]
    return bag


class SourceHints(unittest.TestCase):
    def setUp(self):
        exchange.ExchangePlan.setUp(self)
        self.ad = self.rig.animation_data

    def plan(self, **kwargs):
        plan = exchange.ExchangePlan.read(self, **kwargs)
        self.assertFalse(plan["blockers"], plan["blockers"])
        return plan

    def read(self, plan, index=0):
        times, summary = mapping(self.rig, self.body, plan, plan["clips"][index])
        json.dumps(summary, allow_nan=False)
        self.assertEqual(times, sorted(set(times)))
        self.assertEqual(summary["count"], len(times))
        self.assertTrue(all(type(t) is float for t in times))
        return times, summary

    def reject(self, plan, code, index=0):
        with self.assertRaises(QueryError) as error:
            self.read(plan, index)
        self.assertEqual(error.exception.code, code)

    def test_platform_includes_grid_keys_and_reverses_changing_sides(self):
        self.part.scale, self.part.action_frame_end, self.part.use_reverse = 2., 5., True
        bag = keys(self.part, 1, 2, 3, 5)
        curve = bag.fcurves[0]
        curve.keyframe_points = [NS(co=(t, v), interpolation="LINEAR") for t, v in
                                 [(1., 0.), (2., 0.), (3., 1.), (5., 1.)]]
        plan = self.plan()
        anchors = {}
        hints, _ = mapping(self.rig, self.body, plan, plan["clips"][1], anchors=anchors)
        self.assertEqual(hints, [])
        self.assertEqual(set(anchors), {("pose", 17., -1), ("pose", 15., 1)})
        self.assertEqual(anchors["pose", 17., -1]["action_frame"], 2.)
        self.assertEqual(anchors["pose", 15., 1]["slot_handle"], 1234)
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (4, .25))

    def test_active_slot_all_keys_not_only_examples(self):
        frames = [3+i/4096 for i in range(1, 13)]
        bag = keys(self.ad, 1, 2, *frames, 4+1/128, 9)
        bag.fcurves.append(NS(**dict(vars(bag.fcurves[0]), array_index=1)))
        other = slot(7, "OBOther")
        self.ad.action.slots.append(other)
        self.ad.action.layers[0].strips[0].channelbags.append(
            NS(slot_handle=other.handle, fcurves=[NS(data_path="ignored", array_index=0,
                                                      keyframe_points=[NS(co=(7+1/512, 0.))])]))
        morph = exchange.ExchangePlan.add_shape(self).animation_data
        keys(morph, 1, frames[-1], 5+1/512, 19)
        plan = self.plan()
        before = json.dumps(plan)
        times, report = self.read(plan)
        self.assertEqual(times, frames+[5+1/512])
        self.assertEqual((report["pose"], report["shape"]), (12, 2))
        self.assertEqual(len(report["examples"]), 8)
        self.assertEqual({e["owner"] for e in report["examples"]}, {"pose", "shape"})
        self.assertEqual(self.read(plan, 1)[0], [])
        self.assertEqual(json.dumps(plan), before)
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (4, .25))

    def test_trimmed_reverse_scaled_strip_and_independent_shape_clock(self):
        self.part.scale, self.part.frame_end, self.part.use_reverse = .5, 15, True
        keys(self.part, 1, 2+1/512, 3, 4+1/256, 6+1/128, 7, 8+1/512, 9)
        morph = exchange.ExchangePlan.add_shape(self).animation_data
        keys(morph, 1, 4+1/512, 12, 12.5-1/256, 13+1/1024, 14, 19)
        plan = self.plan(clips=[exchange.request("Cut", 12, 14)])
        self.assertEqual(plan["clips"][0]["action_range"], [7, 3])
        times, report = self.read(plan)
        self.assertEqual(times, [12.5-1/256, 13+1/1024, 13.5-1/512])
        self.assertEqual((report["pose"], report["shape"]), (2, 2))
        self.assertEqual([(x["action_frame"], x["scene_frame"]) for x in report["examples"]
                          if x["owner"] == "pose"], [(6+1/128, 12.5-1/256), (4+1/256, 13.5-1/512)])

    def test_forward_scale_excludes_coarse_keys_after_mapping(self):
        self.part.scale, self.part.action_frame_end = 2., 5.
        keys(self.part, 1, 2+1/256, 3+1/1024, 5, 7+1/512, 9)
        times, report = self.read(self.plan(), 1)
        self.assertEqual(times, [15+1/512])
        self.assertEqual(report["shape"], 0)

    def test_unrepresentable_mapped_frame_and_failed_round_trip(self):
        # 第 1 帧可精确表示的子帧，平移至第 11 帧时超出了单精度时钟的精度。
        keys(self.part, 1, 1+2**-22, 9)
        plan = self.plan()
        self.reject(plan, "FRAME_PRECISION", 1)
        with patch("BlenderTools._source_hints._inverse", return_value=dict(status="UNIQUE", items=[12.])):
            self.reject(plan, "FRAME_PRECISION", 1)
        with patch("BlenderTools._source_hints._inverse", return_value=dict(status="NONE", reason="UNREACHED_PHASE")):
            self.reject(plan, "UNSUPPORTED_SOURCE", 1)

    def test_replaced_binding_animated_time_and_repeat_refused(self):
        plan = self.plan()
        self.part.use_animated_time = True
        self.reject(plan, "UNSUPPORTED_SOURCE", 1)
        self.part.use_animated_time, self.part.repeat = False, 2.
        self.reject(plan, "UNSUPPORTED_SOURCE", 1)
        self.part.repeat, self.part.use_reverse = 1., True
        self.reject(plan, "STALE_PLAN", 1)
        self.ad.action_slot = slot(999, "OBWrong")
        self.reject(plan, "STALE_PLAN")

    def test_time_and_sample_limits(self):
        plan = self.plan()
        with time_budget(1e-15):
            self.reject(plan, "TIMEOUT")
        # 仅粗格和独立复核就已占满每段上限，格外键不能悄悄丢掉。
        self.scene.frame_end = 129
        self.ad.nla_tracks = []
        self.ad.action.frame_range = (1, 129)
        keys(self.ad, 1, 5+1/512, 129)
        self.reject(self.plan(clips=[exchange.request(end=129)]), "SOURCE_SAMPLE_LIMIT")
