"""兼容性专项清单与错误证据。普通 Python，无需 Blender。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_coverage as suite, run_ready_test


def row(tool, **values):
    return dict(dict(tool=tool, ok=True, args=[]), **values)


class CoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = suite.audit.declarations()

    def test_scope(self):
        tools = suite.requirements(self.entries)
        self.assertEqual([sum(v["kind"] == k for v in tools.values())
                          for k in ("query", "template", "write")], [30, 11, 22])
        self.assertEqual({k for k, v in tools.items() if "protection" in v}, set(suite.audit.bt.WRITES))
        self.assertEqual(tools["plan_uv_pack"], dict(kind="query", case="uv_pack"))
        self.assertEqual(set(suite.INPUTS) - {"plan_uv_pack", "atlas_projection"} | {"cache_package", "plan_cache_repair", "plan_cache_playback",
                                            "plan_clip_conform"}, set(suite.DEPENDENCIES))

    def test_camera_requires_one_complete_call(self):
        keys = ["uid", "layer", "image_size", "probes"]
        self.assertEqual(suite.check_calls("atlas_camera", [row("atlas_projection", args=keys)])
                         ["atlas_projection"]["positive"], 1)
        with self.assertRaises(RuntimeError):
            suite.check_calls("atlas_camera", [row("atlas_projection", args=keys[:2]),
                                                row("atlas_projection", args=keys[2:])])

    def test_atlas_positive_requires_checked_clean_pixels(self):
        data = row("atlas_edges", status="PASS", complete=True, checked_pixels=14,
                   items=0, args=["profile", "path"])
        self.assertEqual(suite.check_calls("atlas_edge_check", [data])["atlas_edges"]["positive"], 1)
        for bad in (dict(status="FAIL", items=1), dict(complete=False), dict(checked_pixels=0)):
            with self.assertRaises(RuntimeError):
                suite.check_calls("atlas_edge_check", [dict(data, **bad)])

    def test_mipmaps_need_clean_samples(self):
        sample = row("atlas_mipmaps", args=["profile", "path"], status="PASS", checked_pixels=32, complete=True)
        self.assertEqual(suite.check_calls("atlas_filter", [sample])["atlas_mipmaps"]["positive"], 1)
        for bad in (dict(status="FAIL"), dict(status="RISK"), dict(complete=False), dict(checked_pixels=0)):
            with self.assertRaises(RuntimeError):
                suite.check_calls("atlas_filter", [dict(sample, **bad)])

    def test_pack_needs_a_positive_multi_object_example(self):
        name = "plan_uv_pack"
        for args in (["object_uids"], ["layer"]):
            with self.assertRaises(RuntimeError):
                suite.check_calls("uv_pack", [row(name, ready=True, args=args)])
        evidence = suite.check_calls("uv_pack", [row(name, ready=True, args=["layer", "object_uids"])])
        self.assertEqual(evidence[name]["positive"], 1)

    def test_coverage_drift(self):
        with patch.dict(suite.CASES, extra="plan_move"), self.assertRaises(RuntimeError):
            suite.requirements(self.entries)
        with patch.dict(suite.CASES, modeling="plan_boolean model restore_model"), self.assertRaises(RuntimeError):
            suite.requirements(self.entries)
        with self.assertRaises(RuntimeError):
            suite.requirements(dict(self.entries, new_tool=dict(read_only=False, template=False)))

    def test_absent_empty_and_blocked_are_not_positive(self):
        tool = "plan_uv_transform"
        for data in ([], [row(tool, items=0)], [row(tool, ok=False, error="NOT_FOUND")],
                     [row(tool, ready=False)], [row(tool, blocked=True)], [row(tool, status="BLOCKED")]):
            with self.assertRaises(RuntimeError):
                suite.check_calls("uv", data)
        result = suite.check_calls("uv", [row(tool, ready=False), row(tool, ready=True)])
        self.assertEqual(result[tool]["positive"], 1)
        self.assertEqual(result[tool]["calls"], 2)

    def test_template_inputs_must_coexist(self):
        tool = "plan_compositor_edit"
        example = sorted(suite.INPUTS[tool])
        with self.assertRaises(RuntimeError):
            suite.check_calls("compositor_edit", [row(tool, args=example[1:]), row(tool, args=example[:1])])
        data = suite.check_calls("compositor_edit", [row(tool, args=example)])
        self.assertEqual(data[tool]["arguments"], example)

    def test_finish_requires_recovery_and_cancellation_control(self):
        key = "finish_bake"
        running = row(key, status="RUNNING", restored=False)
        done = row(key, status="FINISHED", restored=True)
        for sample in (running, dict(done, restored=False)):
            with self.assertRaises(RuntimeError):
                suite.check_calls("bake_window", [sample])
        result = dict(observed=suite.check_calls("bake_window", [running, done]))
        self.assertEqual(result["observed"][key]["positive"], 1)
        with self.assertRaises(RuntimeError):
            suite._supplement(None, "bake_window", result)
        result["observed"][key]["errors"] = ["CANCELLED", "UNKNOWN_JOB"]
        suite._supplement(None, "bake_window", result)

    def test_baseline_plan_requires_both_outcomes(self):
        tool = "plan_weld"
        yes = row(tool, ready=True)
        no = row(tool, ready=False)
        self.assertEqual(run_ready_test.compare([yes, no], tool), {"ready": 1, "blocked": 1})
        for rows in ([yes], [no, row(tool, ok=False)], [no, dict(yes, blocked=True)]):
            with self.assertRaises(RuntimeError):
                run_ready_test.compare(rows, tool)

    def test_task_transition(self):
        data = [row(k, completed=1, state="CANCELLED" if k == "cancel_task" else "RUNNING")
                for k in suite.CASES["tasks"].split()]
        self.assertEqual(len(suite.check_calls("tasks", data)), 6)
        for k, change in (("advance_task", dict(completed=0)), ("cancel_task", dict(state="QUEUED"))):
            with self.assertRaises(RuntimeError):
                suite.check_calls("tasks", [dict(r, **change) if r["tool"] == k else r for r in data])

    def test_no_overwrite(self):
        with TemporaryDirectory() as tmp, patch.object(suite, "launch") as launch:
            with self.assertRaises(FileExistsError):
                suite.run(__file__, tmp)
            launch.assert_not_called()

    def test_changed_evidence_is_not_counted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            stages = {k: dict(status="INCOMPLETE") for k in ("baseline", *suite.CASES)}
            stages["uv"] = dict(status="PASS", build="x", pids=[1], observed={"plan_uv_transform": {}},
                                hashes={"calls.jsonl": "one"})
            result = suite.summarize(stages, self.entries)
            raw = json.dumps(result)
            (root/suite.REPORT).write_text(raw, encoding="utf8")
            stages["uv"]["hashes"]["calls.jsonl"] = "two"
            with patch.object(suite, "collect", return_value=result), patch.object(suite, "launch") as launch:
                reviewed = suite.review(root)
                launch.assert_not_called()
            self.assertEqual(reviewed["verified"], 0)
            self.assertEqual(reviewed["changed"], ["uv"])
            self.assertEqual(reviewed["tools"]["plan_uv_transform"]["status"], "FAIL")
            self.assertEqual((root/suite.REPORT).read_text("utf8"), raw)

    def test_host_timeout_skips_remaining(self):
        with TemporaryDirectory() as tmp, patch.object(suite, "launch",
                side_effect=suite.subprocess.TimeoutExpired("host", 1)) as launch:
            result = suite.collect(Path(tmp), "host")
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["stages"]["baseline"]["status"], "ERROR")
            self.assertEqual(result["stages"]["clips"]["status"], "NOT_RUN")
            self.assertEqual(result["read_results"], 0)
