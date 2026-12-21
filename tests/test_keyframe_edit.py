"""关键帧编辑的公开参数、绑定与事务边界。无需 bpy。"""

from copy import deepcopy
import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _changes, _keyframe_edit as edit, _keyframe_state as state
from BlenderTools._core import QueryError, time_budget
from test_keyframe_data import PATH, motion, curve


def args(**options):
    return dict(dict(uid=1, action_uid=10, slot_handle=-7, channels=[dict(data_path=PATH, array_index=2)],
                     start=1, end=4, destination=10.5), **options)


class PlanTests(unittest.TestCase):
    def setUp(self):
        no_host = patch.dict(sys.modules, {"bpy": None})
        no_host.start()
        self.addCleanup(no_host.stop)

    def test_preflight_all_before_host(self):
        valid = args()["channels"][0]
        for bad in (dict(channels=[]), dict(channels=[valid]*2), dict(channels=[valid]*101),
                    dict(channels=[{}]), dict(channels=[dict(valid, bone=1)]),
                    dict(channels=[dict(valid, data_path=" ")]), dict(channels=[dict(valid, data_path="\0")]),
                    dict(channels=[dict(valid, data_path="\ud800")]), dict(channels=[dict(valid, array_index=-1)]),
                    dict(channels=[dict(valid, array_index=True)]), dict(uid=True), dict(action_uid=0),
                    dict(slot_handle=2**31), dict(limit=0), dict(limit=101), dict(limit=True),
                    dict(start=False), dict(end=None), dict(destination=float("inf")),
                    dict(operation="REPLACE"), dict(start=7), dict(include_end=1), dict(include_start=None)):
            with self.subTest(bad=bad), patch.object(bt, "_read") as read:
                report = bt.batch([{"tool": "scene"}, {"tool": "plan_keyframe_edit", "args": args(**bad)}])
                self.assertEqual((report["phase"], report["failed_index"], report["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()

    def test_frozen_and_named(self):
        params = args()
        request = edit.plan_keyframe_edit(**params)
        params["channels"][0]["array_index"] = 0
        self.assertEqual(request.spec["channels"], args()["channels"])
        self.assertEqual(json.loads(json.dumps(request.spec)), request.spec)
        desc = bt.help("plan_keyframe_edit")
        self.assertEqual(desc["operations"], ["COPY", "MOVE"])
        self.assertIn("plan_keyframe_edit", {r["name"] for r in bt.catalog("关键帧")})
        self.assertEqual(bt.model(plan=dict(args=request.spec))["error"]["code"], "NO_HOST")

    def test_wrong_action_slot_and_missing(self):
        act = motion()
        ad = NS(action=act, action_slot=act.slots[0])
        host = (None, None, None, NS(animation_data=ad))
        with patch.object(state, "locate", return_value=host):
            for changes, code in ((dict(action_uid=9), "IDENTITY_MISMATCH"), (dict(slot_handle=-8), "SLOT_NOT_FOUND"),
                                  (dict(slot_handle=8), "SLOT_MISMATCH")):
                self.assertEqual(bt.plan_keyframe_edit(**args(**changes))["error"]["code"], code)
            ad.action = None
            self.assertEqual(bt.plan_keyframe_edit(**args())["error"]["code"], "NO_ACTION")

    def test_channel_protection(self):
        c = curve(motion())
        p = NS(lock_rotation=(False, False, True), rotation_mode="QUATERNION",
               lock_location=(False, True, False), bone=NS(use_connect=True))
        with time_budget(1):
            self.assertEqual(state._channel_guard((p, "Root", "rotation_euler"), c, 2),
                             ["INACTIVE_ROTATION", "LOCKED_CHANNEL"])
            self.assertEqual(state._channel_guard((p, "Child", "location"), c, 1),
                             ["CONNECTED_LOCATION", "LOCKED_CHANNEL"])
            c.group.lock = c.group.mute = True
            c.is_valid = False
            self.assertEqual(state._channel_guard(None, c, 2),
                             ["LOCKED_CURVE", "MUTED_CURVE", "INVALID_CURVE", "UNSUPPORTED_CHANNEL"])

    def test_rejected_and_stale_do_not_allocate(self):
        request = edit.plan_keyframe_edit(**args())
        plan = dict(args=request.spec, ready=False, blockers=["KEY_CONFLICT"])
        with patch.object(edit, "assess", return_value=(plan, None, {})), patch.object(edit, "_prepare") as prepare:
            self.assertEqual(bt.model(plan=plan)["error"]["code"], "BLOCKED")
            self.assertEqual(bt.model(plan=dict(plan, ready=True))["error"]["code"], "STALE_PLAN")
            plan["blockers"].clear()
            self.assertEqual(bt.model(plan=plan)["error"]["code"], "NO_CHANGE")
            prepare.assert_not_called()


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.spec = edit.plan_keyframe_edit(**args()).spec
        self.plan = dict(args=self.spec, uid=1, action="KEYFRAME_EDIT", ready=True, operation="COPY",
                         slot_handle=-7, channels=[], changed_count=2, before=dict(pose_id="base"))
        self.record = dict(kind="keyframe", spec=self.spec, before=self.plan["before"], copy=((11,),))
        self.after = dict(pose_id="modified")
        self.pending = {}
        self.obj = NS()
        self.copy = NS()
        self.state = (None, None, None, self.obj)
        self.start(patch.object(_changes, "_pending", self.pending))
        self.start(patch.object(edit, "assess", return_value=(self.plan, self.record, {})))
        self.start(patch.object(edit, "_prepare", return_value=(self.state, None, self.copy)))
        self.start(patch.object(edit, "_attach"))
        self.start(patch.object(edit, "_refresh"))
        self.measure = self.start(patch.object(edit, "verify", return_value=self.after))
        self.reverse = self.start(patch.object(edit, "_reverse", return_value=self.plan["before"]))

    def start(self, mock):
        value = mock.start()
        self.addCleanup(mock.stop)
        return value

    def test_keep_conflict_and_retry(self):
        result = bt.model(plan=deepcopy(self.plan), keep=True)["data"]
        token = result["recovery"]
        self.assertTrue(result["pose_changed"])
        self.measure.return_value = {"pose_id": "other"}
        failed = bt.restore_model(token=token)["error"]
        self.assertEqual(failed["code"], "RESTORE_CONFLICT")
        self.assertFalse(failed["details"]["recovery_started"])
        self.reverse.assert_not_called()
        self.measure.return_value = self.after
        self.assertEqual(bt.restore_model(token=token)["data"]["baseline"], self.plan["before"])
        self.assertEqual(bt.restore_model(token=token)["error"]["code"], "UNKNOWN_RECOVERY")
        self.assertFalse(self.pending)

    def test_preview_fault_preserves_recovery(self):
        self.reverse.side_effect = RuntimeError()
        failure = bt.model(plan=self.plan)["error"]
        self.assertEqual(failure["code"], "RESTORE_FAILED")
        token = failure["details"]["recovery"]
        self.assertIn(token, self.pending)
        self.reverse.side_effect = None
        self.assertTrue(bt.restore_model(token=token)["ok"])
        self.assertFalse(self.pending)

    def test_interrupted_evaluation_reports_actual_rollback(self):
        self.measure.side_effect = QueryError("TIMEOUT", "injected")
        for restored in (True, False):
            with patch.object(edit, "_cancel", return_value=restored) as cancel:
                error = bt.model(plan=self.plan, keep=True)["error"]
                self.assertEqual(error["code"], "TIMEOUT" if restored else "RESTORE_FAILED")
                self.assertEqual(error["details"]["restored"], restored)
                cancel.assert_called_once_with(self.record, "EVALUATE")
                self.assertFalse(self.pending)

    def test_expired_restore_preserves_credential(self):
        token = bt.model(plan=self.plan, keep=True)["data"]["recovery"]
        self.measure.side_effect = QueryError("TIMEOUT", "expired")
        error = bt.restore_model(token=token)["error"]
        self.assertEqual(error["code"], "TIMEOUT")
        self.assertFalse(error["details"]["recovery_started"])
        self.reverse.assert_not_called()
        self.assertIn(token, self.pending)
