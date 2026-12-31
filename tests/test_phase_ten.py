"""收尾复核的故障对照。使用合成记录，不需要 Blender 或本机回执。"""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import review_phase_ten as review


class Coverage(unittest.TestCase):
    def setUp(self):
        self.entries = review.audit.declarations()
        spec = review.run_coverage.requirements(self.entries)
        summary = review.audit.summary(self.entries)
        examples = dict(blocked_plans=["plan_weld"])
        self.base = dict(examples=examples, declarations=summary, tools={})
        stages = dict(baseline=dict(examples=examples))
        self.full = dict(errors=[], status="PASS", read_results=115, declarations=summary, stages=stages, tools={})
        self.ready = dict(plans={"plan_weld": dict(ready=1, blocked=2)})
        for name in self.entries:
            if name in spec:
                label = spec[name]["case"]
                stage = stages.setdefault(label, dict(status="PASS", restored=True, observed={}))
                obs = stage["observed"][name] = dict(calls=2, positive=1)
                self.full["tools"][name] = dict(spec[name], status="PASS", evidence=obs)
            first = dict(result="SKIPPED" if name in spec else "OK", same=True)
            if name == "plan_weld":
                first["ready"] = False
            self.base["tools"][name] = dict(factory=first, fixture=dict(result="NOT_RUN"))

    def combine(self):
        return review.combine(self.base, self.full, self.ready, self.entries)

    def test_workflows(self):
        rows = self.combine()
        self.assertEqual(len(rows), 137)
        self.assertEqual(sum(bool(row.get("declared")) for row in rows.values()), 31)
        self.assertEqual(sum(row.get("workflow") is not None for row in rows.values()), 31)
        self.assertEqual(rows["plan_uv_pack"]["restore"], "restore_model")
        self.assertEqual(rows["plan_weld"]["workflow"], "model")
        self.assertEqual(rows["plan_weld"]["declared"], "model")
        self.assertEqual(rows["plan_weld"]["restore"], "restore_model")
        self.assertEqual(rows["plan_clip_conform"]["restore_from"], "data.token")
        self.assertEqual(rows["plan_clip_exchange"]["restore_arg"], "receipt")
        self.assertIsNone(rows["plan_bake"]["workflow"])
        self.assertEqual(rows["plan_bake_execution"]["workflow"], "bake")
        self.assertEqual(rows["restore_bake"]["kind"], "write")
        self.assertEqual(rows["cache_package"]["input_kind"], "template")

    def test_reject_wrong_route(self):
        with patch.dict(review.EXECUTORS, plan_cache_repair="model"), self.assertRaises(ValueError):
            self.combine()

    def test_route_drift(self):
        original = review.audit.bt.help
        for name, field, value in (
                ("plan_weld", "execute", None), ("plan_bevel", "restore", "restore_clip"),
                ("plan_clip_exchange", "restore_arg", "token"),
                ("plan_clip_conform", "restore_from", "data.recovery"),
                ("plan_bake", "execute", "bake"), ("plan_render_sequence", "restore", None)):
            def changed(tool):
                doc = original(tool)
                if tool == name:
                    doc[field] = value
                return doc
            with self.subTest(name=name), patch.object(review.audit.bt, "help", changed), self.assertRaises(ValueError):
                self.combine()

    def test_no_substitution(self):
        self.full["tools"]["restore_bake"]["case"] = "tasks"
        with self.assertRaisesRegex(ValueError, "case mismatch"):
            self.combine()

    def test_missing_result(self):
        self.base["tools"]["scene"]["factory"]["result"] = "NOT_RUN"
        with self.assertRaisesRegex(ValueError, "baseline result"):
            self.combine()

    def test_no_double_count(self):
        self.base["tools"]["plan_move"]["factory"]["result"] = "OK"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.combine()

    def test_blocked_does_not_count_as_ready(self):
        self.ready["plans"]["plan_weld"]["ready"] = 0
        with self.assertRaisesRegex(ValueError, "readiness"):
            self.combine()

    def test_call_without_success(self):
        self.full["tools"]["start_task"]["evidence"]["positive"] = 0
        with self.assertRaisesRegex(ValueError, "positive"):
            self.combine()

    def test_restore_required(self):
        self.full["stages"]["viewport"]["restored"] = False
        with self.assertRaisesRegex(ValueError, "specialist"):
            self.combine()


class Boundaries(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ref = self.root/"reference.json"
        self.catalog = self.root/"current.json"
        self.window = self.root/"window.json"
        text = json.dumps(dict(entries=[dict(name="scene", input="{}")]))
        for f in (self.ref, self.catalog):
            f.write_text(text, "utf8")
        self.window.write_text('{"background":false,"build":"a"}', "utf8")

    def test_compare(self):
        self.assertIsNone(review.client(None, None, None, {}))
        args = self.ref, self.catalog, self.window
        probe = dict(background=True, build="a")
        self.assertEqual(review.client(*args, probe)["unchanged"], 1)
        with self.assertRaisesRegex(ValueError, "interactive"):
            review.client(*args, dict(probe, build="b"))
        self.catalog.write_text(self.ref.read_text("utf8").replace("{}", "{a}"), "utf8")
        with self.assertRaisesRegex(ValueError, "drift"):
            review.client(*args, probe)

    def test_incomplete_compare(self):
        with self.assertRaises(ValueError):
            review.client(self.ref, None, self.window, {})

    def test_offline_drift(self):
        data = {"catalog": review.audit.bt.catalog(), "mesh": review.audit.bt.help("mesh")}
        checks = dict(tools=len(data["catalog"]), cli={k: dict(digest=review.digest(v)) for k, v in data.items()})
        review.verify_help(checks)
        checks["cli"]["mesh"]["digest"] = "changed"
        with self.assertRaisesRegex(ValueError, "CLI drift"):
            review.verify_help(checks)

    def test_source_drift(self):
        folder = self.root/"tools"
        folder.mkdir()
        (folder/"a.py").write_bytes(b"")
        scope = dict(files={"tools/a.py": dict(sha256=sha256(b"").hexdigest())})
        self.assertEqual(review.verify_sources(self.root, scope), 1)
        (folder/"extra.py").touch()
        with self.assertRaisesRegex(ValueError, "workspace"):
            review.verify_sources(self.root, scope)

    def test_mixed_hosts(self):
        host = dict(version="v", build="a", restored=True, reference_match=True, pids=[1])
        full = dict(processes=1, stages={"stage": host})
        package = dict(status="VERIFIED", hosts=[host, host])
        self.assertEqual(review.identities(host, full, host, host, package), 5)
        with self.assertRaisesRegex(ValueError, "build"):
            review.identities(host, full, dict(host, build="b"), host, package)
        package["status"] = "OFFLINE_ONLY"
        with self.assertRaisesRegex(ValueError, "host package"):
            review.identities(host, full, host, host, package)
