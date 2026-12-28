"""声明、运行限制及独立回执的离线反例。"""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _compatibility as probe
from tools import audit_compatibility as audit
from tools import review_phase_nine as nine
from tools import run_conflicts_test as conflicts


class AuditTests(unittest.TestCase):
    def test_help_and_offline(self):
        info = bt.help("compatibility")
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertFalse(info["writes_files"] or info["executes_operators"] or info["advances_time"])
        with patch.dict("sys.modules", bpy=None):
            self.assertEqual(bt.compatibility()["error"]["code"], "NO_HOST")

    def test_fields_missing_or_changed(self):
        prop = SimpleNamespace(type="INT")
        cls = SimpleNamespace(bl_rna=SimpleNamespace(properties={"frame_current": prop}))
        with patch.object(probe, "RNA", {"Scene": {"frame_current": "FLOAT", "camera": "POINTER"},
                                         "Absent": {"x": "INT"}}):
            r = probe._fields(SimpleNamespace(Scene=cls))
        self.assertEqual(r["total"], 3)
        self.assertEqual(r["missing"], ["Scene.camera", "Absent.x"])
        self.assertEqual(r["incompatible"], [dict(path="Scene.frame_current", expected="FLOAT", actual="INT")])

    def test_declarations_do_not_read(self):
        with patch.object(bt, "_read", side_effect=AssertionError("unexpected execution")):
            entries = audit.declarations()
        self.assertEqual(entries.keys(), bt.QUERIES.keys() | bt.WRITES.keys())
        self.assertEqual(audit.summary(entries)["task_steps"], 15)
        rows = audit.matrix(entries, {}, {})
        self.assertEqual(rows["scene"]["factory"]["result"], "NOT_RUN")
        self.assertEqual(rows["plan_cache_repair"]["factory"]["result"], "TEMPLATE")
        self.assertEqual(rows["render_still"]["factory"]["result"], "WRITE_SKIPPED")
        self.assertEqual(rows["plan_weld"]["workflow"], "model")
        self.assertEqual(rows["plan_weld"]["declared"], "model")
        self.assertEqual(rows["plan_clip_exchange"]["restore_from"], "data.receipt")
        self.assertIsNone(rows["plan_bake"]["declared"])

    def test_documentation_drift(self):
        real = bt.help
        for field, value in (("read_only", False), ("batch", False), ("restore", "scene"),
                             ("signature", "wrong")):
            def broken(name):
                row = real(name)
                if name == "scene":
                    row[field] = value
                return row
            with patch.object(bt, "help", broken), self.assertRaises(RuntimeError):
                audit.declarations()

    def test_all_plan_links_offline(self):
        with patch.dict("sys.modules", bpy=None), patch.object(bt, "call", side_effect=AssertionError("ran tool")):
            for name in audit.REPORTS | audit.EXECUTORS.keys():
                doc = bt.help(name)
                self.assertTrue(doc["read_only"] and doc["batch"])
                self.assertTrue(audit.valid_route(name, doc), name)
                if name in audit.REPORTS:
                    self.assertIsNone(doc["execute"])
                    self.assertIsNone(doc["restore"])
                else:
                    for target in (doc["execute"], doc["restore"]):
                        self.assertFalse(bt.help(target)["batch"])
                        self.assertFalse(bt.help(target)["read_only"])
                doc["restore"] = "changed"
                self.assertNotEqual(bt.help(name)["restore"], "changed")

    def test_missing_or_misleading_links(self):
        for field in ("execute", "restore", "restore_arg", "restore_from", "recovery_notes"):
            for name in ("plan_weld", "plan_export", "plan_clip_conform"):
                doc = bt.help(name)
                del doc[field]
                self.assertFalse(audit.valid_route(name, doc), (name, field))
        self.assertFalse(audit.valid_route("plan_weld", bt.help("plan_export")))
        self.assertFalse(audit.valid_route("plan_weld", bt.help("plan_clip_conform")))
        original = bt.help

        def broken(name):
            doc = original(name)
            if name == "plan_clip_exchange":
                doc["restore_from"] = "data.token"
            return doc

        with patch.object(bt, "help", broken), self.assertRaisesRegex(RuntimeError, "workflow plan_clip_exchange"):
            audit.declarations()

    def test_rejection_and_positive_are_distinct(self):
        expected = {k: code for code, names in audit.EXPECTED.items() for k in names.split()}
        def row(result):
            return dict(result=result, same=True, elapsed_ns=100, bytes=20, ready=None)
        samples = {k: row(v) for k, v in expected.items()}
        samples["scene"] = row("OK")
        entries = {k: dict(read_only=True, template=False) for k in samples}
        resolved = {k: row("OK") for k in audit.RESOLVED}
        resolved["plan_weld"]["ready"] = False
        r = audit.check_samples(entries, samples, resolved)
        self.assertEqual(r["positive"], 1+len(resolved))
        self.assertEqual(r["blocked_plans"], ["plan_weld"])
        for key, change in (("scene", dict(same=False)), ("curve", dict(result="HOST_ERROR")),
                            ("scene", dict(result="NOT_FOUND"))):
            bad = deepcopy(samples)
            bad[key].update(change)
            with self.assertRaises(RuntimeError):
                audit.check_samples(entries, bad, resolved)
        resolved.pop("weights")
        with self.assertRaises(RuntimeError):
            audit.check_samples(entries, samples, resolved)

    def test_invalid_scope(self):
        with self.assertRaises(RuntimeError):
            nine.review([Path.cwd()]*5)
        with self.assertRaises(RuntimeError):
            nine.review([])


