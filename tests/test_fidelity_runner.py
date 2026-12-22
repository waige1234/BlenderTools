"""离线核验原采样与加密采样、两段动作、三种接收时钟的关联与保真判定。"""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_fidelity_test as runner


FPS = 30/1.001


def timing(start, n, shift=0):
    times = [(i/n+shift)/FPS for i in range(start*n, (start+8)*n+1)]
    info = dict(container="GLB", animations=1, morph=1, fps=None, timecode_fps=None)
    return runner._TIMING._report(info, [("B", "translation", times), ("K", "weights", times)],
                                  start*n, (start+8)*n, FPS*n)


def bindings(data):
    src, dst = dict(uid=31, name="Action"), dict(uid=41, name="Action.001")
    owners = []
    data["initial"]["actions"] = [src["name"]]
    data["corrected"]["actions"] = [src["name"], dst["name"]]
    for key, kind, uid in (("rig_clips", "OBJECT", 7), ("mesh_clips", "SHAPE_KEYS", 9)):
        owners.append(dict(owner_uid=uid, action_uid=src["uid"], slot_handle=uid+100))
        active = dict(owner_kind=kind, owner=dict(uid=uid), slot=dict(handle=uid+100), action=src,
                      kind="ACTIVE", disabled=False)
        nla = dict(active, kind="NLA", disabled=True, track_mute=True, track_solo=False, other_solo=False)
        report = dict(total=2, active_total=1, nla_total=1, disabled_total=1, action_total=1,
                      truncated=False, items=[active, nla])
        data["initial"][key] = report
        data["corrected"][key] = dict(report, action_total=2, items=[dict(active, action=dst), nla])
    data["plan"]["timing"].update(owners=owners, actions=1)


def fixture(folder):
    review = dict(fps=30, fps_base=1.001, fps_effective=FPS, branch_count=1, unequal_pairs=2, offset_root_count=1)
    src = dict(ok=True, mode="export", case="COMBINED", format="GLB", build="abc", pid=100, restored=True,
               source=dict(sha256=sha256(runner.png()).hexdigest()), readers=[], outputs={},
               before=dict(snapshot=dict(samples=[])))
    for profile, n in (("raw", 1), ("dense", 4)):
        warnings = ["CHECK_BONE_TAILS", "CHECK_ROOT_OFFSET", "CHECK_RECEIVER_FPS"]
        plan = dict(format="GLB", guard="a", review=review, blockers=[], warnings=warnings, clips=[],
                    receiver=dict(options={}))
        output = src["outputs"][profile] = dict(plan=plan, files={})
        if n == 4:
            plan.update(subdivisions=n, reference=dict(lengths={"end": 1.1}, shape_animated=True))
            output["handoffs"] = {}
        else:
            warnings.append("CLIP_KEYS_OFF_GRID")
        for name, start, kind, peak in (("First", 1, "ACTIVE", 4.25), ("Return", 11, "NLA", 14.75)):
            grid = {}
            for key, count in (("pose", 4), ("shape", 1)):
                keys = [] if n == 4 else [dict(scene_frame=peak)]*count
                grid[key] = dict(count=len(keys), examples=keys)
            clip = dict(name=name, kind=kind, action=name, slot=1, scene_range=[start, start+8], action_range=[1, 9],
                        off_grid=grid, file_range=[start*n, (start+8)*n], sample_count=8*n+1)
            plan["clips"].append(clip)
            fingerprint = sha256((name+profile).encode()).hexdigest()
            files = {"sample.glb": dict(sha256=fingerprint, size=127)}
            output["files"][name+"/sample.glb"] = files["sample.glb"]
            handoff = None
            if n == 4:
                meta = dict(plan["reference"], format="GLB", files={"sample.glb": fingerprint}, name=name,
                            fps=30, fps_base=1.001, start=start, end=start+8, subdivisions=n)
                handoff = output["handoffs"][name] = dict(meta=meta, digest=runner._digest(meta))
            for clock, rate in (("24", (24, 1.)), ("match", (30, 1.001)), ("60", (60, 1.))):
                reader = dict(name=name, profile=profile, clock=clock, pid=101+len(src["readers"]))
                src["readers"].append(reader)
                sub = folder/("read-"+profile+"-"+name+"-"+clock)
                sub.mkdir()
                runner._write(sub/"expected.json", dict(files=files, options={}, handoff=handoff, fps=FPS))
                current = rate[0]/rate[1]
                data = dict(reader, ok=True, mode="import", build="abc", format="GLB", import_rate=rate,
                            files=files, options={}, timing=timing(start, n),
                            initial=dict(received_fps=current, time_max=0, issues=["MOTION_ROOT"]))
                if n == 4:
                    request = dict(fps=rate[0], fps_base=rate[1], handoff=handoff)
                    conform = dict(policy="CONFORM_CLIP", request=request, guard="b", files=runner._digest(files),
                                   background=True, timing=dict(count=33, source_range=[start, start+8],
                                                                target_rate=current))
                    data.update(plan=conform, restored=True, guards=dict(preview=True, stale=True, conflict=True,
                                                                        replay=True, direction=True),
                                corrected=dict(received_fps=current, time_max=0, issues=["FPS"] if current != FPS else []))
                    bindings(data)
                runner._write(sub/"import.json", data)
        output["cleanup"] = dict(restored=True, removed=sorted(output["files"]))
    return src


class FidelityRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = fixture(self.root)
        mock = patch.object(runner, "measure", lambda src, dst, start, end:
                            {k: dst[k] for k in ("received_fps", "time_max", "issues")})
        mock.start()
        self.addCleanup(mock.stop)

    def change(self, edit, clock="match", profile="dense", stem="import"):
        path = self.root/("read-"+profile+"-Return-"+clock)/(stem+".json")
        data = json.loads(path.read_bytes())
        edit(data)
        path.write_text(json.dumps(data), encoding="utf8")

    def verify(self):
        return runner.verify(self.root, self.src)

    def test_keeps_losses_and_accepts_target_fps(self):
        result = self.verify()
        self.assertTrue(result["faithful"])
        self.assertEqual(len(result["processes"]), 13)
        row = result["validation"]["Return"]["60"]
        self.assertEqual(row["raw"]["initial"]["issues"], ["MOTION_ROOT"])
        self.assertEqual(row["dense"]["corrected"]["issues"], ["FPS"])
        self.change(lambda d: d["corrected"]["issues"].append("MOTION_TAIL"), clock="60")
        self.assertFalse(self.verify()["faithful"])

    def test_only_active_copy_measured_without_mutating_import(self):
        path = self.root/"read-dense-Return-match"/"import.json"
        data = json.loads(path.read_bytes())
        for key in ("rig_clips", "mesh_clips"):
            report = runner._active_view(data)[key]
            self.assertEqual(report["action_total"], 1)
            self.assertEqual([i["action"]["uid"] for i in report["items"]], [41])
        self.assertEqual(data, json.loads(path.read_bytes()))

    def test_unmuted_changed_or_unrelated_nla_rejected(self):
        path = self.root/"read-dense-Return-match"/"import.json"
        for change in (dict(track_mute=False), dict(disabled=False), dict(track_solo=True),
                       dict(action=dict(uid=51, name="other"))):
            data = json.loads(path.read_bytes())
            for stage in ("initial", "corrected"):
                data[stage]["mesh_clips"]["items"][1].update(change)
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, "NLA"):
                runner._active_view(data)
        self.change(lambda d: d["corrected"]["rig_clips"]["items"][1].update(influence=.5))
        with self.assertRaisesRegex(RuntimeError, "原件"):
            self.verify()

    def test_active_copy_slot_or_shared_identity_mismatch(self):
        path = self.root/"read-dense-Return-match"/"import.json"
        for change in (dict(slot=dict(handle=109)), dict(action=dict(uid=31, name="Action")),
                       dict(action=dict(uid=42, name="Action.002"))):
            data = json.loads(path.read_bytes())
            data["corrected"]["rig_clips"]["items"][0].update(change)
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                runner._active_view(data)
        self.change(lambda d: d["corrected"]["actions"].append("unrelated"))
        with self.assertRaisesRegex(RuntimeError, "副本身份"):
            self.verify()

    def test_file_time_in_source_frames(self):
        for clock in ("match", "24", "60"):
            self.change(lambda d: d.update(timing=timing(11, 4, .125)), clock)
        result = self.verify()
        self.assertFalse(result["faithful"])
        self.assertAlmostEqual(result["timing"]["Return"]["dense"]["max_error_frames"], .125)
        self.change(lambda d: d["timing"].update(max_error_frames=0))
        with self.assertRaisesRegex(RuntimeError, "时间读数|采样报告"):
            self.verify()

    def test_unpaired_initial_seconds_or_wrong_target(self):
        self.change(lambda d: d["initial"].update(time_max=.001), profile="raw")
        with self.assertRaisesRegex(RuntimeError, "初始秒数"):
            self.verify()
        self.change(lambda d: d["initial"].update(time_max=0), profile="raw")
        self.change(lambda d: d["corrected"].update(received_fps=24))
        with self.assertRaisesRegex(RuntimeError, "最终速率"):
            self.verify()

    def test_changed_import_rate_or_manifest(self):
        self.change(lambda d: d.update(import_rate=[24, 1.]))
        with self.assertRaisesRegex(RuntimeError, "复读输入"):
            self.verify()
        self.change(lambda d: d.update(import_rate=[30, 1.001]))
        self.change(lambda d: d["files"]["sample.glb"].update(sha256="other"), stem="expected")
        with self.assertRaisesRegex(RuntimeError, "复读输入"):
            self.verify()

    def test_invalid_plan_or_handoff(self):
        self.change(lambda d: d["plan"]["request"].update(fps=60))
        with self.assertRaisesRegex(RuntimeError, "接收方案"):
            self.verify()
        self.src["outputs"]["dense"]["handoffs"]["First"]["meta"]["start"] = 2
        with self.assertRaisesRegex(RuntimeError, "交接记录"):
            self.verify()

    def test_missing_protection_reader_or_cleanup(self):
        self.change(lambda d: d["guards"].update(conflict=False))
        with self.assertRaisesRegex(RuntimeError, "保护或恢复"):
            self.verify()
        self.src["readers"].pop()
        with self.assertRaisesRegex(RuntimeError, "对照不完整"):
            self.verify()
        (self.root/"dense").mkdir()
        with self.assertRaisesRegex(RuntimeError, "未清理"):
            self.verify()

    def test_run_records_reproducible_receipt_and_rejects_reuse(self):
        def stage(exe, root, mode, fmt, step, timeout, *, variant):
            self.assertEqual((mode, fmt, step, timeout, variant), ("export", "GLB", 1, 1200, "FIDELITY:ALL"))
            self.assertTrue((root/"assets").is_dir() and (root/"start.json").is_file())
            return fixture(root), 123

        target = self.root/"another"
        with patch.object(runner, "_stage", stage):
            result = runner.run(Path(__file__), target, "GLB")
            self.assertEqual(result, json.loads((target/"receipt.json").read_bytes()))
            self.assertEqual(json.loads((target/"elapsed.json").read_bytes()), {"ms": 123})
            with self.assertRaises(FileExistsError):
                runner.run(Path(__file__), target, "GLB")
