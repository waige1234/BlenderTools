"""端到端回执关联检查。用小型虚拟清单区分文件秒数、复读误差及额外对照。"""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_variant_exchange_test as runner


FPS = 30/1.001


def channel():
    return dict(count=0, examples=[])


def clip(name, start, kind):
    return dict(name=name, kind=kind, action=name, scene_range=[start, start+8],
                action_range=[1, 9], off_grid=dict(pose=channel(), shape=channel()))


class VariantRunnerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        review = dict(fps=30, fps_base=1.001, fps_effective=FPS, branch_count=0, unequal_pairs=0, offset_root_count=0)
        plan = dict(format="GLB", guard="a", review=review, blockers=[], warnings=["CHECK_RECEIVER_FPS"],
                    clips=[clip("First", 1, "ACTIVE"), clip("Return", 11, "NLA")], receiver=dict(options={}))
        self.src = dict(case="RATE", format="GLB", plan=plan, ok=True, mode="export", pid=111, build="abc",
                        before=dict(snapshot=dict(samples=[])), readers=[], files={}, restored=True,
                        source=dict(sha256=sha256(runner.png()).hexdigest()))
        for name in ("First", "Return"):
            files = {"sample.glb": {"sha256": name}}
            self.src["files"][name+"/sample.glb"] = files["sample.glb"]
            for clock, rate in (("match", (30, 1.001)), ("default", (24, 1.))):
                reader = dict(name=name, clock=clock, pid=222+len(self.src["readers"]))
                self.src["readers"].append(reader)
                folder = self.root/("read-"+name+"-"+clock)
                folder.mkdir()
                runner._write(folder/"expected.json", dict(files=files, options={}, fps=FPS))
                timing = dict(container="GLB", source_fps=FPS, channels=[{}], animations=1, morph=1, issues=[],
                              unverified=["FPS_NOT_DECLARED"], fps=None, timecode_fps=None,
                              first_frame=1, last_frame=9, max_error_frames=0)
                data = dict(ok=True, pid=reader["pid"], mode="import", build="abc", format="GLB", case="RATE",
                            clip=name, clock=clock, options={}, files=files, timing=timing, import_rate=rate,
                            snapshot=dict(fps=FPS if clock == "match" else 24))
                if clock == "default":
                    data["seconds"] = dict(fps=24)
                runner._write(folder/"import.json", data)
        self.src["cleanup"] = dict(restored=True, removed=sorted(self.src["files"]))

    def change(self, edit, clock="match"):
        path = self.root/("read-Return-"+clock)/"import.json"
        data = json.loads(path.read_bytes())
        edit(data)
        path.write_text(json.dumps(data), encoding="utf8")

    def verify(self):
        def measured(src, dst, start, end):
            rate = dst["snapshot"]["fps"]
            return dict(received_fps=rate, time_max=0., issues=["FPS"] if rate == 24 else [],
                        integer=dict(root_max=0.), all=dict(root_max=0., peaks={}))
        with patch.object(runner, "measure", measured):
            return runner.verify(self.root, self.src)

    def test_default_comparison_is_separate(self):
        result = self.verify()
        self.assertTrue(result["faithful"])
        self.assertEqual(result["validation"]["Return"]["default"]["seconds"]["issues"], ["FPS"])
        self.assertEqual(runner.summary(result)["clips"]["Return"]["all"], {"root_max": 0.})

    def test_round_trip_can_mask_file_clock_error(self):
        for clock in ("match", "default"):
            self.change(lambda data: data["timing"].update(issues=["SAMPLE_TIME"], max_error_frames=.038), clock)
        result = runner.summary(self.verify())
        self.assertFalse(result["faithful"])
        self.assertEqual(result["clips"]["Return"]["read_issues"], [])
        self.assertEqual(result["clips"]["Return"]["file_issues"], ["SAMPLE_TIME"])

    def test_wrong_initial_rate_or_missing_seconds(self):
        self.change(lambda data: data.update(import_rate=[30, 1.001]), "default")
        with self.assertRaisesRegex(RuntimeError, "复读输入"):
            self.verify()
        self.change(lambda data: data.update(import_rate=[24, 1.]), "default")
        self.change(lambda data: data.pop("seconds"), "default")
        with self.assertRaisesRegex(RuntimeError, "时间对照"):
            self.verify()

    def test_reader_pairs_must_share_the_same_file(self):
        self.change(lambda data: data["files"]["sample.glb"].update(sha256="other"), "default")
        with self.assertRaisesRegex(RuntimeError, "复读输入"):
            self.verify()

    def test_no_unmeasured_recovery_claims(self):
        (self.root/"output").mkdir()
        with self.assertRaisesRegex(RuntimeError, "未清理"):
            self.verify()
        (self.root/"output").rmdir()
        self.src["readers"].pop()
        with self.assertRaisesRegex(RuntimeError, "缺少"):
            self.verify()
