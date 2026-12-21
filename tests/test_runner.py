"""离线检查实机验收工具的目录和文件归属保护。"""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_blender_test as runner


class RunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.names = ("baseline.blend", "twin.blend")
        self.result = {"files": {}}
        for name in self.names:
            (self.folder / name).write_bytes(name.encode())
            self.result["files"][name] = hashlib.sha256(name.encode()).hexdigest()
        (self.folder / "result.json").write_text("{}", encoding="utf-8")

    def test_existing_output_rejected_before_launch(self):
        with patch.object(runner.subprocess, "Popen") as launch:
            with self.assertRaises(FileExistsError):
                runner.run(Path(__file__), self.folder)
            launch.assert_not_called()

    def test_invalid_process_deadline_rejected_before_creating_directory(self):
        output = self.folder / "new"
        with patch.object(runner.subprocess, "Popen") as launch:
            for value in (None, False, 0, 0.5, 3601):
                with self.assertRaises(ValueError):
                    runner.run(Path(__file__), output, phase="curve", timeout=value)
            self.assertFalse(output.exists())
            launch.assert_not_called()

    def test_changed_file_retains_entire_pair(self):
        self.assertEqual(len(runner.verify_files(self.folder, self.result)), 2)
        (self.folder / self.names[1]).write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result)
        self.assertTrue(all((self.folder / name).is_file() for name in self.names))

    def test_animation_requires_its_own_reopen_copy(self):
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="animation")
        (self.folder / "twin.blend").rename(self.folder / "animation.blend")
        self.result["files"]["animation.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="animation")), 2)
        (self.folder / "animation.blend").write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="animation")

    def test_support_ik_has_its_own_sample(self):
        (self.folder / "twin.blend").rename(self.folder / "ik.blend")
        self.result["files"]["ik.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="support_ik")), 2)
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="adaptive_support")

    def test_adaptive_support_does_not_replace_fixed_sample(self):
        (self.folder / "twin.blend").rename(self.folder / "adaptive.blend")
        self.result["files"]["adaptive.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="adaptive_support")), 2)
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="support_edit")

    def test_support_edit_requires_its_own_copy(self):
        (self.folder / "twin.blend").rename(self.folder / "support.blend")
        self.result["files"]["support.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="support_edit")), 2)
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="retarget_transfer")

    def test_retarget_transfer_rejects_read_only_sample(self):
        (self.folder / "twin.blend").rename(self.folder / "transfer.blend")
        self.result["files"]["transfer.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="retarget_transfer")), 2)
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="retarget")

    def test_retarget_requires_its_own_sample(self):
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="retarget")
        (self.folder / "twin.blend").rename(self.folder / "retarget.blend")
        self.result["files"]["retarget.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="retarget")), 2)

    def test_nla_edit_requires_edited_sample(self):
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="nla_edit")
        (self.folder / "twin.blend").rename(self.folder / "nla.blend")
        self.result["files"]["nla.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="nla_edit")), 2)

    def test_keyframe_edit_requires_edited_sample(self):
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="keyframe_edit")
        (self.folder / "twin.blend").rename(self.folder / "edited.blend")
        self.result["files"]["edited.blend"] = self.result["files"].pop("twin.blend")
        self.assertEqual(len(runner.verify_files(self.folder, self.result, phase="keyframe_edit")), 2)
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase="animation")

    def test_phase_two_accepts_only_its_own_file_set(self):
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase=2)
        (self.folder / "twin.blend").unlink()
        del self.result["files"]["twin.blend"]
        self.assertEqual(runner.verify_files(self.folder, self.result, phase=2),
                         [self.folder / "baseline.blend"])
        self.assertEqual(runner.verify_files(self.folder, self.result, phase="modeling"),
                         [self.folder / "baseline.blend"])
        self.assertEqual(runner.verify_files(self.folder, self.result, phase="repair"),
                         [self.folder / "baseline.blend"])
        self.assertEqual(runner.verify_files(self.folder, self.result, phase="uv"),
                         [self.folder / "baseline.blend"])
        for phase in ("curve", "sculpt", "sculpt_modes", "rig", "skin", "weight_edit", "shape",
                      "pose_edit", "constraint_edit"):
            self.assertEqual(runner.verify_files(self.folder, self.result, phase=phase),
                             [self.folder / "baseline.blend"])
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result, phase=1)

    def test_unexpected_path_or_receipt_is_rejected(self):
        extra = self.folder / "extra"
        extra.touch()
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result)
        extra.unlink()
        self.result["files"]["../unknown"] = ""
        with self.assertRaises(RuntimeError):
            runner.verify_files(self.folder, self.result)


if __name__ == "__main__":
    unittest.main()
