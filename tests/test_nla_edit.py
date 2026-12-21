"""不加载 Blender，核对参数、长度顺序、异常写入与凭据。"""

from copy import deepcopy
import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _nla_edit as edit, _nla_state as state, _nla_values as values
from BlenderTools._core import QueryError


BASE = dict(frame_start=10, frame_end=14, action_frame_start=1, action_frame_end=5,
            scale=1, repeat=1, use_reverse=False, mute=False, influence=1)


def args(**changes):
    return dict(dict(uid=1, track_index=0, strip_index=1, action_uid=5, slot_handle=3, scale=2), **changes)


def spec(**changes):
    return edit.plan_nla_edit(**args(**changes)).spec


class PlannerTests(unittest.TestCase):
    def test_invalid_before_first_query(self):
        with patch.object(bt, "_read") as read:
            for change in (dict(uid=0), dict(action_uid=False), dict(slot_handle=True), dict(track_index=-1),
                           dict(strip_index=2**31), dict(strip_index=False), dict(limit=True), dict(limit=0),
                           dict(limit=101), dict(scale=None), dict(scale=0), dict(scale=1001), dict(scale=True),
                           dict(scale=1e-5), dict(repeat=0.01), dict(repeat=1001), dict(influence=1e-50),
                           dict(use_reverse=1), dict(influence=1.01), dict(mute=0), dict(influence=-0.01),
                           dict(scale=float("nan")), dict(repeat=float("inf")), dict(influence=False)):
                with self.subTest(change=change):
                    r = bt.batch([dict(tool="scene"), dict(tool="plan_nla_edit", args=args(**change))])
                    self.assertEqual((r["phase"], r["failed_index"], r["error"]["code"]),
                                     ("preflight", 1, "INVALID_ARGUMENT"))
            read.assert_not_called()

    def test_offline_help_and_no_host(self):
        with patch.dict(sys.modules, {"bpy": None}):
            for name in ("plan_nla_edit", "nla_time", "nla_contributions"):
                helptext = bt.help(name)
                self.assertEqual(helptext["limit"], [1, 100])
                self.assertTrue(helptext["batch"] and helptext["read_only"])
                self.assertEqual(bt.call(name, **helptext["example"]["args"])["error"]["code"], "NO_HOST")

    def test_single_precision_roundtrip(self):
        for scale in (0.0001, 0.333, 1.2, 1000):
            request = spec(scale=scale, repeat=0.1, influence=0, mute=False)
            rebuilt, _ = _changes._rebuild(json.loads(json.dumps(dict(args=request))))
            self.assertEqual(rebuilt.spec, request)

    def test_shrink_first_and_reverse_prefixes(self):
        changes, after, reasons = values.propose(spec(scale=4, repeat=0.5, influence=0, use_reverse=True), BASE, 18)
        self.assertFalse(reasons)
        record = dict(original=BASE, changes=changes)
        self.assertEqual([values.expected(record, i)["frame_end"] for i in range(5)], [14, 12, 18, 18, 18])
        self.assertEqual(values.expected(record, 4), after)
        self.assertEqual([s["property"] for s in changes], ["repeat", "scale", "use_reverse", "influence"])
        self.assertEqual(BASE["frame_end"], 14)

    def test_no_implicit_control_or_motion(self):
        current = dict(BASE, influence=None)
        self.assertEqual(values.propose(spec(scale=1, mute=False), current, None), ([], current, []))
        self.assertEqual(values.propose(spec(scale=1, influence=0), current, None)[2],
                         ["INFLUENCE_CONTROL_REQUIRED"])

    def test_neighbor_and_rounding(self):
        self.assertEqual(values.propose(spec(), BASE, 17.9999)[2], ["STRIP_OVERLAP"])
        self.assertEqual(values.propose(spec(), BASE, 18)[2], [])
        self.assertIn("LENGTH_MISMATCH", values.propose(spec(), dict(BASE, frame_end=14.1), None)[2])
        self.assertIn("INVALID_RANGE", values.propose(spec(scale=1000, repeat=1000), BASE, None)[2])
        distant = dict(BASE, frame_start=100000, frame_end=100004)
        self.assertIn("INVALID_RANGE", values.propose(spec(scale=0.0001), distant, None)[2])

    def test_control_protection(self):
        point = NS(co=NS(y=0.5))
        curve = NS(lock=False, mute=False, is_valid=True, driver=None, modifiers=[], sampled_points=[],
                   keyframe_points=[point], extrapolation="CONSTANT")
        strip = NS(use_animated_influence=True, fcurves=NS(find=lambda _: curve))
        self.assertIs(state.influence_key(strip), point)
        for name, value in (("lock", True), ("mute", True), ("is_valid", False), ("driver", object()),
                            ("modifiers", [1]), ("sampled_points", [2]), ("keyframe_points", [point, point]),
                            ("extrapolation", "LINEAR")):
            with self.subTest(field=name), patch.object(curve, name, value):
                self.assertIsNone(state.influence_key(strip))


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.strip = NS(scale=1, mute=False)
        self.request = edit.plan_nla_edit(**args(mute=True))
        changes = values.propose(self.request.spec, BASE, None)[0]
        self.plan = dict(args=self.request.spec, action="NLA_EDIT", uid=1, track_index=0, strip_index=1,
                         slot_handle=3, ready=True, changed_count=2, changes=changes, before=dict(pose_id=0))
        self.record = dict(kind="nla", spec=self.request.spec, original=BASE, changes=changes,
                           before=self.plan["before"])
        self.pending = {}

        def match(record, counts):
            for count in counts:
                expected = values.expected(record, count)
                if all(getattr(self.strip, k) == expected[k] for k in ("scale", "mute")):
                    return None, count
            raise QueryError("RESTORE_CONFLICT", "unexpected state")

        for mock in (patch.object(_changes, "_pending", self.pending),
                     patch.object(edit, "assess", side_effect=lambda _: (self.plan, deepcopy(self.record))),
                     patch.object(edit, "measure", side_effect=lambda rec, n: dict(pose_id=n)),
                     patch.object(edit, "match", side_effect=match),
                     patch.object(edit, "target", return_value=(None, self.strip)),
                     patch.object(edit, "_refresh")):
            mock.start()
            self.addCleanup(mock.stop)

    def test_stale_and_blocked_never_assign(self):
        with patch.object(edit, "_assign") as write:
            self.assertEqual(bt.model(plan=dict(self.plan, changed_count=3))["error"]["code"], "STALE_PLAN")
            self.plan.update(ready=False, blockers=["DRIVER"])
            self.assertEqual(bt.model(plan=self.plan)["error"]["code"], "BLOCKED")
            write.assert_not_called()

    def test_success_requires_current_measurement(self):
        result = bt.model(plan=self.plan, keep=True)["data"]
        token = result["recovery"]
        self.assertTrue(result["pose_changed"])
        with patch.object(edit, "measure", return_value=dict(pose_id=9)):
            self.assertEqual(bt.restore_model(token=token)["error"]["code"], "RESTORE_CONFLICT")
        self.assertTrue(self.strip.mute)
        self.assertEqual(bt.restore_model(token=token)["data"]["baseline"], self.plan["before"])
        self.assertEqual(bt.restore_model(token=token)["error"]["code"], "UNKNOWN_RECOVERY")

    def test_failed_first_write_and_timeout(self):
        for error, code in ((ValueError(), "CHANGE_FAILED"), (QueryError("TIMEOUT", "timeout"), "TIMEOUT")):
            with patch.object(edit, "_assign", side_effect=error):
                report = bt.model(plan=self.plan, keep=True)["error"]
            self.assertEqual(report["code"], code)
            self.assertTrue(report["details"]["restored"])
            self.assertFalse(self.pending)

    def test_preview_interruption_can_continue(self):
        assign = edit._assign

        def interrupt(strip, prop, value):
            assign(strip, prop, value)
            if prop == "mute" and not value:
                raise ValueError("inverse interrupted")

        with patch.object(edit, "_assign", interrupt):
            report = bt.model(plan=self.plan)["error"]
        self.assertEqual(report["code"], "RESTORE_FAILED")
        token = report["details"]["recovery"]
        self.assertEqual((self.strip.scale, self.strip.mute), (2, False))
        self.strip.scale = 4
        self.assertEqual(bt.restore_model(token=token)["error"]["code"], "RESTORE_CONFLICT")
        self.assertEqual(self.strip.scale, 4)
        self.strip.scale = 2
        self.assertTrue(bt.restore_model(token=token)["data"]["restore_interrupted"])
        self.assertEqual((self.strip.scale, self.strip.mute), (1, False))
        self.assertFalse(self.pending)
