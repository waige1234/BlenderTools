"""文件交换验收运行器的路径、文件身份和数值失败保护。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_exchange_test as runner


class ExchangeRunner(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.main = self.assets / "sample.gltf"
        self.buffer = self.assets / "sample.bin"
        self.main.write_bytes(b"{}")
        self.buffer.write_bytes(b"mesh")

    def test_no_launch_for_existing_output_or_unsupported_rate(self):
        with patch.object(runner, "_stage") as stage:
            with self.assertRaises(FileExistsError):
                runner.run(Path(__file__), self.root, "GLB")
            for options in (dict(rate=30), dict(step=.5), dict(step=True), dict(timeout=0),
                            dict(step=2, rate=48)):
                with self.assertRaises(ValueError):
                    runner.run(Path(__file__), self.root/"new", "USD", **options)
            self.assertFalse((self.root/"new").exists())
            stage.assert_not_called()

    def test_no_partial_cleanup(self):
        manifest = runner.assets(self.assets, "GLTF")
        self.buffer.write_bytes(b"edit")
        with self.assertRaises(RuntimeError):
            runner.cleanup(self.assets, "GLTF", manifest)
        self.assertEqual(self.buffer.read_bytes(), b"edit")
        self.assertTrue(self.main.is_file())

    def test_renamed_replacement_and_unexpected_asset(self):
        manifest = runner.assets(self.assets, "GLTF")
        original = self.root/"original"
        self.main.rename(original)
        self.main.write_bytes(original.read_bytes())
        with self.assertRaises(RuntimeError):
            runner.cleanup(self.assets, "GLTF", manifest)
        (self.assets/"texture.exr").write_bytes(b"x")
        with self.assertRaises(RuntimeError):
            runner.assets(self.assets, "GLTF")
        self.assertTrue(self.buffer.exists())

    def test_hard_link_rejected(self):
        try:
            os.link(self.main, self.root/"peer")
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(RuntimeError):
            runner.assets(self.assets, "GLTF")

    def test_partial_write_does_not_run_import(self):
        def partial(exe, root, mode, *args):
            (root/"assets"/"sample.glb").write_bytes(b"partial")
            raise RuntimeError("partial export")
        out = self.root/"trial"
        with patch.object(runner, "_stage", side_effect=partial) as stage:
            with self.assertRaisesRegex(RuntimeError, "partial export"):
                runner.run(Path(__file__), out, "GLB")
            self.assertEqual(stage.call_count, 1)
            self.assertEqual((out/"assets"/"sample.glb").read_bytes(), b"partial")
            self.assertFalse((out/"receipt.json").exists())

    def test_manifest_from_child_must_match(self):
        def altered(exe, root, mode, *args):
            asset = root/"assets"/"sample.glb"
            asset.write_bytes(b"first")
            manifest = runner.assets(asset.parent, "GLB")
            asset.write_bytes(b"later")
            return dict(files=manifest), 1
        out = self.root/"trial"
        with patch.object(runner, "_stage", side_effect=altered) as stage:
            with self.assertRaisesRegex(RuntimeError, "清单"):
                runner.run(Path(__file__), out, "GLB")
            self.assertEqual(stage.call_count, 1)
            self.assertTrue((out/"assets"/"sample.glb").is_file())

    def test_time_samples_checked_per_track(self):
        frames = runner.lattice(24, 1)
        times = [f/24 for f in frames]
        data = dict(container="GLTF", meshes=1, skins=1, animations=1, time_sets=[times, times])
        runner.verify_file(data, 24, 1)
        data["time_sets"][1] = times[::2]
        with self.assertRaises(RuntimeError):
            runner.verify_file(data, 24, 1)
        self.assertEqual(runner.lattice(24, .5), [f/2 for f in runner.lattice(48, 1)])

    def test_usd_external_and_timing(self):
        folder = self.root/"usd"
        folder.mkdir()
        file = folder/"sample.usda"
        text = ("#usda 1.0\nSkeleton SkelAnimation\nmetersPerUnit = 1\nupAxis = \"Z\"\n"
                "timeCodesPerSecond = 24\nstartTimeCode = 1\nendTimeCode = 9\n"
                "translations.timeSamples = {\n" + "".join(f"{f}: []\n" for f in range(1, 10)) + "}")
        file.write_text(text, encoding="utf8")
        item = runner.inspect_file(folder, "USD")
        runner.verify_file(item, 24, 1)
        with self.assertRaises(RuntimeError):
            runner.verify_file(item, 48, 1)
        file.write_text(text+"\n@unexpected.exr@", encoding="utf8")
        with self.assertRaises(RuntimeError):
            runner.inspect_file(folder, "USD")


if __name__ == "__main__":
    unittest.main()
