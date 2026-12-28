"""回归比较、执行错误、证据复核与范围隔离。无须 Blender。"""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._core import QueryError
from BlenderTools import _regression
from tools import run_regression as suite


def data(status, **groups):
    return dict(status=status, violations=groups, total=2, report_digest="d"*64,
                items=[{"detail": "not in summary"}])


class RegressionTest(unittest.TestCase):
    def test_help(self):
        info = bt.help("quality_regression")
        self.assertTrue(info["read_only"] and info["batch"] and not info["writes_files"])
        self.assertEqual(info["allowed_checks"], list(_regression.TOOLS))
        self.assertIn("quality_regression", bt.help("start_task")["allowed_steps"])
        self.assertEqual(bt.quality_regression()["error"]["code"], "NO_HOST")

    def test_bad_case_and_nested_tool(self):
        for cases in ([], (), [None], [{}], [dict(tool="asset_check")]*33,
                      [dict(tool="asset_check", args=[])], [dict(tool="rig_check", expected="EMPTY")]):
            self.assertEqual(bt.quality_regression(cases=cases)["error"]["code"], "INVALID_ARGUMENT")
        for tool in ("scene", "quality_regression", "model", "start_task", "task_result", None, []):
            reply = bt.quality_regression(cases=[dict(tool=tool)])
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_invalid_expectations(self):
        for fields in (dict(expect="FAILED"), dict(violations={"material": 1}),
                       dict(expect="FAIL", violations={"material": True}),
                       dict(expect="FAIL", violations={"geometry": -1}),
                       dict(expect="FAIL", violations={"geometry": 1.1}),
                       dict(expect="FAIL", violations={"weights": 1}), dict(violations=[]),
                       dict(expect="FAIL", violations=dict.fromkeys(bt.help("asset_check")["rule_groups"], 0))):
            result = bt.quality_regression(cases=[dict(tool="asset_check", **fields)])
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_preflight_before_first_read(self):
        cases = [dict(tool="asset_check"), dict(tool="animation_check", args=dict(sample_step=-1))]
        step = dict(tool="quality_regression", args=dict(cases=cases))
        with patch.object(bt, "_read") as read:
            self.assertEqual(bt.batch([step])["completed"], 0)
            self.assertEqual(bt.start_task(run_id="bad", steps=[step])["error"]["code"], "INVALID_ARGUMENT")
            read.assert_not_called()

    def test_match_frozen_and_compact(self):
        groups = {"weights": 1}
        case = dict(tool="rig_check", expect="FAIL", violations=groups)
        with patch.dict(bt.QUERIES, rig_check=lambda: lambda: data("FAIL", weights=1, binding=2)):
            read = _regression.quality_regression(cases=[case])
            groups["weights"] = 4
            result = read()
        self.assertEqual(result["status"], "MATCH")
        self.assertNotIn("detail", json.dumps(result))
        self.assertEqual(result["items"][0]["expected_violations"], {"weights": 1})

    def test_continue_all_mismatches(self):
        cases = [dict(tool="asset_check"), dict(tool="rig_check", expect="FAIL", violations=dict(binding=2)),
                 dict(tool="animation_check", expect="EMPTY")]
        with patch.dict(bt.QUERIES, asset_check=lambda: lambda: data("EMPTY", geometry=0),
                        rig_check=lambda: lambda: data("FAIL", binding=1),
                        animation_check=lambda: lambda: data("EMPTY", sampling=0)):
            result = bt.quality_regression(cases=cases)["data"]
        self.assertEqual(result["status"], "MISMATCH")
        self.assertEqual(result["mismatches"], [0, 1])
        self.assertTrue(result["items"][2]["matched"])
        self.assertEqual(result["items"][1]["differing_groups"], ["binding"])

    def test_execution_failure_is_not_expected_fail(self):
        fail = Mock(side_effect=QueryError("NOT_FOUND", "missing"))
        last = Mock()
        with patch.dict(bt.QUERIES, asset_check=lambda: lambda: data("PASS"),
                        rig_check=lambda: fail, animation_check=lambda: last):
            result = bt.quality_regression(cases=[dict(tool=name, expect="FAIL") for name in _regression.TOOLS])
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"]["code"], "NOT_FOUND")
        self.assertEqual(result["error"]["details"]["case_index"], 1)
        last.assert_not_called()


class SuiteTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base/"report"
        self.stages = {name: dict(status="PASS", pid=i+1, build="abc", version="5", restored=True)
                       for i, name in enumerate(suite.SCRIPTS)}

    def test_no_overwrite(self):
        self.root.mkdir()
        with patch.object(suite, "_background") as start, self.assertRaises(FileExistsError):
            suite.run(__file__, self.root)
        start.assert_not_called()

    def test_identity_and_build(self):
        self.assertEqual(suite._summary(self.stages, False)["status"], "PASS")
        self.stages["window"].update(pid=1, build="other")
        result = suite._summary(self.stages, False)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["errors"], ["DUPLICATE_PID", "MIXED_BUILD"])

    def test_headless_is_partial(self):
        with patch.object(suite, "_stage", side_effect=lambda root, name: self.stages[name]), \
                patch.object(suite, "_background") as start, patch.object(suite, "launch") as window:
            result = suite.run(__file__, self.root, background_only=True)
            self.assertEqual(result["status"], "PARTIAL")
            self.assertEqual(result["verified"], 5)
            self.assertEqual(start.call_count, 5)
            window.assert_not_called()
            self.assertEqual(suite.review(self.root), result)

    def test_review_checks_changes_without_writing(self):
        self.root.mkdir()
        manifest = self.root/suite.REPORT
        saved = json.dumps(suite._summary(self.stages, False))
        manifest.write_text(saved, encoding="utf8")
        modified = deepcopy(self.stages)
        modified["rig"]["hashes"] = {"changed": "value"}
        with patch.object(suite, "_stage", side_effect=lambda root, name: modified[name]), \
                patch.object(suite, "_background") as start, patch.object(suite, "launch") as window:
            current = suite.review(self.root)
            self.assertEqual(current["verified"], 5)
            self.assertEqual(current["status"], "FAIL")
            self.assertEqual(current["stages"]["rig"]["reason"], "EVIDENCE_CHANGED")
            start.assert_not_called()
            window.assert_not_called()
        self.assertEqual(manifest.read_text("utf8"), saved)

    def test_invalid_manifest(self):
        self.assertEqual(suite.review(self.root)["status"], "FAIL")
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        (self.root/suite.REPORT).write_text("{}", encoding="utf8")
        self.assertEqual(suite.review(self.root)["errors"], ["MISSING_OR_INVALID_REPORT"])

    def test_host_error_and_missing_evidence(self):
        stage = self.root/"combined"
        stage.mkdir(parents=True)
        self.assertEqual(suite._stage(self.root, "combined")["status"], "INCOMPLETE")
        (stage/"exit.json").write_text('{"code": 1, "pid": 9}', encoding="utf8")
        self.assertEqual(suite._stage(self.root, "combined")["reason"], "HOST_EXIT")
        (stage/"exit.json").write_text("broken", encoding="utf8")
        self.assertEqual(suite._stage(self.root, "combined")["status"], "ERROR")
