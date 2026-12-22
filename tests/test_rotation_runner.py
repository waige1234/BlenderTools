"""旋转对照的配置、冲突与离线结果判定。"""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_rotation_test as runner


def fixture():
    original = dict(request=dict(fps=60), timing=dict(count=65), guard="same")
    reference = dict(plan=original, keys=[], corrected=dict(snapshot=dict(samples=[dict(root=[0.]*3, shape=0.)])))
    variants = {"base": reference}
    for label, tol in runner.metrics.TOLERANCES.items():
        if tol is None:
            continue
        run = variants[label] = deepcopy(reference)
        plan = run["plan"]
        plan["request"].update(rotation_tolerance=tol, rotation_max_depth=3, rotation_max_keys=4096)
        plan["timing"]["rotation"] = dict(tolerance=tol, max_depth=3, max_keys=4096, depth=3,
                                           inserted=2, bones=3, changed_bones=1, before_rad=.01, after_rad=8e-6)
        run["guards_copy"] = True
    return dict(variants=variants, original_keys=[], blocked=["ROTATION_BUDGET", "ROTATION_DEPTH", "STALE_PLAN"])


class RotationRunnerTests(unittest.TestCase):
    def test_settings(self):
        variants = fixture()["variants"]
        base, run = variants["base"], variants["2e-5"]
        self.assertIsNone(runner._settings(base, base, None))
        self.assertEqual(runner._settings(run, base, 2e-5)["depth"], 3)
        for key, change in (("request", dict(fps=24)), ("request", dict(rotation_max_depth=2)),
                            ("timing", dict(count=64)), ("rotation", dict(after_rad=3e-5)),
                            ("rotation", dict(max_keys=1)), ("rotation", dict(depth=4))):
            bad = deepcopy(run)
            block = bad["plan"]["timing"] if key == "rotation" else bad["plan"]
            block[key].update(change)
            with self.assertRaises(RuntimeError):
                runner._settings(bad, base, 2e-5)
        with self.assertRaises(RuntimeError):
            runner._settings(dict(run, guards_copy=False), base, 2e-5)

    def test_world_direction_is_separate_from_local_model(self):
        metric = dict(all=dict(direction_max=1.3e-5), issues=["FPS"],
                      on_grid=dict(peaks={"tail": dict(count=65, violations=0)}))
        with patch.object(runner.base, "_corrected", return_value=metric), patch.object(runner, "verify_keys"):
            def compare(data):
                return runner._compare(data, None, None, "First", dict(issues=[]), 1, 9)
            data = fixture()
            rows = compare(data)
            self.assertTrue(rows["1e-5"]["faithful"])
            self.assertFalse(rows["1e-5"]["direction_within_tolerance"])
            self.assertTrue(rows["2e-5"]["direction_within_tolerance"])
            self.assertIsNone(rows["base"]["direction_within_tolerance"])
            data["variants"]["1e-5"]["corrected"]["snapshot"]["samples"][0]["shape"] = .1
            with self.assertRaisesRegex(RuntimeError, "形态"):
                compare(data)
            with self.assertRaisesRegex(RuntimeError, "拒绝"):
                compare(dict(data, blocked=[]))

    def test_new_output_and_no_retry(self):
        with TemporaryDirectory() as temp, patch.object(runner, "_stage", side_effect=TimeoutError) as stage:
            folder = Path(temp)/"run"
            exe = Path(__file__)
            for fmt, case in (("OTHER", "COMBINED"), ("GLB", "OTHER")):
                with self.assertRaises(ValueError):
                    runner.run(exe, folder, fmt, case)
            with self.assertRaises(TimeoutError):
                runner.run(exe, folder, "FBX", "TILTED")
            with self.assertRaises(FileExistsError):
                runner.run(exe, folder, "FBX", "TILTED")
            stage.assert_called_once_with(exe.resolve(), folder.resolve(), "export", "FBX", 1, 1200,
                                          variant="ROTATION:TILTED")
            self.assertFalse((folder/"receipt.json").exists())
