"""动画检查规则、分页、绑定身份、时间反算及未知映射。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _animation_check as audit
from BlenderTools._animation_sampling import _event, _times
from BlenderTools._exchange_formats import sampling
from test_fcurves import curve, key, strip
from test_nla import strip as clip, track
from test_queries import block, instance


class AnimationChecks(unittest.TestCase):
    def setUp(self):
        self.curve = c = curve(1, path="location")
        c.group.mute, c.is_empty = False, False
        c.keyframe_points = [key(1, 0), key(2.25, 1), key(5, 0)]
        self.slot = slot = NS(handle=-3, identifier="OBSlot", target_id_type="OBJECT")
        self.bag = NS(slot_handle=-3, fcurves=[c])
        self.action = action = block("Motion", 4, slots=[slot, NS(handle=7)],
                                     layers=[NS(name="Layer", strips=[strip(self.bag)])])
        self.ad = NS(action=action, action_slot=slot, action_influence=1., action_blend_type="REPLACE",
                     use_nla=True, use_tweak_mode=False, nla_tracks=[], drivers=[])
        self.obj = instance("Owner", 2)
        self.obj.id_type, self.obj.animation_data = "OBJECT", self.ad
        self.obj.path_resolve = Mock(return_value=(1, 2, 3))
        self.scene = block("Scene", 3, frame_start=1, frame_end=5, objects=[self.obj],
                           render=NS(fps=24, fps_base=1., frame_map_old=100, frame_map_new=100),
                           frame_set=Mock(side_effect=AssertionError))
        host = NS(context=NS(scene=self.scene, view_layer=NS(), mode="OBJECT"))
        for p in (patch.dict(sys.modules, bpy=host),
                  patch.object(audit, "inspect_format", side_effect=lambda bpy, profile: profile)):
            p.start()
            self.addCleanup(p.stop)

    def read(self, **args):
        response = bt.animation_check(**args)
        self.assertTrue(response["ok"], response)
        self.curve.update.assert_not_called()
        self.scene.frame_set.assert_not_called()
        return response["data"]

    def test_help(self):
        info = bt.help("animation_check")
        self.assertTrue(info["read_only"] and info["batch"] and not info["writes_files"])
        self.assertIn("animation_check", bt.help("start_task")["allowed_steps"])
        self.assertEqual(sum(map(len, info["rule_groups"].values())), 39)
        info["rule_groups"]["curves"].clear()
        self.assertEqual(self.read()["rules"]["min_curves"], 1)

    def test_invalid_options(self):
        for args in (dict(uid=0), dict(owner="ACTION"), dict(format="OBJ"), dict(format="GLB", sample_step=.5),
                     dict(sample_limit=True), dict(sample_limit=101), dict(limit=0), dict(offset=-1),
                     dict(receiver_fps=True), dict(receiver_fps=0), dict(receiver_fps_base=1.001),
                     dict(receiver_fps=24, receiver_fps_base=float("nan")), dict(axis_forward="X")):
            self.assertEqual(bt.animation_check(**args)["error"]["code"], "INVALID_ARGUMENT")

    def test_policy(self):
        for rules in ([], {2: 1}, dict(bad=0), dict(max_keys=False), dict(max_curves=0), dict(max_keys=1.5),
                      dict(max_unassigned=-1), dict(min_sample_hz=0), dict(min_sample_hz=float("inf")),
                      dict.fromkeys(self.read()["rules"])):
            self.assertEqual(bt.animation_check(rules=rules)["error"]["code"], "INVALID_ARGUMENT")
        steps = [dict(tool="animation_check"), dict(tool="animation_check", args=dict(sample_step=0))]
        self.assertEqual(bt.batch(steps)["completed"], 0)
        self.assertEqual(bt.start_task(run_id="invalid", steps=steps)["error"]["code"], "INVALID_ARGUMENT")

    def test_inclusive_and_disabled(self):
        r = self.read(rules=dict(max_off_grid=1, min_sample_hz=24., max_keys=3, max_actions=1))
        self.assertTrue(r["passed"])
        self.assertEqual(self.read(rules=dict(max_off_grid=None))["status"], "PASS")
        self.assertEqual(self.read(rules=dict(max_modified_curves=0))["violations"]["curves"], 1)

    def test_missing_owner_and_empty_scope(self):
        self.obj.animation_data = None
        self.assertEqual(self.read()["status"], "EMPTY")
        self.assertFalse(self.read(uid=2)["passed"])
        self.assertEqual(bt.animation_check(uid=4)["error"]["code"], "NOT_FOUND")

    def test_actual_slot_only(self):
        self.slot.target_id_type = "KEY"
        r = self.read()
        self.assertEqual(r["metrics"]["slot_mismatch"], 1)
        self.ad.action_slot = NS(handle=7, identifier="Other", target_id_type="OBJECT")
        empty = self.read()
        self.assertEqual(empty["metrics"]["empty_slots"], 1)
        self.assertEqual(empty["metrics"]["keys"], 0)
        self.ad.action_slot = None
        self.assertEqual(self.read()["metrics"]["unassigned"], 1)

    def test_clock_and_endpoint(self):
        r = self.read(receiver_fps=96, sample_step=.25)
        self.assertEqual(r["metrics"]["receiver_off_grid"], 0)
        self.assertTrue(r["passed"])
        r = self.read(sample_step=3)
        self.assertEqual(r["metrics"]["end_off_grid"], 1)
        self.assertEqual(self.read(format="USD", sample_step=2)["blockers"], ["USD_STEP_UNSUPPORTED"])

    def test_nearest_and_collision(self):
        grid = sampling(-10, 10, 1, 30, 1., True)
        seen = {}
        self.assertEqual(_event(-11, grid, 30, seen), (None, None, ["outside"]))
        self.assertEqual(_event(-9, grid, 30, seen), (1., None, []))
        self.assertEqual(_event(-9.5, grid, 30, seen),
                         (.5, -9, ["off_grid", "receiver_off_grid", "receiver_collisions"]))

    def test_repeat_paging(self):
        st = clip("Loop", 10, 10+4*2*300)
        st.action_frame_end, st.scale, st.repeat = 5, 2, 300
        self.assertEqual(list(_times(st, "LINEAR", 2.25)), [15.5+i*8 for i in range(300)])
        self.assertEqual(list(_times(st, "LINEAR", 1)), [st.frame_end])
        self.assertEqual(list(_times(st, "LINEAR", 6)), [])

    def test_unknown_mapping(self):
        st = clip("Strip", 1, 4)
        st.action, st.action_slot = self.action, self.slot
        self.ad.nla_tracks = [track("Track", st)]
        r = self.read()
        self.assertEqual(r["items"][1]["reason"], "INCONSISTENT_DURATION")
        self.assertEqual(r["metrics"]["skipped_keys"], 3)
        self.ad.nla_tracks = [track("Track", clip("Meta", 0, 5, st))]
        self.assertEqual(self.read()["items"][1]["reason"], "NESTED_STRIP")
        self.ad.use_tweak_mode = True
        self.assertEqual(self.read()["metrics"]["events"], 0)

    def test_invalid_path_and_muted_group(self):
        self.obj.path_resolve.side_effect = ValueError
        self.assertEqual(self.read()["metrics"]["invalid_curves"], 1)
        self.obj.path_resolve.side_effect = None
        self.curve.group.mute = True
        self.assertEqual(self.read()["metrics"]["events"], 0)

    def test_fingerprint_covers_hidden_handles(self):
        a = self.read(offset=3)
        self.assertEqual(a["report_digest"], self.read()["report_digest"])
        self.curve.keyframe_points[-1].handle_left = (4, 22)
        b = self.read(offset=3)
        self.assertEqual(a["metrics"], b["metrics"])
        self.assertNotEqual(a["report_digest"], b["report_digest"])

    def test_invalid_numbers_fail_execution(self):
        self.curve.keyframe_points[-1].co = (3., float("nan"))
        self.assertEqual(bt.animation_check(offset=100)["error"]["code"], "INVALID_RESULT")

    def test_precision_risk(self):
        self.scene.frame_end = 1048574
        r = self.read(sample_step=.01, receiver_fps=240)
        self.assertEqual(r["metrics"]["receiver_grid_risk"], 1)
        self.assertEqual(r["metrics"]["frame_precision_risk"], 1)
