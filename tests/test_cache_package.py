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


class PackageFixture(unittest.TestCase):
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


class PackageTests(PackageFixture):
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


class SlotTests(PackageFixture):
    def setUp(self):
        super().setUp()
        one = {k: self.m[k] for k in packages._OWNER | {"frames"}}
        one.update(active=True, outdated=False)
        two = dict(one, slot=0, name="Cloth", index=1, active=False, outdated=True,
                   frame_start=8, frame_end=8, frames=[sha256(frame(8)).hexdigest()])
        self.m = {k: self.m[k] for k in packages._COMMON}
        self.m.update(format=packages.SLOTS_FORMAT, slots=[one, two])
        for row in self.m["slots"]:
            row["slot_id"] = packages._slot_id(self.m["scene"], row)
        self.m["digest"] = digest(self.m)
        self.a, self.b = one["slot_id"], two["slot_id"]
        self.args.update(manifest=self.m, slot_ids=[self.a])
        self.path = Path("blendcache_sim")/disk.filename(two, 8)
        (self.donor/self.path).write_bytes(frame(8))

    def test_ownership_and_paging(self):
        report = self.inspect(self.src, offset=2, limit=1)
        self.assertEqual(report["items"][0]["slot_id"], self.b)
        self.assertEqual([x["errors"] for x in report["slots"]], [2, 1])
        self.assertEqual(report["checked_frames"], 4)
        self.assertTrue(self.inspect(self.donor)["complete"])

    def test_selection_required(self):
        for invalid in (None, True, [], self.a, [0], [self.a, self.a], [self.a, "unknown"]):
            self.error(bt.plan_cache_repair(**dict(self.args, slot_ids=invalid)), "INVALID_ARGUMENT")

    def test_invalid_slot_ownership(self):
        for changes in (dict(slot=1), dict(active=True), dict(name="../path"), dict(vertices=12),
                        dict(index=False), dict(slot_id="0"*64), dict(outdated=1),
                        dict(name="CLOTH", index=0, frame_start=3, frame_end=3)):
            m = deepcopy(self.m)
            row = m["slots"][1]
            row.update(changes)
            if "slot" in changes:
                row["slot_id"] = packages._slot_id(m["scene"], row)
            del m["digest"]
            m["digest"] = digest(m)
            self.error(bt.cache_package(directory=str(self.src), manifest=m), "INVALID_ARGUMENT")

    def test_global_budget(self):
        for module, attr, limit in ((disk, "MAX_FILES", 3), (packages, "MAX_SLOTS", 1)):
            with patch.object(module, attr, limit):
                self.error(bt.cache_package(directory=str(self.src), manifest=self.m), "INVALID_ARGUMENT")

    def test_projected_size(self):
        (self.src/self.path).write_bytes(frame(9)+b"extra")
        with patch.object(disk, "MAX_BYTES", sum(map(len, contents(self.donor).values()))):
            self.assertEqual(self.plan()["blockers"], ["PACKAGE_LIMIT"])

    def test_partial_restore(self):
        plan = self.plan()
        self.assertEqual([x["selected"] for x in plan["slots"]], [True, False])
        result = self.ok(bt.repair_cache_copy(plan=json.loads(json.dumps(plan))))
        self.assertEqual((result["repaired"], result["remaining"], result["complete"]), (2, 1, False))
        self.assertFalse((self.out/self.path).exists())
        self.assertEqual(self.inspect(self.out)["total"], 1)
        self.ok(bt.restore_cache_copy(token=result["recovery"]))
        self.assertEqual(contents(self.src), contents(self.out))

    def test_both_slots(self):
        plan = self.plan(slot_ids=[self.b, self.a])
        self.assertEqual((plan["count"], plan["remaining"]), (3, 0))
        result = self.ok(bt.repair_cache_copy(plan=plan))
        self.assertTrue(result["complete"])
        self.assertEqual(contents(self.out), contents(self.donor))
        self.ok(bt.restore_cache_copy(token=result["recovery"]))
        self.assertEqual(contents(self.src), contents(self.out))

    def test_selected_healthy(self):
        (self.src/self.path).write_bytes(frame(8))
        self.assertEqual(self.plan(slot_ids=[self.b])["blockers"], ["NOTHING_TO_REPAIR"])

    def test_unselected_donor_damage(self):
        (self.donor/self.path).write_bytes(frame(7))
        self.assertEqual(self.plan()["blockers"], ["DONOR_MISMATCH"])

    def test_unselected_appears_after_plan(self):
        plan = self.plan()
        (self.src/self.path).write_bytes(frame(8))
        self.error(bt.repair_cache_copy(plan=plan), "STALE_PLAN")
        self.assertFalse(self.out.exists())

    def test_changed_selection(self):
        plan = self.plan()
        plan["args"]["slot_ids"] = [self.b]
        self.error(bt.repair_cache_copy(plan=plan), "STALE_PLAN")
        self.assertFalse(self.out.exists())

    def test_unselected_changed_before_restore(self):
        (self.src/self.path).write_bytes(frame(7))
        token = self.run_repair()
        self.assertEqual((self.out/self.path).read_bytes(), frame(7))
        (self.out/self.path).write_bytes(frame(6))
        guard = contents(self.out)
        self.error(bt.restore_cache_copy(token=token), "RESTORE_CONFLICT")
        self.assertEqual(contents(self.out), guard)
