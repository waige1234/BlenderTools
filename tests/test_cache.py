"""缓存计划的离线检查。"""

import ast
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _cache_disk as disk, _cache_preflight as plans
from BlenderTools._core import QueryError
from BlenderTools._plans import digest


def point(name="Fabric", **kwargs):
    row = dict(model="POINT_CACHE", name=name, index=0, frame_start=1, frame_end=3,
               frame_step=1, owner={"kind": "CLOTH", "object": {"uid": 1},
                                   "modifier": {"persistent_uid": 12, "show_viewport": True}},
               active=True, slot=0, other_scene=False, is_baked=False, use_external=False,
               use_disk_cache=True, filepath="", risks=[], entry=0)
    return dict(row, **kwargs)


class DiskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.blend = root/"test.blend"
        self.folder = root/"blendcache_test"
        self.target = self.folder/"Fabric_000001_00.bphys"

    def inspect(self, *rows, content=True):
        flags = [set() for _ in rows]
        result = disk.inspect(str(self.blend), rows, flags, inspect_content=content)
        return result, flags

    def test_missing_clean_directory(self):
        reports, flags = self.inspect(point())
        self.assertEqual(flags, [set()])
        self.assertFalse(self.folder.exists())
        self.assertEqual(reports[0]["present"], 0)

    def test_baked_absent(self):
        reports, flags = self.inspect(point(is_baked=True))
        self.assertEqual(flags[0], {"CACHE_FRAMES_MISSING"})
        self.assertEqual(reports[0]["missing_sample"], [1, 2, 3])

    def test_case_and_range(self):
        reports, flags = self.inspect(point(), point("fabric", frame_start=3), point(frame_start=4, frame_end=7),
                                      point(index=1))
        self.assertEqual(flags, [{"CACHE_PATH_COLLISION"}]*2+[set(), set()])
        self.assertEqual(reports[0]["conflicts"], [1])
        self.assertEqual(reports[1]["conflicts"], [0])

    def test_bad_name_index_or_range(self):
        for row in (point(""), point("../outside"), point(index=-1), point(frame_step=2),
                    point(frame_end=0), point(filepath="//other"), point(owner={"kind": "RIGID_WORLD"})):
            reports, flags = self.inspect(row)
            self.assertFalse(reports)
            self.assertIn("UNVERIFIED_LAYOUT", flags[0])

    def test_no_external_or_linked_scan(self):
        with patch.object(disk, "_directory", side_effect=AssertionError("access")):
            self.assertEqual(self.inspect(point(use_external=True))[1], [{"EXTERNAL_CACHE"}])
            self.assertIsNone(disk._layout(str(self.blend), point(), {"LINKED_OWNER"}))
            self.assertIsNone(disk._layout("", point(), set()))
            self.assertIsNone(disk._layout("//network/foo.blend", point(), set()))
            self.assertEqual(self.inspect(point(use_disk_cache=False)), ({}, [set()]))

    def test_file_instead_of_directory(self):
        self.folder.write_bytes(b"kept")
        self.assertIn("UNVERIFIED_CACHE_PATH", self.inspect(point())[1][0])
        self.assertEqual(self.folder.read_bytes(), b"kept")

    def test_collision_and_header(self):
        self.folder.mkdir()
        self.target.write_bytes(b"unrelated")
        reports, flags = self.inspect(point())
        self.assertEqual(reports[0]["missing_sample"], [2, 3])
        self.assertTrue({"UNBAKED_DISK_FILES_AT_RISK", "CACHE_FILES_PRESENT", "BAD_CACHE_HEADER"} <= flags[0])
        self.assertEqual(self.target.read_bytes(), b"unrelated")

    def test_header_rejected_only_when_requested(self):
        self.folder.mkdir()
        self.target.write_bytes(b"x"*64)
        with patch.object(disk, "file_hash", side_effect=AssertionError("content")):
            self.assertNotIn("BAD_CACHE_HEADER", self.inspect(point(), content=False)[1][0])
        self.assertIn("BAD_CACHE_HEADER", self.inspect(point())[1][0])

    def test_same_size_and_clock(self):
        self.folder.mkdir()
        self.target.write_bytes(b"BPHYSICS"+b"a"*40)
        stamp = self.target.stat()
        before = self.inspect(point())[0][0]["signature"]
        self.target.write_bytes(b"BPHYSICS"+b"b"*40)
        os.utime(self.target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertNotEqual(before, self.inspect(point())[0][0]["signature"])

    def test_directory_and_content_limits(self):
        self.folder.mkdir()
        self.target.write_bytes(b"BPHYSICS"+b"a"*40)
        with patch.object(disk, "MAX_BYTES", 32):
            self.assertIn("CACHE_SCAN_LIMIT", self.inspect(point())[1][0])
        self.assertIn("CACHE_SCAN_LIMIT", self.inspect(point(frame_end=5000))[1][0])

    def test_time_budget_propagates(self):
        with patch.object(disk, "_directory", side_effect=QueryError("TIMEOUT", "stop")):
            with self.assertRaises(QueryError):
                self.inspect(point())


class PlanTests(unittest.TestCase):
    def test_contract(self):
        for tool in ("plan_cache_impact", "plan_cache_invalidation"):
            meta = bt.help(tool)
            self.assertTrue(meta["batch"] and meta["read_only"])
            self.assertIsNone(meta["execute"])
            self.assertFalse(meta["writes_files"] or meta["advances_time"] or meta["bakes"])

    def test_preflight(self):
        cases = [dict(limit=0), dict(offset=True), dict(inspect_content=1)]
        for tool in ("plan_cache_impact", "plan_cache_invalidation"):
            for args in cases:
                reply = bt.batch([{"tool": "scene"}, {"tool": tool, "args": args}])
                self.assertEqual((reply["phase"], reply["completed"]), ("preflight", 0))
        for args in (dict(object_uid=5), dict(modifier_uid=1), dict(slot=True), dict(slot=-1),
                     dict(object_uid=True, modifier_uid=3), dict(object_uid=1, modifier_uid=0)):
            self.assertEqual(bt.plan_cache_impact(**args)["error"]["code"], "INVALID_ARGUMENT")

    def test_freeze_baseline(self):
        value = dict(scope="a", groups={"flags": "b"}, digest=digest(["a", {"flags": "b"}]))
        frozen = plans._baseline(value)
        value["groups"].clear()
        self.assertTrue(frozen["groups"])
        for bad in (value, [], {}, "token"):
            self.assertEqual(bt.plan_cache_invalidation(baseline=bad)["error"]["code"], "INVALID_ARGUMENT")

    def test_empty_and_ambiguous(self):
        self.assertEqual(plans._impact([], [], None, None, None)["blockers"], ["NO_TARGET"])
        result = plans._impact([point(), point(entry=1)], [], 1, 12, None)
        self.assertEqual(result["blockers"], ["AMBIGUOUS_TARGET"])

    def test_roles(self):
        rows = [point(owner={"kind": "RIGID_WORLD"}), point(entry=1),
                point(entry=2, active=False, slot=1), point(entry=3, other_scene=True),
                point(entry=4, model="NODE_BAKE")]
        report = plans._impact(rows, [], None, None, None)
        self.assertEqual(report["collateral_count"], 1)
        self.assertEqual(rows[1]["potential_effect"], "BAKE_RISK")
        self.assertEqual([r["role"] for r in rows[2:]], ["INACTIVE_SLOT", "OTHER_SCENE_DISK", "SEPARATE_NODE_CACHE"])
        self.assertFalse(plans._impact(rows, [], 1, 12, None)["in_place_allowed"])
        self.assertEqual(rows[0]["potential_effect"], "EVALUATION_RISK")
        self.assertIn("INACTIVE_TARGET", plans._impact(rows, [], 1, 12, 1)["blockers"])

    def test_cross_scene_collision(self):
        rows = [point(), point(other_scene=True, entry=1, risks=["CACHE_PATH_COLLISION"])]
        result = plans._impact(rows, ["FLUID"], 1, 12, None)
        self.assertEqual(result["blockers"], ["CACHE_PATH_COLLISION", "UNSUPPORTED_SYSTEM"])

    def test_read_only(self):
        for module in (plans, disk):
            tree = ast.parse(Path(module.__file__).read_text("utf8"))
            attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertFalse(attrs & {"ops", "frame_set", "unlink", "write_bytes", "rename", "mkdir",
                                      "free_bake", "evaluated_depsgraph_get", "replace"})
