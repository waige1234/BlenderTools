"""在普通 Python 中分开核验片段来源、轴向干预、错误状态与执行范围。"""

from copy import deepcopy
import json
from math import radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import run_interval_test as runner


def clip_data(n):
    grid = {k: dict(count=v) for k, v in zip(("pose", "shape"),
                                            {1: (12, 3), 2: (12, 3), 4: (4, 1), 8: (0, 0)}[n])}
    clip = dict(name="Return", kind="NLA", action="Walk", slot=101, scene_range=[11, 19], action_range=[1, 9],
                file_range=[11*n, 19*n], sample_count=8*n+1, seconds=[11/30, 19/30], off_grid=grid)
    plan = dict(warnings=["CLIP_KEYS_OFF_GRID"] if n < 8 else [],
                review=dict(fps=30, fps_base=1., fps_effective=30.), reference=dict(lengths={"Tip": 1.}))
    meta = dict(plan["reference"], format="FBX", files={"sample.fbx": "a"*64}, name="Return",
                start=11, end=19, fps=30, fps_base=1., subdivisions=n)
    return dict(plan=plan, files={"Return/sample.fbx": dict(sha256="a"*64)},
                handoffs={"Return": dict(meta=meta, digest=runner.base._digest(meta))}), clip


def axes_data():
    tol = 2e-5
    before = dict(rest={k: dict(direction_error=1e-7, tail_error=v, source_length=length, received_length=.01)
                        for k, v, length in (("Tip", .00625, .01625), ("Side", .00375, .00625))})
    after = dict(rest={k: dict(tail_error=2e-9) for k in before["rest"]})
    bones = {k: dict(angle_rad=1e-7, tail_error_m=v["tail_error"], projected_error_m=1e-9)
             for k, v in before["rest"].items()}
    maxima = {k: dict(value=v, bone="Tip") for k, v in bones["Tip"].items()}
    axes = dict(tolerance_m=tol, bones=bones, maxima=maxima)
    details = dict(bone="Tip", angle_rad=radians(15), projected_error_m=2*.01625*sin(radians(7.5)), tolerance_m=tol)
    probe = dict(restored=True, code="CLIP_RIG", rotation_rad=radians(15),
                 before_length_m=.01, after_length_m=.01, details=details)
    return dict(plan=dict(leaf=dict(axes=axes)), axis_probe=probe), before, after


class IntervalRunnerTests(unittest.TestCase):
    def test_absolute_nla_origin_and_corrected_explicit_one(self):
        for n in (1, 2, 4, 8):
            output, clip = clip_data(n)
            original = deepcopy(clip)
            runner._check_clip(output, "FBX", clip, original, n)
            for change in (dict(seconds=[1/30, 9/30]), dict(file_range=[n, 9*n]),
                           dict(sample_count=8*n), dict(action="wrong"), dict(kind="ACTIVE")):
                with self.assertRaises(RuntimeError):
                    runner._check_clip(output, "FBX", dict(clip, **change), original, n)
            clip["off_grid"]["pose"]["count"] += 1
            with self.assertRaisesRegex(RuntimeError, "网格"):
                runner._check_clip(output, "FBX", clip, original, n)

    def test_content_and_source_rate(self):
        output, clip = clip_data(4)
        meta = output["handoffs"]["Return"]["meta"]
        for change in (dict(start=1), dict(subdivisions=8), dict(fps_base=1.001), dict(files={"sample.fbx": "b"*64})):
            changed = dict(meta, **change)
            output["handoffs"]["Return"] = dict(meta=changed, digest=runner.base._digest(changed))
            with self.assertRaisesRegex(RuntimeError, "交接"):
                runner._check_clip(output, "FBX", clip, clip, 4)

    def test_axis_probe_must_preserve_length_and_restore(self):
        data, before, after = axes_data()
        self.assertEqual(runner._check_axes(data, before, after), data["plan"]["leaf"]["axes"])
        for change in (dict(after_length_m=.01625), dict(before_length_m=.01625), dict(restored=False),
                       dict(rotation_rad=.25), dict(code="INVALID_HANDOFF")):
            with self.assertRaisesRegex(RuntimeError, "等长"):
                runner._check_axes(dict(data, axis_probe=dict(data["axis_probe"], **change)), before, after)
        data["axis_probe"]["details"]["projected_error_m"] = 1e-9
        with self.assertRaisesRegex(RuntimeError, "方向"):
            runner._check_axes(data, before, after)

    def test_axis_reading_and_extrema(self):
        data, before, after = axes_data()
        axes = data["plan"]["leaf"]["axes"]
        axes["maxima"]["tail_error_m"]["bone"] = "Side"
        with self.assertRaisesRegex(RuntimeError, "最大"):
            runner._check_axes(data, before, after)
        axes["maxima"]["tail_error_m"]["bone"] = "Tip"
        for key in ("angle_rad", "tail_error_m", "projected_error_m"):
            row = axes["bones"]["Side"]
            with patch.dict(row, {key: 1.}), self.assertRaisesRegex(RuntimeError, "实测"):
                runner._check_axes(data, before, after)

    def test_between_loss_stays_visible(self):
        timing = dict(issues=[])
        peak = dict(count=33, violations=0)
        metrics = dict(issues=["FPS"], on_grid=dict(peaks={"tail": peak}))
        self.assertTrue(runner._status(timing, metrics)["faithful"])
        metrics["issues"].append("MOTION_TAIL")
        self.assertEqual(runner._status(timing, metrics), dict(sampled_faithful=True, faithful=False))
        for key, value in (("count", 0), ("violations", 1)):
            with patch.dict(peak, {key: value}):
                self.assertFalse(runner._status(timing, metrics)["sampled_faithful"])
        self.assertFalse(runner._status(dict(issues=["SAMPLE_RANGE"]), metrics)["sampled_faithful"])
        metrics["issues"].append("SHAPE_RANGE")
        self.assertFalse(runner._status(timing, metrics)["sampled_faithful"])

    def test_reader_sets(self):
        for change in ("missing", "duplicate", "clock"):
            readers = [dict(profile=grid, name=name, clock="60") for grid in runner.GRIDS for name in runner.SPANS]
            if change == "missing":
                readers.pop()
            elif change == "duplicate":
                readers[-1] = readers[0]
            else:
                readers[-1]["clock"] = "24"
            with patch.object(runner, "_source", return_value=(30., [])), self.assertRaisesRegex(RuntimeError, "不完整"):
                runner.verify(None, dict(pid=1, readers=readers))

    def test_independent_output_and_no_auto_retry(self):
        with TemporaryDirectory() as folder, patch.object(runner, "_stage") as stage:
            target = Path(folder)/"out"
            exe = Path(__file__)
            for fmt, case in (("GLTF", "unknown"), ("OBJ", "TILTED")):
                with self.assertRaises(ValueError):
                    runner.run(exe, target, fmt, case)
            stage.assert_not_called()
            stage.side_effect = TimeoutError("reader")
            with self.assertRaises(TimeoutError):
                runner.run(exe, target, "USD", "TILTED")
            stage.assert_called_once_with(exe.resolve(), target.resolve(), "export", "USD", 1, 1200,
                                          variant="INTERVAL:TILTED")
            self.assertEqual(json.loads((target/"start.json").read_bytes())["case"], "TILTED")
            self.assertFalse((target/"receipt.json").exists())
            with self.assertRaises(FileExistsError):
                runner.run(exe, target, "USD", "TILTED")
            self.assertEqual(stage.call_count, 1)
