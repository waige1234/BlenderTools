"""片段风险以场景帧为准，骨架与形态使用各自的动作和槽。"""

from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _clip_exchange as api


def channels(action, handle, path, index):
    if handle != action.handle or path is not None or index is not None:
        raise AssertionError("wrong owner/slot")
    for i, frames in enumerate(action.times):
        points = [NS(co=(t, 0), interpolation="LINEAR") for t in frames]
        yield i, NS(data_path=action.name, array_index=i, keyframe_points=points)


def inputs():
    root = NS(name="Root", head_local=(0, 0, 0), parent=None, length=1.)
    tip = NS(name="Tip", parent=root, length=1.)
    first = NS(name="first", handle=4, times=[[1, 5, 9]])
    second = NS(name="second", handle=4, times=[[1, 5, 9]])
    animation = NS(action=first, nla_tracks=[NS(strips=[NS(action=second)])])
    rig = NS(animation_data=animation, data=NS(bones=[root, tip]), matrix_world=NS(translation=(0., 0., 0.)))
    shape = NS(name="rise", handle=8, times=[[1, 6, 10, 14, 19]])
    mesh = NS(data=NS(shape_keys=NS(animation_data=NS(action=shape))))
    clips = [dict(kind="ACTIVE", slot={"handle": 4}, scene_range=[1, 9], action_range=[1, 9]),
             dict(kind="NLA", slot={"handle": 4}, scene_range=[11, 19], action_range=[1, 9], track_index=0, path=[0])]
    plan = dict(clips=clips, warnings=[], shape=dict(action="rise", slot={"handle": 8}),
                original=dict(sampling=dict(fps=24, fps_base=1., fps_effective=24.)))
    return rig, mesh, plan