class ConflictTests(unittest.TestCase):
    def test_poll_does_not_prove_execution(self):
        def attempt(active, outcome):
            before = dict(mode="OBJECT", active=active, selected=[active] if active else [])
            declared = dict(name="object.mode_set", registered=True, poll=bool(active))
            return dict(before=before, after=before.copy(), requested="EDIT", poll=bool(active), declared=declared,
                        result=outcome, message="EDIT not in OBJECT")
        rows = [attempt(None, "POLL_BLOCKED"), attempt("Camera", "TypeError"), attempt("Cube", "FINISHED")]
        rows[2]["after"]["mode"] = "EDIT_MESH"
        error = dict(code="WRONG_MODE", details=dict(case_index=0, tool="asset_check"))
        sample = dict(attempts=rows, returned=rows[2]["before"], rejected=error)
        self.assertEqual(conflicts.check_mode(sample)[1], "TypeError")
        rows[1]["result"] = "FINISHED"
        with self.assertRaises(RuntimeError):
            conflicts.check_mode(sample)

    def test_shared_owners_and_reopen(self):
        def state(names, count, sharing):
            return dict(names=list(names), count=count, sharing=sharing, users=[names.count(n) for n in names],
                        owners=[names.index(n) for n in names], vertices=[8]*4, points=[[0, 0, 0]]*4)
        base, split = state("aabb", 2, 4), state("xayb", 4, 0)
        joined, partial = state("xayy", 4, 2), state("aayy", 3, 4)
        r = dict(base=base, split=split, joined=joined, guarded=joined, partial=partial, protected=partial,
                 conflict="RESTORE_CONFLICT", retry="RESTORE_CONFLICT", consumed="UNKNOWN_RECOVERY",
                 restored=base, reopened=base, changed=dict(base, points=[[3, 0, 0]]*2+[[0, 0, 0]]*2))
        self.assertEqual(conflicts.check_shared(r), [4, 0, 2, 4, 4])
        for key, change in (("partial", base), ("reopened", partial), ("protected", base), ("changed", base)):
            with self.assertRaises(RuntimeError):
                conflicts.check_shared(dict(r, **{key: change}))
