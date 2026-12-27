"""无宿主复核调度控制、结果核查和回调边界。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _tasks as tasks, _core


class Timers:
    callback = None

    def register(self, fn, *, first_interval):
        self.callback = fn

    def is_registered(self, fn):
        return self.callback is fn

    def unregister(self, fn):
        assert self.callback is fn
        self.callback = None

    def tick(self):
        if self.callback() is None:
            self.callback = None


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.timers = Timers()
        self.host = NS(app=NS(background=True, handlers=NS(load_pre=[]), timers=self.timers))
        self.now = 1.0
        self.value = 1
        self.context = "same"
        for p in (patch.dict(sys.modules, bpy=self.host), patch.object(tasks, "_records", {}),
                  patch.object(tasks, "_released", set()), patch.object(tasks, "_active", None),
                  patch.object(_core, "monotonic", lambda: self.now),
                  patch.object(tasks, "_context", lambda: self.context),
                  patch.object(tasks, "_query", lambda step: {"v": self.value})):
            p.start()
            self.addCleanup(p.stop)
        self.steps = [dict(tool="objects", args=dict(limit=1)), dict(tool="hair")]
        self.args = dict(run_id="test", steps=self.steps, deadline_seconds=2)

    def ok(self, result):
        self.assertTrue(result["ok"], result)
        return result["data"]

    def error(self, result, code):
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], code, result)

    def start(self, **opts):
        return self.ok(bt.start_task(**dict(self.args, **opts)))

    def step(self):
        return self.ok(bt.advance_task(run_id="test"))

    def clean(self):
        self.assertIsNone(tasks._active)
        self.assertIsNone(self.timers.callback)
        self.assertEqual(self.host.app.handlers.load_pre, [])

    def test_offline_help_and_batch(self):
        for name in ("start_task", "advance_task", "release_task", "cancel_task"):
            self.error(bt.batch([dict(tool=name)]), "WRITE_IN_BATCH")
        self.start()
        result = self.ok(bt.call("task_status", run_id="test"))
        self.assertEqual(result["completed"], 0)
        self.assertTrue(bt.batch([dict(tool="task_status", args=dict(run_id="test"))])["ok"])

    def test_arguments(self):
        for field, values in (("run_id", [None, True, "", "../bad", "x"*65]),
                              ("deadline_seconds", [True, 0, -1, float("nan"), 3601]),
                              ("steps", [[], self.steps*17, [{}], [dict(tool="scene", other=1)],
                                         [dict(tool="scene", args={"limit": False})],
                                         [dict(tool="mesh", args=dict(name="a"*66000))]])):
            for value in values:
                self.error(bt.start_task(**dict(self.args, **{field: value})), "INVALID_ARGUMENT")
        self.clean()

    def test_preflight(self):
        for name in (*bt.WRITES, "task_status", "task_result", "missing"):
            self.error(bt.start_task(**dict(self.args, steps=self.steps+[dict(tool=name)])), "INVALID_ARGUMENT")
        self.clean()

    def test_freeze_and_busy(self):
        self.start()
        self.steps[0]["args"]["limit"] = 2
        self.assertEqual(tasks._active["steps"][0]["args"]["limit"], 1)
        self.error(bt.start_task(**self.args), "TASK_ID_CONFLICT")
        self.error(bt.start_task(**dict(self.args, run_id="two")), "BUSY")
        self.error(bt.release_task(run_id="test"), "BUSY")

    def test_retry_same_id(self):
        self.start()
        first = self.step()
        self.assertEqual(first, self.start())
        self.assertEqual(first["progress"], .5)
        final = self.step()
        self.assertEqual(final["state"], "SUCCEEDED")
        self.assertEqual(final, self.step())
        self.assertEqual(final, self.start())
        self.clean()

    def test_results_paginated_and_drift(self):
        self.start()
        self.step()
        self.value = 2
        self.step()
        page = self.ok(bt.task_result(run_id="test", limit=1, recheck=True))
        self.assertFalse(page["matches"])
        self.assertTrue(page["complete"])
        page["items"][0]["data"]["v"] = 9
        self.assertEqual(self.ok(bt.task_result(run_id="test"))["items"][0]["data"]["v"], 1)
        self.assertTrue(self.ok(bt.task_result(run_id="test", offset=1, recheck=True))["matches"])
        self.assertIsNone(self.ok(bt.task_result(run_id="test", offset=2, recheck=True))["matches"])

    def test_tampered_result(self):
        self.start()
        self.step()
        tasks._active["items"][0]["data"]["v"] = 99
        self.error(bt.task_result(run_id="test"), "TASK_RESULT_MISMATCH")

    def test_recheck_missing_target(self):
        self.start()
        self.step()
        with patch.object(tasks, "_query", side_effect=_core.QueryError("NOT_FOUND", "absent")):
            result = self.ok(bt.task_result(run_id="test", recheck=True))
        self.assertFalse(result["complete"])
        self.assertFalse(result["matches"])
        self.assertEqual(result["items"][0]["error"]["code"], "NOT_FOUND")

    def test_release(self):
        self.error(bt.task_status(run_id="test"), "UNKNOWN_TASK")
        self.start()
        self.ok(bt.cancel_task(run_id="test"))
        self.ok(bt.release_task(run_id="test"))
        self.error(bt.task_result(run_id="test"), "TASK_RELEASED")
        self.error(bt.start_task(**self.args), "TASK_RELEASED")
        self.clean()

    def test_manual_timeout_during_step(self):
        self.start()
        self.step()

        def late(step):
            self.now += 3
            return {"late": True}

        with patch.object(tasks, "_query", late):
            result = self.step()
        self.assertEqual((result["state"], result["completed"]), ("TIMED_OUT", 1))
        self.clean()

    def test_deadline_before_cancel(self):
        self.start()
        self.now += 2
        state = self.ok(bt.task_status(run_id="test"))
        self.assertTrue(state["deadline_reached"])
        self.assertFalse(state["terminal"])
        self.assertEqual(self.ok(bt.cancel_task(run_id="test"))["state"], "TIMED_OUT")
        self.clean()

    def test_cancel_scheduled(self):
        self.host.app.background = False
        self.start()
        self.error(bt.advance_task(run_id="test"), "AUTO_TASK")
        self.timers.tick()
        result = self.ok(bt.cancel_task(run_id="test"))
        self.assertEqual((result["state"], result["completed"]), ("CANCELLED", 1))
        self.clean()

    def test_window_expiry(self):
        self.host.app.background = False
        self.start()
        self.timers.tick()
        self.now += 2
        self.timers.tick()
        self.assertEqual(self.ok(bt.task_status(run_id="test"))["state"], "TIMED_OUT")
        self.clean()

    def test_frame_changed_during_read(self):
        self.start()
        with patch.object(tasks, "_context", side_effect=["same", "other"]):
            state = self.step()
        self.assertEqual((state["state"], state["completed"]), ("INVALIDATED", 0))
        self.clean()

    def test_nested_event_loop(self):
        self.host.app.background = False
        self.start()
        with tasks._exclusive():
            self.timers.tick()
        self.assertEqual(len(tasks._active["items"]), 0)
        self.timers.tick()
        self.timers.tick()
        self.clean()

    def test_load_preserves_other_handlers(self):
        self.host.app.background = False
        self.host.app.handlers.load_pre.append("other")
        self.start()
        tasks._before_load(None)
        self.assertEqual(self.host.app.handlers.load_pre, ["other"])
        self.assertIsNone(self.timers.callback)
        self.assertEqual(self.step()["state"], "INVALIDATED")

    def test_registration_failure(self):
        self.host.app.background = False
        with patch.object(self.timers, "register", side_effect=RuntimeError("local")):
            self.error(bt.start_task(**self.args), "HOST_ERROR")
        self.clean()
        self.assertFalse(tasks._records)

    def test_bounded_output(self):
        self.start()
        with patch.object(tasks, "MAX_BYTES", 1):
            self.assertEqual(self.step()["error"]["code"], "TASK_RESULT_LIMIT")
        self.clean()

    def test_retention_limit(self):
        self.start()
        self.ok(bt.cancel_task(run_id="test"))
        with patch.object(tasks, "MAX_RECORDS", 1):
            self.error(bt.start_task(**dict(self.args, run_id="next")), "TASK_LIMIT")
            self.ok(bt.release_task(run_id="test"))
            self.start(run_id="next")