@patch.object(api, "_curves", channels)
class ReviewTests(unittest.TestCase):
    def test_on_grid_easing_and_multi_axis_rotation(self):
        rig, mesh, plan = inputs()
        plan["subdivisions"] = 8
        rig.animation_data.action.name = 'pose.bones["Tip"].rotation_euler'
        rig.animation_data.action.times = [[1, 6, 6.125, 9]]*3

        def motion(*args):
            for i, curve in channels(*args):
                if args[0] == rig.animation_data.action:
                    curve.keyframe_points[2].co = (6.125, i)
                    curve.keyframe_points[1].interpolation = "SINE"
                yield i, curve

        with patch.object(api, "_curves", motion):
            api._review(rig, mesh, plan)
        self.assertEqual(plan["warnings"], ["MULTI_AXIS_EULER", "NONLINEAR_INTERPOLATION"])
        risk, other = (c["sampling_risk"]["pose"] for c in plan["clips"])
        self.assertEqual((risk["multi_axis_count"], risk["euler"][0]["axes"]), (1, [1, 2]))
        self.assertEqual(risk["nonlinear_segments"], 3)
        self.assertEqual(risk["examples"][0]["scene_range"], [6, 6.125])
        self.assertEqual(other["multi_axis_count"], 0)
        self.assertEqual(other["nonlinear_segments"], 0)

    def test_clipped_reverse_span_and_examples(self):
        action = NS(handle=4, name="shape", times=[[0., 2., 4., 8., 9., 10.]]*4)

        def curves(*args):
            for i, curve in channels(*args):
                for p in curve.keyframe_points:
                    p.interpolation = "BEZIER"
                yield i, curve

        with patch.object(api, "_curves", curves):
            _, risk = api._sample_risks(action, 4, [11, 19], [8, 1], 8)
            _, inner = api._sample_risks(action, 4, [1, 7], [5, 7], 8)
        self.assertEqual(risk["nonlinear_segments"], 12)
        self.assertEqual(len(risk["examples"]), 4)
        self.assertEqual(risk["examples"][0]["scene_range"], [11+6*8/7, 19])
        self.assertEqual(inner["nonlinear_segments"], 4)
        self.assertEqual(inner["examples"][0]["scene_range"], [1, 7])

    def test_explicit_grid_both_owners(self):
        for n, expected in ((1, 2), (2, 2), (4, 1), (8, 0)):
            rig, mesh, plan = inputs()
            plan["subdivisions"] = n
            rig.animation_data.nla_tracks[0].strips[0].action.times = [[1, 4.75, 4.875, 9]]
            mesh.data.shape_keys.animation_data.action.times = [[1, 14.75, 14.875, 19]]
            api._review(rig, mesh, plan)
            grid = plan["clips"][1]["off_grid"]
            self.assertEqual([grid[k]["count"] for k in ("pose", "shape")], [expected, expected])
            self.assertEqual("CLIP_KEYS_OFF_GRID" in plan["warnings"], bool(expected))

    def test_no_changes_needed_and_no_shape(self):
        rig, mesh, plan = inputs()
        mesh.data.shape_keys = plan["shape"]["action"] = None
        api._review(rig, mesh, plan)
        self.assertEqual(plan["status"], "CLEAR")
        self.assertEqual(plan["warnings"], [])
        self.assertEqual(plan["review"]["unequal_pairs"], 0)
        self.assertEqual(plan["clips"][1]["off_grid"]["shape"], {"count": 0, "examples": []})
        self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)

    def test_shared_handle_reverse_and_nla_scale(self):
        rig, mesh, plan = inputs()
        action = rig.animation_data.nla_tracks[0].strips[0].action
        action.times = [[1, 1.5, 2.25, 3, 4.5, 5, 6]]
        plan["clips"][1]["action_range"] = [5., 1.]
        mesh.data.shape_keys.animation_data.action.times = [[.5, 1, 9, 9.5, 11, 17.5, 19, 19.5]]
        api._review(rig, mesh, plan)
        self.assertEqual(plan["warnings"], ["CLIP_KEYS_OFF_GRID"])
        self.assertEqual(plan["clips"][0]["off_grid"]["pose"]["count"], 0)
        self.assertEqual(plan["clips"][0]["off_grid"]["shape"]["count"], 0)
        off = plan["clips"][1]["off_grid"]
        self.assertEqual(off["pose"], dict(count=1, examples=[
            dict(action_frame=2.25, scene_frame=16.5, path="second", index=0)]))
        self.assertEqual(off["shape"]["examples"][0]["scene_frame"], 17.5)

    def test_fractional_scene_time_from_integer_keys(self):
        rig, mesh, plan = inputs()
        plan["clips"][1]["action_range"] = [1., 17.]
        rig.animation_data.nla_tracks[0].strips[0].action.times = [[2, 3, 4, 18]]
        api._review(rig, mesh, plan)
        self.assertEqual([r["scene_frame"] for r in plan["clips"][1]["off_grid"]["pose"]["examples"]],
                         [11.5, 12.5])

    def test_per_channel_count_and_bounded_examples(self):
        rig, mesh, plan = inputs()
        rig.animation_data.action.times = [[4.25, 8.5]]*5
        plan["warnings"] = ["EXTERNAL_IMAGES"]
        api._review(rig, mesh, plan)
        report = plan["clips"][0]["off_grid"]["pose"]
        self.assertEqual(report["count"], 10)
        self.assertEqual([r["index"] for r in report["examples"]], [0, 0, 1, 1])
        self.assertEqual(plan["warnings"], ["CLIP_KEYS_OFF_GRID", "EXTERNAL_IMAGES"])
        self.assertEqual(plan["status"], "REVIEW")

    def test_offsets_rate_branch_and_unequal_links(self):
        rig, mesh, plan = inputs()
        root, tip = rig.data.bones
        tip.length = 1.625
        root.head_local = (.125, .25, -.125)
        rig.matrix_world.translation = (.625, -.375, .25)
        rig.data.bones.append(NS(name="Side", parent=root, length=.625))
        plan["original"]["sampling"] = dict(fps=30, fps_base=1.001, fps_effective=30/1.001)
        api._review(rig, mesh, plan)
        review = plan["review"]
        self.assertEqual(review["branches"], ["Root"])
        self.assertEqual(review["offset_roots"], ["Root"])
        self.assertEqual(review["unequal_pairs"], 2)
        self.assertEqual(review["object_origin"], [.625, -.375, .25])
        self.assertEqual(plan["warnings"], ["CHECK_BONE_TAILS", "CHECK_RECEIVER_FPS", "CHECK_ROOT_OFFSET"])
        copy = deepcopy(plan)
        api._review(rig, mesh, plan)
        self.assertEqual(plan, copy)

    def test_equal_branches_and_object_offset_without_rest_offset(self):
        rig, mesh, plan = inputs()
        rig.data.bones.append(NS(name="Side", parent=rig.data.bones[0], length=1.))
        rig.matrix_world.translation = (0, -.125, 0)
        api._review(rig, mesh, plan)
        self.assertEqual(plan["review"]["offset_root_count"], 0)
        self.assertEqual(plan["review"]["unequal_pairs"], 0)
        self.assertEqual(plan["warnings"], ["CHECK_BONE_TAILS", "CHECK_ROOT_OFFSET"])
