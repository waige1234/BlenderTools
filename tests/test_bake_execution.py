"""独立烘焙执行、任务回执及无覆盖补交的离线契约。"""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _bake_delivery as output, _bake_execute as run
from BlenderTools._core import QueryError
from tools.run_image_exchange_test import png


class BakeExecutionTests(unittest.TestCase):
    def test_help(self):
        plan = bt.help("plan_bake_execution")
        self.assertTrue(plan["batch"] and not plan["writes_files"])
        self.assertTrue(bt.help(plan["execute"])["bakes"])
        self.assertFalse(bt.help(plan["resume"])["bakes"])
        self.assertFalse(bt.help("plan_bake")["execute"])

    def test_batch(self):
        for tool in ("bake", "finish_bake", "restore_bake", "resume_bake"):
            reply = bt.batch([dict(tool=tool)])
            self.assertEqual(reply["error"]["code"], "WRITE_IN_BATCH")

    def test_invalid_input(self):
        for args in (dict(output_dir=None), dict(interactive=1), dict(filenames=["../bad.png"]),
                     dict(object_uid=False), dict(uv_layer="")):
            reply = bt.plan_bake_execution(**dict(dict(object_uid=1, output_dir="dir"), **args))
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_plan(self):
        for plan in ([], {}, None, dict(args={}), dict(args={}, value=float("nan")), dict(args=None)):
            self.assertEqual(bt.bake(plan=plan)["error"]["code"], "INVALID_ARGUMENT")

    def test_unknown(self):
        self.assertEqual(bt.finish_bake(job="gone")["error"]["code"], "UNKNOWN_JOB")
        for tool in (bt.resume_bake, bt.restore_bake):
            self.assertEqual(tool(token="gone")["error"]["code"], "UNKNOWN_RECOVERY")

    def test_token_type(self):
        self.assertEqual(bt.finish_bake(job=None)["error"]["code"], "INVALID_ARGUMENT")
        for tool in (bt.resume_bake, bt.restore_bake):
            self.assertEqual(tool(token=1)["error"]["code"], "INVALID_ARGUMENT")

    def test_stale(self):
        with patch.object(run.state, "plan_bake_execution", return_value=lambda: {"args": {}, "guard": "new"}):
            self.assertEqual(bt.bake(plan=dict(args={}))["error"]["code"], "STALE_PLAN")

    def test_blocked(self):
        plan = dict(args={}, ready=False, blockers=["block"])
        with patch.object(run.state, "plan_bake_execution", return_value=lambda: plan):
            self.assertEqual(bt.bake(plan=plan)["error"]["code"], "BAKE_BLOCKED")

    def test_busy(self):
        with patch.dict(run._running, {"active": {}}):
            plan = dict(args=dict(object_uid=1, output_dir="out"))
            self.assertEqual(bt.bake(plan=plan)["error"]["code"], "BUSY")

    def test_running_keeps_record(self):
        host = NS(app=NS(is_job_running=lambda k: True))
        with patch.dict(run._running, {"active": {}}), patch.object(run, "_host", return_value=(host, None, None)):
            reply = bt.finish_bake(job="active")["data"]
            self.assertEqual(reply["status"], "RUNNING")
            self.assertIn("active", run._running)
            self.assertFalse(reply["restored"])

    def test_foreign_events(self):
        hooks = NS(object_bake_pre=[], object_bake_complete=[], object_bake_cancel=[])
        host = NS(app=NS(handlers=hooks))
        r = dict(copy=12, handlers={}, events=[])
        run._hooks(host, r)
        hooks.object_bake_pre[0](NS(session_uid=11))
        hooks.object_bake_cancel[0](NS(session_uid=12))
        run._detach(host, r)
        self.assertEqual(r["events"], ["cancel"])
        self.assertFalse(any(vars(hooks).values()))

    def test_missing_completion(self):
        record = dict(events=["pre"], handlers={})
        host = NS(app=NS(is_job_running=lambda k: False))
        with patch.dict(run._running, {"job": record}), patch.object(run, "_host", return_value=(host, None, None)), \
                patch.object(run, "_finish", side_effect=lambda record, error: error.code):
            self.assertEqual(bt.finish_bake(job="job")["data"], "BAKE_UNCONFIRMED")

    def test_restore_conflict(self):
        err = QueryError("RESTORE_CONFLICT", "changed")
        with patch.dict(run._conflicts, {"r": {}}), patch.object(run.copies, "restore", side_effect=err):
            self.assertEqual(bt.restore_bake(token="r")["error"]["code"], "RESTORE_CONFLICT")
            self.assertIn("r", run._conflicts)


class BakeDeliveryTests(unittest.TestCase):
    def setUp(self):
        box = TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.folder = Path(box.name).resolve()
        self.names = ["one.png", "two.png"]
        plan = dict(report=dict(output=dict(directory=str(self.folder), identity=output.paths.identity(self.folder),
                                            files=[dict(file=n) for n in self.names])))
        self.record = output.reserve(plan)
        self.staging = Path(self.record["layout"]["directory"])
        for name, rgb in zip(self.names, ((255, 0, 0), (0, 255, 0))):
            path = self.staging/name
            path.write_bytes(png(rgb))
            self.record["images"].append(output._inspect(path, [2, 2]))

    def block(self, code):
        with self.assertRaises(QueryError) as error:
            output.deliver(self.record)
        self.assertEqual(error.exception.code, code)

    def partial(self):
        move = output._move

        def fail_second(src, dst):
            if dst.name == self.names[1]:
                raise OSError("injected")
            move(src, dst)

        with patch.object(output, "_move", fail_second), self.assertRaises(OSError):
            output.deliver(self.record)
        self.assertEqual(self.record["delivered"], ["one.png"])

    def test_deliver(self):
        self.assertEqual(output.deliver(self.record)["delivered"], self.names)
        self.assertFalse(self.staging.exists())

    def test_late_file(self):
        path = self.folder/"two.png"
        path.write_bytes(b"existing")
        self.block("OUTPUT_OCCUPIED")
        self.assertEqual(path.read_bytes(), b"existing")
        self.assertFalse((self.folder/"one.png").exists())

    def test_unknown(self):
        (self.staging/"unknown").touch()
        self.block("UNSAFE_OUTPUT")

    def test_changed(self):
        (self.staging/"two.png").write_bytes(png((0, 0, 255)))
        self.block("OUTPUT_CHANGED")
        self.assertFalse(self.record["delivered"])

    def test_missing(self):
        (self.staging/"two.png").unlink()
        self.block("OUTPUT_CHANGED")

    def test_resume(self):
        self.partial()
        before = (self.folder/"one.png").stat()
        self.assertEqual(output.deliver(self.record)["delivered"], self.names)
        self.assertTrue(before == (self.folder/"one.png").stat())

    def test_first_missing(self):
        self.partial()
        (self.folder/"one.png").unlink()
        self.block("OUTPUT_CHANGED")
        self.assertFalse((self.folder/"two.png").exists())

    def test_first_changed(self):
        self.partial()
        (self.folder/"one.png").write_bytes(png((0, 0, 255)))
        self.block("OUTPUT_CHANGED")
        self.assertFalse((self.folder/"two.png").exists())

    def test_parent_changed(self):
        self.record["layout"]["parent"] = []
        self.block("UNSAFE_OUTPUT")

    def test_progress_snapshot(self):
        self.partial()
        before = output.progress(self.record)
        self.assertEqual(before["remaining"], ["two.png"])
        saved = deepcopy(before)
        output.deliver(self.record)
        self.assertEqual(before, saved)
