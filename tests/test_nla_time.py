"""顶层 NLA 时间正查、逆查及时间控制曲线的离线样例。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

import BlenderTools as bt
from BlenderTools._core import QueryError, time_budget
from BlenderTools._nla_time import map_time
from test_nla import strip, track
from test_queries import LayerObjects, block, instance


class NlaTimeTests(unittest.TestCase):
    def setUp(self):
        self.clip = clip = strip("Body", 10, 26)
        clip.action_frame_start, clip.action_frame_end = 1, 5
        clip.scale, clip.repeat, clip.use_reverse = 2, 2, False
        clip.extrapolation = "NOTHING"
        clip.action = block("Walk", 7)
        clip.action_slot = NS(handle=3, identifier="OBLeg", target_id_type="OBJECT")
        self.track = track("Body", strip("Transition", 4, 9), clip)
        self.track.strips[0].type = "TRANSITION"
        ad = NS(action=None, action_slot=None, use_tweak_mode=False, use_nla=True,
                nla_tracks=[track("Silent"), self.track])
        self.obj = obj = instance("Rig", 1)
        obj.id_type, obj.animation_data = "OBJECT", ad
        layer = LayerObjects([obj])
        layer.active = obj
        self.scene = block("Scene", 30, frame_current=12, frame_subframe=0.5, objects=layer,
                           render=NS(fps=24, fps_base=1.001, frame_map_old=100, frame_map_new=100),
                           frame_set=Mock(side_effect=AssertionError))
        ctx = NS(scene=self.scene, view_layer=NS(objects=layer))
        modules = patch.dict(sys.modules, {"bpy": NS(context=ctx)})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **kwargs):
        result = bt.call("nla_time", track_index=1, strip_index=1, **kwargs)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def inverse(self, frame, **kw):
        return self.read(action_frame=frame, **kw)["inverse"]

    def control(self):
        self.clip.use_animated_time = True
        curve = NS(data_path="strip_time", array_index=0, mute=False, is_valid=True, driver=None,
                   is_empty=False, evaluate=Mock(side_effect=lambda t: t - 10))
        self.clip.fcurves = [NS(data_path="influence"), curve]
        return curve

    def test_current_frame_and_strip_identity(self):
        data = self.read(name="Rig", uid=1)
        self.assertIsNone(data["action"])
        self.assertIsNone(data["inverse"])
        self.assertEqual((data["current_frame"], data["total"]), (12.5, 1))
        self.assertEqual((data["strip_action"]["uid"], data["strip_slot"]["handle"]), (7, 3))
        self.assertEqual((data["track_index"], data["strip_index"], data["owner"]["uid"]), (1, 1, 1))
        now, = data["items"]
        self.assertEqual((now["scene_frame"], now["action_frame"], now["cycle"]), (12.5, 2.25, 0))
        self.scene.frame_set.assert_not_called()

    def test_scene_time_remap_is_explicitly_unsupported(self):
        curve = self.control()
        self.scene.render.frame_map_new = 50
        result = bt.nla_time(track_index=1, strip_index=1, frames=[10, 20])
        self.assertEqual(result["error"]["code"], "TIME_REMAP")
        curve.evaluate.assert_not_called()

    def test_animated_hold_clamps_control_sampling(self):
        curve = self.control()
        self.clip.extrapolation = "HOLD"
        self.clip.use_animated_time_cyclic = True
        rows = self.read(frames=[9, 28])["items"]
        self.assertEqual([row["action_frame"] for row in rows], [-1, 3])
        self.assertEqual(curve.evaluate.call_args_list, [call(10), call(26)])

    def test_normal_and_reverse_repeat_boundaries(self):
        frames = [9, 10, 11, 17.5, 18, 18.5, 25, 26, 27, 18]
        ordinary = [None, 1, 1.5, 4.75, 1, 1.25, 4.5, 5, None, 1]
        for reverse in (False, True):
            self.clip.use_reverse = reverse
            self.clip.mute = self.track.mute = self.track.is_solo = True
            rows = self.read(frames=frames, offset=99, limit=1)["items"]
            self.assertEqual([r["scene_frame"] for r in rows], frames)
            self.assertEqual([r["action_frame"] for r in rows],
                             [6-x if reverse and x is not None else x for x in ordinary])
            self.assertEqual([r["cycle"] for r in rows], [None, 0, 0, 0, 1, 1, 1, 1, None, 1])
            self.assertEqual([rows[i]["region"] for i in (0, 1, 7, 8)], ["BEFORE", "INSIDE", "INSIDE", "AFTER"])
            self.assertIsNone(rows[0]["sample_frame"])
            self.assertEqual(rows[8]["reason"], "OUTSIDE")

    def test_hold_clamps_but_does_not_extend_inverse(self):
        self.clip.use_reverse = True
        for mode, expected in (("NOTHING", [None, None]), ("HOLD_FORWARD", [None, 1]), ("HOLD", [5, 1])):
            self.clip.extrapolation = mode
            rows = self.read(frames=[3, 30])["items"]
            self.assertEqual([r["action_frame"] for r in rows], expected)
            self.assertEqual([r["held"] for r in rows], [v is not None for v in expected])
            self.assertEqual([r["sample_frame"] for r in rows],
                             [edge if v else None for edge, v in zip((10, 26), expected)])
            self.assertEqual(self.inverse(1)["items"], [26])
            self.assertEqual(self.inverse(5)["items"], [10, 18])

    def test_partial_cycle_and_unreached_action_phase(self):
        self.clip.repeat, self.clip.frame_end = 1.5, 22
        self.clip.extrapolation = "HOLD"
        for reverse in (False, True):
            self.clip.use_reverse = reverse
            self.assertEqual(self.inverse(3)["items"], [14, 22])
            self.assertEqual(self.inverse(2)["items"], [16] if reverse else [12, 20])
            self.assertEqual(self.inverse(1 if reverse else 5)["status"], "NONE")
            self.assertEqual(map_time(self.clip, 23)["action_frame"], 3)
        self.clip.repeat, self.clip.frame_end = 0.5, 14
        self.assertEqual(self.inverse(2)["reason"], "UNREACHED_PHASE")
        self.assertEqual(self.inverse(4)["status"], "UNIQUE")
        self.assertEqual(self.inverse(6)["reason"], "OUTSIDE_ACTION")

    def test_inverse_paged_without_expanding_all_cycles(self):
        self.clip.repeat, self.clip.frame_end = 999, 8002
        first = self.inverse(3, limit=2)
        self.assertEqual((first["total"], first["status"], first["items"]), (999, "MULTIPLE", [14, 22]))
        self.assertTrue(first["truncated"] and first["next_offset"] == 2)
        last = self.inverse(3, offset=998, limit=2)
        self.assertEqual(last["items"], [7998])
        self.assertIsNone(last["next_offset"])
        self.assertEqual(self.inverse(3, offset=999)["items"], [])
        self.assertEqual(self.inverse(5)["items"], [8002])

    def test_forward_inverse_round_trip(self):
        for repeat in (0.25, 1, 1.5, 2, 2.25):
            self.clip.repeat, self.clip.frame_end = repeat, 10 + repeat*8
            for reverse in (False, True):
                self.clip.use_reverse = reverse
                frames = [10 + i/2 for i in range(int(repeat*16) + 1)]
                rows = self.read(frames=frames)["items"]
                for i in range(17):
                    local = 1 + i/4
                    expected = [r["scene_frame"] for r in rows if r["action_frame"] == local]
                    self.assertEqual(self.inverse(local)["items"], expected, (repeat, reverse, local))

    def test_fractional_scale_at_repeat_boundaries(self):
        self.clip.repeat = 3
        for scale in (0.3, 1.3, 2/3):
            self.clip.scale = scale
            self.clip.frame_end = 10 + 12*scale
            for reverse in (True, False):
                self.clip.use_reverse = reverse
                first = 5 if reverse else 1
                times = self.inverse(first)["items"]
                self.assertEqual(times, [10, 10+4*scale, 10+8*scale])
                rows = self.read(frames=times)["items"]
                self.assertEqual([(r["action_frame"], r["cycle"]) for r in rows],
                                 [(first, 0), (first, 1), (first, 2)])

    def test_animated_uses_scene_time_only(self):
        curve = self.control()
        self.clip.use_reverse = True
        frames = [10, 11, 14, 15, 16, 26]
        page = self.read(frames=frames, action_frame=3)
        self.assertEqual([r["action_frame"] for r in page["items"]], [0, 1, 4, 5, 6, 16])
        self.assertTrue(all(r["cycle"] is None and r["mode"] == "ANIMATED" for r in page["items"]))
        self.assertEqual(curve.evaluate.call_args_list, [call(t) for t in frames])
        self.assertEqual((page["inverse"]["status"], page["inverse"]["reason"]), ("UNSUPPORTED", "ANIMATED_TIME"))
        self.assertIsNone(page["inverse"]["total"])
        self.clip.use_animated_time_cyclic = True
        rows = self.read(frames=frames)["items"]
        self.assertEqual([r["action_frame"] for r in rows], [-1, 0, 3, 0, 1, 3])
        self.assertTrue(all(r["mode"] == "ANIMATED_CYCLIC" for r in rows))
        self.scene.frame_set.assert_not_called()

    def test_unusable_time_curve_is_not_linear_fallback(self):
        curve = self.control()
        curve.mute = True
        self.assertEqual(map_time(self.clip, 12)["reason"], "UNSUPPORTED_TIME_CURVE")
        self.clip.fcurves.append(curve)
        self.assertEqual(map_time(self.clip, 12)["reason"], "AMBIGUOUS_TIME_CURVE")
        self.clip.fcurves.clear()
        result = map_time(self.clip, 12)
        self.assertEqual((result["reason"], result["action_frame"]), ("MISSING_TIME_CURVE", None))
        curve.evaluate.assert_not_called()
        curve = self.control()
        curve.evaluate.side_effect = lambda _: float("nan")
        self.assertEqual(bt.nla_time(track_index=1, strip_index=1)["error"]["code"], "INVALID_RESULT")

    def test_unsupported_layout(self):
        self.clip.frame_end = 25
        self.assertEqual(self.inverse(2)["reason"], "INCONSISTENT_DURATION")
        self.clip.scale = 0
        self.assertEqual(self.inverse(2)["reason"], "INVALID_SCALE_REPEAT")
        self.clip.action_frame_end = 1
        self.assertEqual(self.inverse(2)["reason"], "INVALID_ACTION_RANGE")
        self.clip.frame_end = 10
        self.assertEqual(self.inverse(2)["reason"], "INVALID_STRIP_RANGE")

    def test_errors_before_host_access(self):
        with patch.dict(sys.modules, {"bpy": None}):
            args = dict(track_index=1, strip_index=1)
            self.assertEqual(bt.nla_time(**args)["error"]["code"], "NO_HOST")
            bad = (False, "1", float("inf"), float("nan"), 10**400)
            for key, values in (("track_index", (True, -1, 1.5)), ("strip_index", (None, 0.0, -1)),
                                ("frames", (1, [], [1]*101, *([x] for x in bad))), ("action_frame", bad),
                                ("offset", (False, -1)), ("limit", (0, True, 101)), ("owner", ("action",))):
                for value in values:
                    with self.subTest(key=key, value=value):
                        err = bt.nla_time(**dict(args, **{key: value}))["error"]
                        self.assertEqual((err["code"], err["details"]["parameter"]), ("INVALID_ARGUMENT", key))

    def test_lookup_and_timeout(self):
        for track_index, strip_index, code in ((3, 0, "TRACK_NOT_FOUND"), (0, 0, "STRIP_NOT_FOUND"),
                                               (1, 0, "UNSUPPORTED_STRIP")):
            result = bt.nla_time(track_index=track_index, strip_index=strip_index)
            self.assertEqual(result["error"]["code"], code)
        self.obj.animation_data = None
        self.assertEqual(bt.nla_time(track_index=0, strip_index=0)["error"]["code"], "TRACK_NOT_FOUND")
        self.control()
        with self.assertRaises(QueryError) as err, time_budget(1e-20):
            map_time(self.clip, 13)
        self.assertEqual(err.exception.code, "TIMEOUT")
