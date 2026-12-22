"""采样点、键间和各倍率共用时刻的误差须独立计量。"""

from copy import deepcopy
import json
from math import cos, pi, sin
import unittest

from exchange_interval_metrics import interval_metrics, rotation_models
from exchange_variant_metrics import variant_metrics
from test_exchange_compare import split
from test_exchange_variant_metrics import variant


def interval(*args, end=12, received=False, **kwargs):
    data = variant(*args, **kwargs)
    for key in ("rig_clips", "mesh_clips"):
        data[key]["items"][0]["key_range"] = [11., float(end)]
    original = data["snapshot"]["samples"]
    rows = []
    for i in range((end-11)*32+1):
        row = deepcopy(original[i % 32//8])
        row["frame"] = 11+i/32
        if received:
            row["received_frame"] = row["frame"]
        rows.append(row)
    data["snapshot"]["samples"] = rows
    return data


class IntervalTests(unittest.TestCase):
    def test_four_grids_share_one_timeline_and_one_vertex_mapping(self):
        a = interval(end=19)
        b = interval(split, end=19, received=True, factor=.01, scale=1.)
        before = deepcopy((a, b))
        common = None
        for n in (1, 2, 4, 8):
            result = interval_metrics(a, b, 11, 19, n)
            self.assertEqual(result["mapping"], [2, 0, 1, 2, 3])
            self.assertFalse(result["issues"])
            self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
            sizes = dict(all=257, integer=9, fractional=248, on_grid=8*n+1,
                         between=256-8*n, midpoint=8*n, common=192, quarter_grid=33)
            for key, size in sizes.items():
                group = result[key]
                self.assertEqual(group["frames"], size)
                self.assertEqual(group["peaks"]["skin"]["count"], 5*size)
                self.assertEqual(group["peaks"]["tail"]["count"], 3*size)
                self.assertEqual(group["bones"]["Side"]["peaks"]["direction"]["count"], size)
                self.assertAlmostEqual(group["skin_max"], 0.)
            if common is None:
                common = result["common"]
                self.assertEqual(result["on_grid"], result["integer"])
                self.assertEqual(result["between"], result["fractional"])
            self.assertEqual(result["common"], common)
            if n == 4:
                self.assertEqual(result["quarter_grid"], result["on_grid"])
        self.assertEqual(result["common"], result["between"])
        self.assertEqual((a, b), before)

    def test_quarter_frame_regression_and_subgrid_peaks(self):
        a, b = interval(), interval(split, received=True)
        rows = b["snapshot"]["samples"]
        rows[1]["vertices"][3][1] += .25
        rows[2]["shape"] = .45
        rows[3]["shape"] = .8
        # 等长反向，仅在八倍采样间隔的最后一个四分点发生。
        rows[3]["pose"]["Side"]["tail"][0] *= -1
        result = interval_metrics(a, b, 11, 12, 8)
        self.assertEqual(set(result["issues"]), {"MOTION_SKIN", "MOTION_SHAPE", "MOTION_DIRECTION", "MOTION_TAIL"})
        self.assertAlmostEqual(result["between"]["direction_max"], pi)
        self.assertEqual(result["between"]["length_max"], 0.)
        self.assertEqual(result["between"]["peaks"]["tail"]["index"], "Side")
        self.assertEqual(result["common"]["peaks"]["direction"]["frame"], 11+3/32)
        self.assertAlmostEqual(result["common"]["skin_max"], .0025)
        self.assertEqual(result["common"]["peaks"]["skin"]["index"], 2)
        self.assertEqual(result["common"]["peaks"]["skin"]["frame"], 11+1/32)
        self.assertEqual(result["midpoint"]["shape_max"], .45)
        self.assertEqual(result["between"]["shape_max"], .8)
        self.assertEqual(result["on_grid"]["shape_max"], 0.)
        self.assertEqual(result["on_grid"]["direction_max"], 0.)
        quarter_grid = interval_metrics(a, b, 11, 12, 4)["on_grid"]
        for data in (a, b):
            data["snapshot"]["samples"] = data["snapshot"]["samples"][::8]
        quarter = variant_metrics(a, b, 11, 12)
        self.assertFalse(quarter["issues"])
        self.assertEqual(quarter["all"], quarter_grid)

    def test_peak_changes_groups_with_density(self):
        a, b = interval(), interval(received=True)
        b["snapshot"]["samples"][4]["shape"] = .85
        for n in (1, 2, 4, 8):
            report = interval_metrics(a, b, 11, 12, n)
            self.assertEqual(report["all"]["shape_max"], .85)
            for key, included in (("on_grid", n == 8), ("midpoint", n == 4),
                                  ("between", n < 8), ("common", False)):
                self.assertEqual(report[key]["shape_max"], .85 if included else 0.)

    def test_root_anchor_and_actual_seconds(self):
        a, b = interval(), interval(received=True)
        a["snapshot"].update(fps=30, fps_base=1.001)
        ratio = 24/(30/1.001)
        for key in ("rig_clips", "mesh_clips"):
            b[key]["items"][0]["key_range"] = [11*ratio, 12*ratio]
        for i, row in enumerate(b["snapshot"]["samples"]):
            row["received_frame"] *= ratio
            # 同一绝对偏移，首个键间时刻再增加 0.25 BU。
            row["root"][2] += .75 if i == 1 else .5
        result = interval_metrics(a, b, 11, 12, 8)
        self.assertEqual(set(result["issues"]), {"FPS", "MOTION_ROOT", "MOTION_TRAVEL", "MOTION_HEAD",
                                                 "MOTION_DIRECTION", "MOTION_LENGTH"})
        self.assertAlmostEqual(result["time_max"], 0.)
        self.assertAlmostEqual(result["on_grid"]["travel_max"], 0.)
        self.assertAlmostEqual(result["between"]["root_max"], .0075)
        self.assertAlmostEqual(result["between"]["travel_max"], .0025)
        peak = result["between"]["peaks"]["travel"]
        self.assertEqual(peak["frame"], 11+1/32)
        self.assertEqual(peak["received_frame"], (11+1/32)*ratio)
        b["snapshot"]["samples"][13]["received_frame"] += .01
        mismatch = interval_metrics(a, b, 11, 12, 8)
        self.assertIn("SAMPLE_TIME", mismatch["issues"])
        self.assertAlmostEqual(mismatch["time_max"], .01/24)

    def test_bad_input_cannot_bias_groups(self):
        a, b = interval(), interval(received=True)
        for n in (0, 3, 16, True, None, 4.):
            with self.subTest(n=n), self.assertRaises(ValueError):
                interval_metrics(a, b, 11, 12, n)
        for start, end in ((11, 11), (11., 12), (True, 12), (11, 13), (10, 11)):
            with self.subTest(bounds=(start, end)), self.assertRaises(ValueError):
                interval_metrics(a, b, start, end, 4)
        for change in (lambda s: s.pop(), lambda s: s[0].pop("received_frame"),
                       lambda s: s[2].update(frame=11.02),
                       lambda s: s[2].update(received_frame=s[1]["received_frame"]),
                       lambda s: s[1].update(received_frame=float("inf")),
                       lambda s: s[2]["pose"].pop("Side"),
                       lambda s: s[3]["pose"]["Side"].update(tail=s[3]["pose"]["Side"]["head"]),
                       lambda s: s[-1]["vertices"].pop(),
                       lambda s: s[7].update(shape=float("nan"))):
            wrong = deepcopy(b)
            change(wrong["snapshot"]["samples"])
            with self.subTest(change=change), self.assertRaises(ValueError):
                interval_metrics(a, wrong, 11, 12, 4)
        with self.assertRaises(ValueError):
            interval_metrics(interval(branch=False), b, 11, 12, 4)
        with self.assertRaises(ValueError):
            interval_metrics(variant(), b, 11, 12, 4)


def rotation_sample(*, received=False, nlerp=False, angle=0., turn=pi/3):
    data = interval(received=received)
    snap = data["snapshot"]
    snap["bones"][1]["tail"] = [0., 1.8, .6]
    for i, row in enumerate(snap["samples"]):
        t = min(i/4, 1.)
        if nlerp:
            # 直接混合两端的四元数分量，再由归一化分量计算单位方向。
            w = (1-t)*cos(angle/2)+t*cos((angle+turn)/2)
            z = (1-t)*sin(angle/2)+t*sin((angle+turn)/2)
            c, s = (w*w-z*z)/(w*w+z*z), 2*w*z/(w*w+z*z)
        else:
            c, s = cos(angle+t*turn), sin(angle+t*turn)
        row["tail"][:] = [h+v for h, v in zip(row["head"], (-s, .8*c, .6*c), strict=True)]
    return data


class RotationModelTests(unittest.TestCase):
    def test_tilted_arc_quaternion_blend_and_midpoint(self):
        a, b = rotation_sample(), rotation_sample(received=True, nlerp=True)
        b["snapshot"]["fps"] = 60
        for row in b["snapshot"]["samples"]:
            row["received_frame"] *= 60/24
        before = deepcopy((a, b))
        model = rotation_models(a, b, 11, 12)
        self.assertEqual((a, b), before)
        self.assertEqual(model, json.loads(json.dumps(model, allow_nan=False)))
        self.assertLess(model["source_slerp"]["max"], 1e-12)
        self.assertLess(model["nlerp"]["max"], 1e-12)
        self.assertEqual(model["slerp"]["count"], 24)
        quarters = model["slerp"]["quarters"]
        self.assertLess(quarters["1/2"]["max"], 1e-12)
        for key, i in (("1/4", 1), ("3/4", 3)):
            self.assertEqual(quarters[key]["count"], 8)
            self.assertAlmostEqual(quarters[key]["max"], .00456, delta=1e-5)
            self.assertEqual(quarters[key]["frame"], 11+i/32)
            self.assertEqual(quarters[key]["received_frame"], (11+i/32)*60/24)

    def test_shortest_arc_across_pi_and_equal_speed_receiver(self):
        a = rotation_sample(angle=5*pi/6)
        b = rotation_sample(angle=5*pi/6, received=True)
        model = rotation_models(a, b, 11, 12)
        self.assertLess(model["slerp"]["max"], 1e-12)
        self.assertAlmostEqual(model["nlerp"]["max"], .00456, delta=1e-5)
        self.assertLess(model["nlerp"]["quarters"]["1/2"]["max"], 1e-12)

    def test_reject_unsupported_motion_or_missing_values(self):
        a, b = rotation_sample(), rotation_sample(received=True)
        for wrong in (rotation_sample(nlerp=True), rotation_sample(turn=0.),
                      rotation_sample(turn=pi, angle=.5), interval(branch=False)):
            with self.assertRaises(ValueError):
                rotation_models(wrong, b, 11, 12)
        for change in (lambda s: s[0].pop("received_frame"), lambda s: s[1].update(received_frame=11.04),
                       lambda s: s[3].update(received_frame=float("nan")),
                       lambda s: s[1]["pose"]["Tip"].update(tail=s[1]["head"])):
            wrong = deepcopy(b)
            change(wrong["snapshot"]["samples"])
            with self.assertRaises(ValueError):
                rotation_models(a, wrong, 11, 12)
        a["snapshot"]["samples"][2]["tail"][2] += .2
        with self.assertRaises(ValueError):
            rotation_models(a, b, 11, 12)
