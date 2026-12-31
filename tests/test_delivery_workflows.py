"""离线复核新增声明、旧默认值与跨步骤验收门槛。"""

from hashlib import sha256
import inspect
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import BlenderTools as bt
from tools import run_delivery_workflows as workflows


class WorkflowHelpTests(unittest.TestCase):
    def test_opt_in_stack_and_geometry(self):
        bevel = bt.help("plan_bevel")
        self.assertEqual(bevel["edge_index_source"], "ORIGINAL")
        self.assertEqual(bevel["stack_positions"], ["FIRST"])
        self.assertIn("stack_position", bevel["signature"])
        self.assertEqual((bevel["execute"], bevel["restore"]), ("model", "restore_model"))
        projection = bt.help("plan_bake_execution")
        self.assertEqual(projection["projection_geometry_sources"], ["ORIGINAL", "EVALUATED"])
        self.assertEqual(projection["evaluated_bake_types"], ["NORMAL", "AO"])
        self.assertEqual(projection["static_modifier_types"], bevel["static_modifier_types"])
        self.assertIn("ARRAY", projection["static_modifier_types"])
        self.assertNotIn("NODES", projection["static_modifier_types"])
        self.assertEqual((projection["execute"], projection["restore"]), ("bake", "restore_bake"))
        args = inspect.signature(bt.plan_bake_execution).parameters
        self.assertEqual((args["bake_type"].default, args["geometry_source"].default), ("EMIT", "ORIGINAL"))

    def test_atlas_routes(self):
        info = bt.help("plan_uv_pack")
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertEqual((info["execute"], info["restore"]), ("model", "restore_model"))
        self.assertEqual(info["object_uid_count"], [2, 100])
        self.assertIn("error.details.recovery", info["recovery_notes"])
        self.assertIn("PINNED_ISLANDS", info["protect"])
        self.assertIn("ALLOWED_PAIRS", info["protect"])
        self.assertIn("stack_index_range", bt.help("plan_bevel"))
        bake = bt.help("plan_bake_execution")
        self.assertIn("object_uids", bake["signature"])
        self.assertEqual(bake["atlas_target_count"], [2, 16])

    def test_overlap_modes(self):
        info = bt.help("uv_overlaps")
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertEqual(info["object_uid_count"], [2, 100])
        self.assertEqual(info["sources"], ["ORIGINAL", "EDIT", "EVALUATED"])
        self.assertEqual(info["cross_object_sources"], ["ORIGINAL", "EVALUATED"])
        self.assertIn("object_uids", info["signature"])
        self.assertEqual(set(info["fields"])-set(info["default_fields"]), {"objects", "report_digest"})
        self.assertEqual(info["cross_object_default_fields"], info["fields"])
        info["cross_object_sources"].clear()
        self.assertEqual(len(bt.help("uv_overlaps")["cross_object_sources"]), 2)


class AtlasReviewTests(unittest.TestCase):
    def test_recheck_uses_bottom_left_coordinates_and_file_hash(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"atlas.png").write_bytes(b"fixture")
            raw = bytearray(32*32*3)
            samples = [dict(x=2, y=0, rgb=[84, 128, 241]), dict(x=12, y=31, rgb=[171, 128, 241])]
            for i, sample in zip((31*32+2, 12), samples):
                raw[i*3:i*3+3] = bytes(sample["rgb"])
            report = dict(samples=samples, sha256=sha256(b"fixture").hexdigest(),
                          cross=[["FAIL"]*2, ["PASS"]*2, ["FAIL"]*2])
            with patch.object(workflows, "decode", return_value=raw):
                workflows._verify_atlas(root, report)
                with self.assertRaises(RuntimeError):
                    workflows._verify_atlas(root, dict(report, sha256="changed"))
                with self.assertRaises(RuntimeError):
                    workflows._verify_atlas(root, dict(report, cross=[["FAIL"]*2]*3))
                raw[12*3] = 128
                with self.assertRaises(RuntimeError):
                    workflows._verify_atlas(root, report)


class PipelineReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("before", "beveled", "restored"):
            (self.root/(name+".png")).touch()
        self.original = bytes(32*32*3)
        self.after = bytearray(self.original)
        self.after[3*11] = self.after[3*12] = 50
        self.receipt = dict(changed_pixels=[1, 1, 0], restored_pixels=[0, 0, 0],
                            cross_pairs=[0, 1, 0, 1], stale=True)

    def verify(self, *, restored=None):
        values = [self.original, self.after, self.original if restored is None else restored]
        with patch.object(workflows, "decode", side_effect=values):
            workflows._verify_pipeline(self.root, self.receipt)

    def test_both_copies_changed(self):
        self.verify()

    def test_protected_region_even_if_receipt_agrees(self):
        self.after[3*24] = 1
        self.receipt["changed_pixels"][2] = 1
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_single_copy_not_enough(self):
        self.after[3*12] = 0
        self.receipt["changed_pixels"][1] = 0
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_reject_incorrect_recovery(self):
        with self.assertRaises(RuntimeError):
            self.verify(restored=self.after)
        self.receipt["cross_pairs"][-1] = 0
        with self.assertRaises(RuntimeError):
            self.verify()

    def test_bake_change_counts_must_match_files(self):
        receipt = {"results": {}}
        for kind in ("NORMAL", "AO"):
            for label in ("both", "without_bevel", "without_array"):
                (self.root/(kind.lower()+"_"+label+".png")).touch()
            receipt["results"][kind] = dict(high_delta=2, low_delta=2)
        data = [self.after, self.original, self.original] * 2
        with patch.object(workflows, "decode", side_effect=data):
            workflows._verify_projection(self.root, receipt)
        receipt["results"]["AO"]["low_delta"] = 1
        with patch.object(workflows, "decode", side_effect=data), self.assertRaises(RuntimeError):
            workflows._verify_projection(self.root, receipt)

    def test_review_existing_process_records(self):
        recorded = {}
        for pid, name in enumerate(workflows._CASES, 1):
            folder = self.root/name
            (folder/"result").mkdir(parents=True)
            (folder/"exit.json").write_text(json.dumps(dict(pid=pid, code=0)), encoding="utf8")
            recorded[name] = dict(pid=pid, restored=True, build="test")
            (folder/"result"/"receipt.json").write_text(json.dumps(recorded[name]), encoding="utf8")
        path = self.root/"summary.json"
        path.write_text(json.dumps(recorded), encoding="utf8")
        self.assertEqual(workflows.review(self.root), recorded)
        recorded["projection"]["pid"] += 1
        path.write_text(json.dumps(recorded), encoding="utf8")
        with self.assertRaises(RuntimeError):
            workflows.review(self.root)
        recorded.pop("projection")
        path.write_text(json.dumps(recorded), encoding="utf8")
        with self.assertRaises(RuntimeError):
            workflows.review(self.root)
