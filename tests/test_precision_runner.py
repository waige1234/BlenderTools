"""四种源轨迹、两档时钟和直接曲线探测的离线约束。"""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_precision_test as runner


def plan(case):
    multi = case in ("MULTI", "BOTH")
    ease = case in ("EASE", "BOTH")
    warnings = (["MULTI_AXIS_EULER"] if multi else []) + (["NONLINEAR_INTERPOLATION"] if ease else [])
    clips = []
    for start in (1, 11):
        detail = [dict(scene_range=[start+5, start+5.125], interpolation="SINE")] if ease else []
        a = dict(nonlinear_segments=(4+2*multi)*ease, examples=detail*4, multi_axis_count=int(multi),
                 euler=[dict(path='pose.bones["Tip"].rotation_euler', axes=[0, 1, 2])] if multi else [])
        b = dict(nonlinear_segments=int(ease), examples=detail, multi_axis_count=0, euler=[])
        clips.append(dict(scene_range=[start, start+8], sampling_risk=dict(pose=a, shape=b)))
    return dict(warnings=warnings, clips=clips)


class PrecisionRunnerTests(unittest.TestCase):
    def test_paired_motion_compares_imported_keys_and_evaluation_separately(self):
        with TemporaryDirectory() as tmp:
            folders = [Path(tmp)/name for name in ("CONTROL", "EASE")]
            for i, path in enumerate(folders):
                path.mkdir()
                source = [dict(frame=1+j/256) for j in range(4609)]
                source[1281]["shape"] = i
                data = dict(format="GLB", build="test", case=path.name, ok=True, restored=True,
                            before=dict(snapshot=dict(samples=source)))
                (path/"export.json").write_text(json.dumps(data), encoding="utf8")
                run = dict(corrected=dict(snapshot=dict(samples=[1])))
                for name in ("First", "Return"):
                    folder = path/("read-x8-"+name+"-60")
                    folder.mkdir()
                    test = dict(original_keys=[i if name == "Return" else 0], variants={"base": run, "2e-5": run})
                    record = dict(name=name, ok=True, format="GLB", build="test", initial=run["corrected"],
                                  clocks={"60": test, "match": test})
                    (folder/"import.json").write_text(json.dumps(record), encoding="utf8")
            result = runner.compare_pair(*folders)
            self.assertEqual(result["changed_times"], 1)
            self.assertTrue(result["clips"]["First"]["same_keys"])
            self.assertFalse(result["clips"]["Return"]["same_keys"])
            self.assertTrue(result["clips"]["Return"]["same_corrected"])
            with self.assertRaises(RuntimeError):
                runner.compare_pair(*reversed(folders))

    def test_missing_risk_even_with_keys_on_grid(self):
        for case in runner.fixture.CASES:
            expected = plan(case)
            runner._risks(expected, case)
            for other in runner.fixture.CASES:
                if case != other:
                    with self.assertRaises(RuntimeError):
                        runner._risks(expected, other)
        bad = plan("BOTH")
        bad["clips"][1]["sampling_risk"]["shape"]["examples"][0]["scene_range"] = [6, 6.125]
        with self.assertRaisesRegex(RuntimeError, "缓动"):
            runner._risks(bad, "BOTH")

    def test_measured_twist_separate_from_endpoint(self):
        item = dict(plan=dict(guard="original"), keys=[1], corrected=dict(snapshot=dict(samples=[])))
        group = dict(variants={"base": item, "2e-5": item}, original_keys=[1])
        data = dict(clocks={k: deepcopy(group) for k in ("60", "match")})
        actual = dict(received_fps=60, time_max=0., mapping=[], tolerance=2e-5)
        row = dict(corrected=actual, sampled_faithful=True, faithful=True)
        def measured(*args, **kwargs):
            return {k: deepcopy(row) for k in ("base", "2e-5")}
        def verify():
            return runner._measure(data, {}, {}, {}, "First", {}, 1, 9)
        full = dict(on_grid=dict(max=1e-8), all=dict(max=.05))
        with patch.object(runner.rotation, "_compare", side_effect=measured), \
                patch.object(runner.rotation.metrics._variant, "_compare", return_value=dict(actual, all={})), \
                patch.object(runner.base, "_active_view", return_value=item["corrected"]), \
                patch.object(runner.source_metrics, "compare_rotations", return_value=full), \
                patch.object(runner.clocks, "clock_metrics", return_value={}), \
                patch.object(runner.clocks, "key_neighborhood", return_value={}):
            result = verify()["match"]["2e-5"]
            self.assertTrue(result["sampled_faithful"])
            self.assertFalse(result["faithful"])
            data["clocks"]["60"]["original_keys"].append(2)
            with self.assertRaisesRegex(RuntimeError, "导入"):
                verify()

    def test_fresh_folder_and_no_retry(self):
        with TemporaryDirectory() as temp, patch.object(runner, "_stage", side_effect=TimeoutError) as stage:
            folder = Path(temp)/"run"
            exe = Path(__file__)
            for case in ("TILTED", "bad"):
                with self.assertRaises(ValueError):
                    runner.run(exe, folder, "GLTF", case)
            with self.assertRaises(TimeoutError):
                runner.run(exe, folder, "GLTF", "BOTH")
            with self.assertRaises(FileExistsError):
                runner.run(exe, folder, "GLTF", "BOTH")
            stage.assert_called_once_with(exe.resolve(), folder.resolve(), "export", "GLTF", 1, 1200,
                                          variant="PRECISION:BOTH")

    def test_probe_samples_both_sides_and_rejects_non_linear(self):
        probe = runner._helper("blender_precision_probe")
        row = dict(index=32, curves=[[[i/8+12, int(k == 0), "LINEAR"] for i in range(66)] for k in range(4)])
        times = probe._times(row)
        self.assertEqual(len(set(times)), 257)
        self.assertEqual(times[128], 16.)
        self.assertEqual(times[129]-16, 2*(16-times[127]))
        row["curves"][1][30][2] = "SINE"
        with self.assertRaises(ValueError):
            probe._times(row)
