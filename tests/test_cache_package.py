"""用小型独立目录验证缓存包校验、事务和故障补偿。"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _cache_package as packages, _cache_repair as repair, _cache_disk as disk
from BlenderTools._plans import digest


def frame(i):
    return struct.pack("<8sIII", b"BPHYSICS", 65538, 4, 22)+bytes([i])*24


def contents(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class PackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for context in (patch.dict(sys.modules, {"bpy": None}), patch.object(repair, "_records", {})):
            context.start()
            self.addCleanup(context.stop)
        self.root = Path(tmp.name).resolve()
        self.src, self.donor, self.out = [self.root/k for k in ("damaged", "good", "new")]
        self.m = dict(format=packages.FORMAT, blend="sim.blend", build="test", scene="Scene",
                      object="Sheet", modifier="Cloth", name="Cloth", index=0, slot=1,
                      vertices=4, frame_start=1, frame_end=3, blend_sha256=sha256(b"sample").hexdigest(),
                      frames=[sha256(frame(i)).hexdigest() for i in range(1, 4)])
        self.m["digest"] = digest(self.m)
        for folder in (self.src, self.donor):
            (folder/"blendcache_sim").mkdir(parents=True)
            (folder/"sim.blend").write_bytes(b"sample")
            for i in range(1, 4):
                if folder == self.src and i == 1:
                    continue
                self.file(folder, i).write_bytes(frame(9 if folder == self.src and i == 2 else i))
        self.args = dict(source=str(self.src), donor=str(self.donor), output_dir=str(self.out), manifest=self.m)

    def file(self, folder, i):
        return folder/"blendcache_sim"/disk.filename(self.m, i)

    def ok(self, reply):
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, reply, code):
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"]["code"], code, reply)
        return reply["error"].get("details", {})

    def inspect(self, folder, **args):
        return self.ok(bt.cache_package(directory=str(folder), manifest=self.m, **args))

    def plan(self, **kwargs):
        return self.ok(bt.plan_cache_repair(**dict(self.args, **kwargs)))

    def run_repair(self):
        return self.ok(bt.repair_cache_copy(plan=self.plan()))["recovery"]

    def test_pages(self):
        self.assertTrue(self.inspect(self.donor)["complete"])
        page = self.inspect(self.src, limit=1)
        self.assertEqual((page["next_offset"], page["total"], page["checked_frames"]), (1, 2, 3))
        self.assertEqual(page["items"][0]["reason"], "MISSING")
        self.assertEqual(self.inspect(self.src, offset=1)["items"][0]["reason"], "CONTENT_MISMATCH")
        self.assertFalse(self.inspect(self.src, offset=12)["complete"])

    def test_batched_read(self):
        report = bt.batch([dict(tool="cache_package", args=dict(directory=str(self.src), manifest=self.m)),
                           dict(tool="plan_cache_repair", args=self.args)])
        self.assertTrue(report["ok"])
        self.assertFalse(self.out.exists())
        for tool in ("repair_cache_copy", "restore_cache_copy"):
            self.assertEqual(bt.batch([dict(tool=tool)])["error"]["code"], "WRITE_IN_BATCH")

    def test_path_injection_and_limits(self):
        for k, v in (("blend", "../sim.blend"), ("name", "../name"), ("frame_end", 990000),
                     ("vertices", False), ("index", -1), ("slot", True), ("frames", ["0"*64])):
            m = dict(self.m, **{k: v})
            del m["digest"]
            m["digest"] = digest(m)
            self.error(bt.cache_package(directory=str(self.src), manifest=m), "INVALID_ARGUMENT")

    def test_changed_manifest(self):
        m = deepcopy(self.m)
        m["frames"][0] = "0"*64
        self.error(bt.cache_package(directory=str(self.src), manifest=m), "INVALID_ARGUMENT")

    def test_no_repair_needed(self):
        self.file(self.src, 1).write_bytes(frame(1))
        self.file(self.src, 2).write_bytes(frame(2))
        self.assertEqual(self.plan()["blockers"], ["NOTHING_TO_REPAIR"])

    def test_project_mismatch(self):
        (self.src/"sim.blend").write_bytes(b"another")
        self.assertIn("PROJECT_MISMATCH", self.plan()["blockers"])
        self.error(bt.repair_cache_copy(plan=self.plan()), "REPAIR_BLOCKED")
        self.assertFalse(self.out.exists())

    def test_extra_directory_or_file(self):
        (self.src/"extra").mkdir()
        (self.src/"blendcache_sim"/"x").write_bytes(b"other")
        self.assertEqual(self.plan()["blockers"], ["EXTRA_ROOT_ENTRY", "EXTRA_CACHE_ENTRY"])

    def test_headers(self):
        for data in (b"", frame(1)[:20], b"A"*33, struct.pack("<8sIII", b"BPHYSICS", 1, 4, 22)+b"x",
                     struct.pack("<8sIII", b"BPHYSICS", 2, 6, 22)+b"x"):
            self.file(self.src, 2).write_bytes(data)
            self.assertEqual(self.inspect(self.src)["items"][1]["reason"], "INVALID_HEADER")

    def test_fully_missing_directory(self):
        empty = self.root/"empty"
        empty.mkdir()
        (empty/"sim.blend").write_bytes(b"sample")
        plan = self.plan(source=str(empty))
        token = self.ok(bt.repair_cache_copy(plan=plan))["recovery"]
        self.ok(bt.restore_cache_copy(token=token))
        self.assertEqual([x.name for x in self.out.iterdir()], ["sim.blend"])

    def test_wrong_donor(self):
        self.file(self.donor, 2).write_bytes(frame(5))
        self.assertEqual(self.plan()["blockers"], ["DONOR_MISMATCH"])
        self.error(bt.repair_cache_copy(plan=self.plan()), "REPAIR_BLOCKED")

    def test_stale_and_tampered_plan(self):
        plan = self.plan()
        self.error(bt.repair_cache_copy(plan=dict(plan, count=1)), "STALE_PLAN")
        self.file(self.src, 3).write_bytes(frame(6))
        self.error(bt.repair_cache_copy(plan=plan), "STALE_PLAN")
        self.assertFalse(self.out.exists())

    def test_reject_overlap(self):
        for out in (self.src/"new", self.donor, self.root):
            self.error(bt.plan_cache_repair(**dict(self.args, output_dir=str(out))), "OVERLAPPING_PACKAGES")

    def test_reject_late_occupant(self):
        plan = self.plan()
        self.out.mkdir()
        (self.out/"other").write_bytes(b"external")
        self.error(bt.repair_cache_copy(plan=plan), "UNSAFE_OUTPUT")
        self.assertEqual((self.out/"other").read_bytes(), b"external")

    def test_limit(self):
        with patch.object(disk, "MAX_BYTES", 32):
            self.error(bt.cache_package(directory=str(self.src), manifest=self.m), "PACKAGE_LIMIT")

    def test_round_trip(self):
        inputs = contents(self.root)
        plan = json.loads(json.dumps(self.plan()))
        result = self.ok(bt.repair_cache_copy(plan=plan))
        self.assertEqual(contents(self.out), contents(self.donor))
        self.assertEqual(result["repaired"], 2)
        stable = self.file(self.out, 3)
        identity = stable.stat()
        self.ok(bt.restore_cache_copy(token=result["recovery"]))
        self.assertEqual(contents(self.out), contents(self.src))
        self.assertEqual(identity.st_ino, stable.stat().st_ino)
        self.assertEqual(identity.st_mtime_ns, stable.stat().st_mtime_ns)
        for path, data in inputs.items():
            self.assertEqual((self.root/path).read_bytes(), data)
        self.error(bt.restore_cache_copy(token=result["recovery"]), "UNKNOWN_RECOVERY")

    def test_conflict_untouched(self):
        token = self.run_repair()
        extra = self.out/"blendcache_sim"/"note"
        extra.write_bytes(b"keep")
        with patch.object(repair, "_remove", side_effect=AssertionError("early mutation")):
            self.error(bt.restore_cache_copy(token=token), "RESTORE_CONFLICT")
        self.assertEqual(extra.read_bytes(), b"keep")
        extra.rename(self.root/"note")
        self.ok(bt.restore_cache_copy(token=token))

    def test_replaced_file(self):
        token = self.run_repair()
        path = self.file(self.out, 3)
        path.rename(self.root/"saved")
        path.write_bytes(frame(3))
        self.error(bt.restore_cache_copy(token=token), "RESTORE_CONFLICT")
        self.assertEqual(contents(self.out), contents(self.donor))

    def test_cancel_cleanup(self):
        with patch.object(repair, "_put", side_effect=KeyboardInterrupt):
            details = self.error(bt.repair_cache_copy(plan=self.plan()), "CANCELLED")
        self.assertTrue(details["cleaned"])
        self.assertFalse(self.out.exists())

    def test_write_failure(self):
        put = repair._put

        def fail(record, path, data):
            if path == self.file(self.out, 2):
                raise OSError("injected")
            put(record, path, data)

        with patch.object(repair, "_put", fail):
            details = self.error(bt.repair_cache_copy(plan=self.plan()), "REPAIR_FAILED")
        self.assertTrue(details["cleaned"])
        self.assertFalse(self.out.exists())

    def test_restore_compensation(self):
        token = self.run_repair()
        put = repair._put

        def fail(record, path, data):
            if data == frame(9):
                raise OSError("injected")
            put(record, path, data)

        with patch.object(repair, "_put", fail):
            self.error(bt.restore_cache_copy(token=token), "RESTORE_INTERRUPTED")
        self.assertEqual(contents(self.out), contents(self.donor))
        self.ok(bt.restore_cache_copy(token=token))
        self.assertEqual(contents(self.out), contents(self.src))
