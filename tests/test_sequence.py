"""短序列离线契约、回执和目录内容保护。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _sequence as seq, _sequence_plan as plan
from BlenderTools._core import QueryError
from BlenderTools._plans import digest
from tools.run_image_exchange_test import png


class SequenceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.args = dict(scene_uid=1, output_dir=str(root), frames=[1, 3])
        self.folder = root/"first"
        self.row = dict(directory=str(self.folder), parent=plan.paths.identity(root),
                        formats={"main.png": dict(bits=8, channels=3)}, size=[2, 2])
        self.receipt = dict(source="a"*64, completed={"1": dict(files="b"*64, state="c"*64)})

    def reject(self, code="INVALID_ARGUMENT", **kwargs):
        reply = bt.plan_render_sequence(**dict(self.args, **kwargs))
        self.assertEqual(reply["error"]["code"], code)

    def test_flags(self):
        self.assertTrue(bt.help("plan_render_sequence")["read_only"])
        self.assertEqual(bt.help("plan_render_sequence")["max_frames"], 32)
        self.assertTrue(bt.help("render_sequence")["writes_files"])
        self.assertFalse(bt.help("restore_sequence")["renders"])

    def test_batch(self):
        for name in ("render_sequence", "restore_sequence"):
            self.assertEqual(bt.batch([dict(tool=name)])["error"]["code"], "WRITE_IN_BATCH")

    def test_unknown_recovery(self):
        self.assertEqual(bt.restore_sequence(token="unknown")["error"]["code"], "UNKNOWN_RECOVERY")

    def test_invalid_range(self):
        for frames in (None, [], [True], [2.5], [-1], [1048575], [3, 3], list(range(33))):
            self.reject(frames=frames)

    def test_directory_names(self):
        for name in ("", " ", ".", "..", "a/b", "f#", "x.", "x\\y", "a:b"):
            self.reject(names=["other", name])
        self.reject(names=["alone"])
        self.reject("DUPLICATE_OUTPUT", names=["a", "A"])

    def test_default_names(self):
        self.assertEqual(plan._names((3, 0, 1048574), None), ["frame_000003", "frame_000000", "frame_1048574"])

    def test_source_id(self):
        for source in ("", "   ", 1, False):
            self.reject(source_id=source)

    def test_proofs(self):
        for completed in (None, {1: {}}, {"01": {}}, {"4": self.receipt["completed"]["1"]},
                          {"1": dict(state="a"*64, files="b"*63)}, {"3": dict(files="a"*64)}):
            self.reject(resume=dict(self.receipt, completed=completed))
        self.reject(resume=dict(self.receipt, source=None))
        self.reject(resume=dict(self.receipt, extra=True))

    def test_invalid_plan(self):
        for data in (None, [], {}, dict(args={"extra": 1}), dict(args=self.args, value=float("nan"))):
            self.assertEqual(bt.render_sequence(plan=data)["error"]["code"], "INVALID_ARGUMENT")

    def test_frozen(self):
        source = dict(self.args, resume=self.receipt, source_id=None, names=["A", "B"])
        inspect = plan.plan_render_sequence(**source)
        saved = digest(source)
        self.receipt["completed"].clear()
        source["names"].reverse()
        source["frames"].clear()
        with patch.object(plan, "inspect_sequence", digest):
            self.assertEqual(inspect(), saved)

    def test_camera_choice(self):
        camera = NS(session_uid=3, name="cam", library=None)
        bindings = plan.markers(NS(timeline_markers=[NS(frame=i, name=str(i), camera=camera if i else None)
                                                     for i in (7, 0, 2)]))
        self.assertEqual([plan._marker(bindings, n)["frame"] for n in (0, 2, 6, 7, 12)], [2, 2, 2, 7, 7])
        self.assertIsNone(plan._marker([], 5))

    def test_marker_collision(self):
        marker = NS(frame=1, camera=NS(session_uid=4, name="B", library=None), name="same")
        with self.assertRaises(QueryError) as ctx:
            plan.markers(NS(timeline_markers=[marker, marker]))
        self.assertEqual(ctx.exception.code, "AMBIGUOUS_CAMERA")

    def seed(self):
        self.folder.mkdir()
        self.main = self.folder/"main.png"
        self.main.write_bytes(png((25, 50, 75)))
        return dict(files=digest([plan._still.files.inspect_png(self.main, [2, 2])]))

    def test_no_proof(self):
        self.assertEqual(plan.status(self.row, None), "MISSING")
        self.seed()
        self.assertEqual(plan.status(self.row, None), "OCCUPIED")

    def test_missing_frame(self):
        self.assertEqual(plan.status(self.row, self.receipt["completed"]["1"]), "MISSING")

    def test_partial(self):
        self.folder.mkdir()
        self.assertEqual(plan.status(self.row, self.receipt["completed"]["1"]), "PARTIAL")

    def test_verified(self):
        proof = self.seed()
        self.assertEqual(plan.status(self.row, proof), "COMPLETE")
        self.main.write_bytes(png((26, 50, 75)))
        self.assertEqual(plan.status(self.row, proof), "CHANGED")

    def test_unknown_file(self):
        proof = self.seed()
        (self.folder/"external").touch()
        self.assertEqual(plan.status(self.row, proof), "CHANGED")

    def test_damaged(self):
        proof = self.seed()
        self.main.write_bytes(b"bad")
        self.assertEqual(plan.status(self.row, proof), "CHANGED")
        self.assertEqual(self.main.read_bytes(), b"bad")

    def test_parent(self):
        proof = self.seed()
        self.row["parent"] = []
        self.assertEqual(plan.status(self.row, proof), "CHANGED")

    def test_budget(self):
        proof = self.seed()
        with patch.object(plan._still.files, "verify", side_effect=QueryError("TIMEOUT", "deadline")):
            with self.assertRaises(QueryError) as ctx:
                plan.status(self.row, proof)
        self.assertEqual(ctx.exception.code, "TIMEOUT")

    def test_skip_state_mismatch(self):
        with patch.object(seq, "_visit", return_value=(None, "other")), patch.object(seq._still, "_execute") as run:
            with self.assertRaises(QueryError) as ctx:
                seq._render(dict(items=[dict(frame=1)]), {}, self.receipt["completed"], [])
            self.assertEqual(ctx.exception.code, "FRAME_CHANGED")
            run.assert_not_called()
