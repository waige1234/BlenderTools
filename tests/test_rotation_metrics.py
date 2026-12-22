"""用已知参考运动和不同密度的分量混合检验旋转复读。"""

from copy import deepcopy
import json
from math import cos, pi, sin
import unittest

from exchange_rotation_metrics import rotation_metrics, validate_source
from test_exchange_compare import split
from test_interval_axes import sample
from test_interval_metrics import interval


def dense(*args, end=12, received=False, **kwargs):
    data = interval(*args, end=end, **kwargs)
    rows = data["snapshot"]["samples"]
    dense_rows = []
    for i in range((end-11)*256+1):
        row = deepcopy(rows[i//8])
        row["frame"] = 11+i/256
        if received:
            row["received_frame"] = row["frame"]
        dense_rows.append(row)
    data["snapshot"]["samples"] = dense_rows
    return data


def arc(subdivisions=None):
    data = dense(received=subdivisions is not None)
    for i, row in enumerate(data["snapshot"]["samples"]):
        # 首 1/8 帧匀速转过 60 度。接收端仅在等分点取四元数，组间线性混合。
        t = min(1., i/32)
        a = pi/6
        if subdivisions:
            j, u = divmod(t*subdivisions, 1)
            left, right = j*a/subdivisions, (j+1)*a/subdivisions
            w, z = (1-u)*cos(left)+u*cos(right), (1-u)*sin(left)+u*sin(right)
            c, s = (w*w-z*z)/(w*w+z*z), 2*w*z/(w*w+z*z)
        else:
            c, s = cos(2*t*a), sin(2*t*a)
        row["tail"][:] = [h+d for h, d in zip(row["head"], (-s, c, 0), strict=True)]
    return data


class RotationMetricsTests(unittest.TestCase):
    def test_source_reference_covers_both_clips_and_every_subframe(self):
        for case in ("COMBINED", "TILTED"):
            snap = sample(case, ticks=256)
            result = validate_source(case, snap)
            self.assertEqual(result["count"], 18*8*31)
            self.assertIn(result["bone"], ("Tip", "Side", "Root"))
            self.assertTrue(result["frame"]*8 % 1)
            self.assertLess(result["max_rad"], 1e-12)
            snap["samples"][1]["vertices"][2][1] += .02
            with self.assertRaisesRegex(AssertionError, "source skin"):
                validate_source(case, snap)
        with self.assertRaisesRegex(AssertionError, "time grid"):
            validate_source("COMBINED", sample("COMBINED"))

    def test_independent_arc_check_catches_small_opposite_endpoint_offsets(self):
        snap = sample("COMBINED", ticks=256)
        # Side 长 .625。各读数的位置误差都低于 2e-5，角速度偏差仍能超限。
        for i, sign in ((0, -1), (1, 1), (32, -1)):
            tail = snap["samples"][i]["pose"]["Side"]["tail"]
            tail[0] += sign*.6e-5
            tail[1] -= sign*.8e-5
        with self.assertRaisesRegex(ValueError, "等角速率"):
            validate_source("COMBINED", snap)

    def test_original_keys_and_midpoints_miss_component_blend_error(self):
        source = arc()
        previous = 1.
        for subdivisions in (1, 2, 4, 8):
            result = rotation_metrics(source, arc(subdivisions), 11, 12)
            for group in ("on_grid", "midpoint"):
                self.assertLess(result[group]["direction_max"], 1e-12)
            error = result["common"]["direction_max"]
            self.assertGreater(error, 1e-6)
            self.assertLess(error, previous)
            self.assertEqual(result["between"]["direction_max"], error)
            self.assertAlmostEqual(result["between"]["tail_max"], .02*sin(error/2))
            self.assertEqual("MOTION_DIRECTION" in result["issues"], subdivisions < 8)
            previous = error

    def test_dense_subsets_share_one_mapping_and_clip_origin(self):
        a = dense(end=19)
        b = dense(split, end=19, received=True)
        rows = b["snapshot"]["samples"]
        rows[4]["shape"] = .875
        rows[16]["shape"] = .625
        rows[1]["vertices"][3][0] += .4
        rows[1]["root"][2] += .5
        before = deepcopy((a, b))
        result = rotation_metrics(a, b, 11, 19)
        sizes = dict(all=2049, on_grid=65, between=1984, midpoint=64, common=1536)
        for name, count in sizes.items():
            self.assertEqual(result[name]["frames"], count)
            self.assertEqual(result[name]["peaks"]["skin"]["count"], 5*count)
            self.assertEqual(result[name]["peaks"]["direction"]["count"], 3*count)
        self.assertEqual(result["between"]["shape_max"], .875)
        self.assertEqual(result["midpoint"]["shape_max"], .625)
        self.assertEqual(result["common"]["shape_max"], 0.)
        self.assertAlmostEqual(result["common"]["travel_max"], .005)
        self.assertAlmostEqual(result["common"]["skin_max"], .004)
        self.assertEqual(result["common"]["peaks"]["skin"]["index"], 2)
        self.assertEqual(result["common"]["peaks"]["travel"]["frame"], 11+1/256)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual(before, (a, b))

    def test_missing_readings_and_bad_clock(self):
        a, b = dense(), dense(received=True)
        for start, end in ((True, 12), (11, 12.), (11, 11), (11, 13)):
            with self.assertRaises(ValueError):
                rotation_metrics(a, b, start, end)
        for change in (lambda rows: rows.pop(), lambda rows: rows[1].pop("received_frame"),
                       lambda rows: rows[2].update(received_frame=11.), lambda rows: rows[2].update(frame=11.),
                       lambda rows: rows[3]["pose"]["Side"]["tail"].append(1),
                       lambda rows: rows[1].update(shape=float("nan"))):
            wrong = deepcopy(b)
            change(wrong["snapshot"]["samples"])
            with self.assertRaises(ValueError):
                rotation_metrics(a, wrong, 11, 12)
        b["snapshot"]["samples"][5]["received_frame"] += .002
        self.assertIn("SAMPLE_TIME", rotation_metrics(a, b, 11, 12)["issues"])
