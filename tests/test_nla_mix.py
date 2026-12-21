"""合成 NLA 轨道，独立核对动作时间、逐层贡献和当前场景的通道读数。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

import BlenderTools as bt
from BlenderTools._nla_mix import contributions
from test_nla import strip, track
from test_queries import LayerObjects, block, instance


def curve(value, path="location"):
    evaluate = Mock(side_effect=value) if callable(value) else Mock(return_value=value)
    return NS(data_path=path, array_index=0, group=None, is_empty=False, is_valid=True, driver=None,
              mute=False, evaluate=evaluate)


def clip(uid, value, *, mode="REPLACE", start=1, weight=None, path="location"):
    item = strip("Clip" + str(uid), start, start + 4)
    item.scale, item.repeat, item.action_frame_end = 1, 1, 5
    item.blend_in, item.blend_out, item.use_reverse = 0, 0, False
    item.blend_type, item.extrapolation, item.influence = mode, "NOTHING", 0.0
    item.action_slot = NS(handle=-3, target_id_type="OBJECT", identifier="OBTarget")
    extra = NS(handle=7, target_id_type="OBJECT", identifier="OBOther")
    bags = [NS(slot_handle=extra.handle, fcurves=[curve(999, path)]),
            NS(slot_handle=item.action_slot.handle, fcurves=[curve(value, path)])]
    layer = NS(name="Layer", strips=[NS(type="KEYFRAME", channelbags=bags)])
    item.action = block("Action", uid, slots=[extra, item.action_slot], layers=[layer])
    if weight is not None:
        item.use_animated_influence = True
        item.fcurves.append(curve(weight, "influence"))
    return item


class MixTests(unittest.TestCase):
    def setUp(self):
        self.obj = obj = instance("Rig", 1)
        obj.id_type, obj.rotation_mode = "OBJECT", "XYZ"
        self.ad = obj.animation_data = NS(nla_tracks=[], drivers=[], action=None, action_slot=None,
                                          use_nla=True, use_tweak_mode=False)
        self.evaluated = NS(original=obj, is_evaluated=True, type=obj.type, rotation_mode="XYZ",
                            location=[55, 0, 0], scale=[1, 1, 1], rotation_euler=[1, 0, 0])
        obj.evaluated_get = Mock(return_value=self.evaluated)
        self.objects = LayerObjects([obj])
        self.objects.active = obj
        self.scene = block("Scene", 2, objects=[obj], frame_current=2, frame_subframe=0.25,
                           render=NS(fps=24, fps_base=1.0, frame_map_old=1, frame_map_new=1),
                           frame_set=Mock(side_effect=AssertionError("must not change frame")))
        self.ctx = NS(scene=self.scene, view_layer=NS(objects=self.objects), mode="OBJECT",
                      evaluated_depsgraph_get=Mock(return_value=object()))
        mocked = patch.dict(sys.modules, {"bpy": NS(context=self.ctx, data=NS(objects=[obj]))})
        mocked.start()
        self.addCleanup(mocked.stop)

    def read(self, **options):
        reply = bt.nla_contributions(**dict(dict(uid=1, data_path="location", array_index=0), **options))
        self.assertTrue(reply["ok"], reply)
        self.scene.frame_set.assert_not_called()
        return reply["data"]

    def test_affine_mixing_marginal_effects_and_bounded_output(self):
        stack = [clip(10, 4), clip(11, 6, mode="ADD", weight=0.5), clip(12, 2, mode="SUBTRACT"),
                 clip(13, 3, mode="MULTIPLY", weight=0.5), clip(14, 20, weight=0.25)]
        self.ad.nla_tracks = [track(s.name, s) for s in stack]
        page = self.read(frames=[2.25, 2, 2.25], limit=1)
        self.ctx.evaluated_depsgraph_get.assert_called_once()
        self.assertEqual((page["actual"], page["current_frame"]), (55, 2.25))
        self.assertEqual([row["actual"] for row in page["items"]], [55, None, 55])
        first = page["items"][0]
        self.assertTrue(first["supported"] and first["layers_truncated"])
        self.assertEqual((first["layer_total"], first["predicted"]), (5, 12.5))
        self.assertEqual((len(first["layers"]), first["layers"][0]["final_delta"]), (1, 6.0))
        full, = self.read()["items"]
        self.assertEqual(first["layers"][0], full["layers"][0])
        self.assertEqual([r["after"] for r in full["layers"]], [4, 7, 5, 10, 12.5])
        self.assertEqual([r["final_delta"] for r in full["layers"]], [6, 4.5, -3, 3.75, 2.5])
        self.assertEqual({r["slot_handle"] for r in full["layers"]}, {-3})
        for s in stack:
            s.action.layers[0].strips[0].channelbags[0].fcurves[0].evaluate.assert_not_called()

    def test_shared_boundaries_gaps_and_muted_neighbours(self):
        a, b = clip(10, 2), clip(11, 9, start=5)
        a.extrapolation = b.extrapolation = "HOLD"
        self.ad.nla_tracks = [track("Base", a, b)]

        def values(*frames):
            return [x["predicted"] for x in self.read(frames=frames)["items"]]

        self.assertEqual(values(0, 5, 5.25, 10), [2, 2, 9, 9])
        b.mute = True
        self.assertEqual(values(5, 5.25, 10), [2, 0, 0])
        b.mute, b.frame_start, b.frame_end = False, 7, 11
        a.extrapolation = "NOTHING"
        self.assertEqual(values(0, 5, 6, 7), [0, 2, 0, 9])
        a.extrapolation = "HOLD_FORWARD"
        self.assertEqual(values(0, 5, 6, 7), [0, 2, 2, 9])

    def test_repeated_reverse_and_control_curves_use_clamped_scene_time(self):
        item = clip(10, lambda x: x, weight=lambda t: t / 10)
        item.scale, item.repeat, item.frame_end = 2, 2, 17
        item.use_reverse, item.extrapolation = True, "HOLD"
        self.ad.nla_tracks = [track("Reverse", item)]
        rows = self.read(frames=[0, 4, 9, 17, 30])["items"]
        layers = [r["layers"][0] for r in rows]
        self.assertEqual([r["action_frame"] for r in layers], [5, 3.5, 5, 1, 1])
        self.assertEqual([r["cycle"] for r in layers], [0, 0, 1, 1, 1])
        self.assertEqual([r["weight"] for r in layers], [0.1, 0.4, 0.9, 1, 1])
        self.assertEqual(item.fcurves[0].evaluate.call_args_list, [call(t) for t in (1, 4, 9, 17, 17)])
        item.use_animated_time = True
        item.fcurves.append(curve(3.25, "strip_time"))
        sample, = self.read(frames=[10])["items"]
        self.assertEqual(sample["predicted"], 3.25)
        self.assertIsNone(sample["layers"][0]["cycle"])

    def test_automatic_fades_ignore_raw_zero_and_manual_base_is_explicit(self):
        item = clip(10, 3, mode="MULTIPLY", path="scale")
        item.blend_in, item.blend_out = 1, 2
        self.ad.nla_tracks = [track("Scale", item)]
        page = self.read(data_path="scale", frames=[1, 1.5, 2, 3, 4, 5])
        self.assertFalse(page["base_override"])
        self.assertEqual([r["predicted"] for r in page["items"]], [1, 2, 3, 3, 2, 1])
        self.assertEqual(page["items"][0]["layers"], [])
        custom, = self.read(data_path="scale", frames=[1.5], base_value=4)["items"]
        self.assertEqual((custom["base_value"], custom["predicted"]), (4, 8))

    def test_solo_overrides_track_mute_but_not_strip_mute(self):
        lower, upper = clip(10, 2), clip(11, 7)
        a, b = track("A", lower), track("B", upper)
        self.ad.nla_tracks = [a, b]
        a.mute, a.is_solo = True, True
        self.ad.action = upper.action
        self.assertEqual(self.read()["items"][0]["predicted"], 2)
        lower.mute = True
        self.assertEqual(self.read()["items"][0]["predicted"], 0)
        a.is_solo = False
        self.assertIn("ACTIVE_ACTION", self.read()["items"][0]["reasons"])
        self.ad.action = None
        self.assertEqual(self.read()["items"][0]["predicted"], 7)
        b.mute = True
        self.assertIn("NO_CHANNEL", self.read()["items"][0]["reasons"])
        self.assertEqual(self.read(base_value=8)["items"][0]["predicted"], 8)

    def test_pose_path_readback_and_internal_model_do_not_use_pose_matrix(self):
        prefix = r'pose.bones["骨.\"左\\1"]'
        path = prefix + ".rotation_euler"
        self.obj.type = self.evaluated.type = "ARMATURE"
        p = NS(path_from_id=lambda: prefix, rotation_mode="XYZ")
        self.obj.pose = NS(bones=[p])
        self.evaluated.pose = NS(bones=[NS(path_from_id=lambda: prefix, rotation_euler=[0.8, 0, 0])])
        self.ad.nla_tracks = [track("Pose", clip(10, 0.5, path=path))]
        sample, = contributions(self.scene, self.obj, path, 0, [2.25])
        self.ctx.evaluated_depsgraph_get.assert_not_called()
        self.assertEqual(sample["predicted"], 0.5)
        page = self.read(data_path=path)
        self.assertEqual(page["items"][0]["actual"], 0.8)
        p.rotation_mode = "QUATERNION"
        self.assertIn("INACTIVE_ROTATION", self.read(data_path=path)["items"][0]["reasons"])
        page = self.read(data_path="unknown")
        self.assertIsNone(page["actual"])
        self.assertEqual(page["actual_reason"], "UNSUPPORTED_CHANNEL")

    def test_unsupported_upper_input_is_not_lost_to_limit(self):
        a, b = clip(10, 2), clip(11, 3)
        self.ad.nla_tracks = [track("Base", a), track("Problem", b)]

        def blocked(code):
            row, = self.read(limit=1)["items"]
            self.assertFalse(row["supported"])
            self.assertIsNone(row["predicted"])
            self.assertIn(code, row["reasons"])

        b.type = "META"
        blocked("UNSUPPORTED_STRIP")
        b.type, b.blend_type = "CLIP", "COMBINE"
        blocked("UNSUPPORTED_BLEND")
        b.blend_type, b.action_slot = "ADD", None
        blocked("INVALID_SLOT")
        b.action_slot = b.action.slots[-1]
        b.modifiers = [NS()]
        blocked("STRIP_MODIFIERS")
        b.modifiers = []
        b.fcurves = [curve(2, path="scale")]
        blocked("UNSUPPORTED_CONTROL")
        b.fcurves = []
        b.use_animated_influence = True
        blocked("MISSING_INFLUENCE_CURVE")
        b.use_animated_influence = False
        curves = b.action.layers[0].strips[0].channelbags[1].fcurves
        curves.append(curve(1))
        blocked("AMBIGUOUS_FCURVE")
        curves.pop()
        self.ad.drivers, self.ad.use_tweak_mode = [NS()], True
        blocked("DRIVER")
        blocked("TWEAK_MODE")
        self.scene.render.frame_map_old = 2
        blocked("TIME_REMAP")

    def test_empty_state_validation_and_nonfinite_evaluation(self):
        self.obj.animation_data = None
        page = self.read()
        self.assertEqual(page["items"][0]["reasons"], ["NO_ANIMATION"])
        self.assertIsNone(self.obj.animation_data)
        self.obj.animation_data = self.ad
        self.ad.use_nla = False
        self.assertIn("NLA_DISABLED", self.read()["items"][0]["reasons"])
        self.ad.use_nla = True
        self.ad.nla_tracks = [track("Invalid", clip(10, float("nan")))]
        reply = bt.nla_contributions(data_path="location", array_index=0)
        self.assertEqual(reply["error"]["code"], "INVALID_RESULT")
        self.ctx.evaluated_depsgraph_get.reset_mock()
        for options in (dict(data_path=""), dict(owner="DATA"), dict(array_index=3), dict(array_index=True),
                        dict(base_value=True), dict(base_value=float("inf")), dict(frames=[]),
                        dict(frames=[True]), dict(frames=[0] * 101), dict(limit=0), dict(limit=101)):
            args = dict(dict(data_path="location", array_index=0), **options)
            self.assertEqual(bt.nla_contributions(**args)["error"]["code"], "INVALID_ARGUMENT")
        self.ctx.evaluated_depsgraph_get.assert_not_called()
