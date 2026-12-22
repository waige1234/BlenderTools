"""独立分片的四分之一帧读数、逐骨端点、根位移和实际时间配对。"""

from copy import deepcopy
import json
from math import pi
import unittest

from exchange_variant_metrics import variant_metrics
from test_exchange_clip_measure import clip
from test_exchange_compare import split


def variant(*args, branch=True, **kwargs):
    data = clip(*args, **kwargs)
    state = data["snapshot"]
    length = kwargs.get("factor", 1.)
    if branch:
        state["bones"].append(dict(name="Side", parent="Root", head=[0., length, 0.],
                                   tail=[length*.625, length, 0.]))
    original = state["samples"]
    state["samples"] = []
    for i in range(5):
        row = deepcopy(original[i//2])
        root, tip = row["root"], row["head"]
        row["pose"] = dict(Root=dict(head=root, tail=tip), Tip=dict(head=tip, tail=row["tail"]))
        if branch:
            row["pose"]["Side"] = dict(head=tip, tail=[tip[0]+length*.625, tip[1], tip[2]])
        row["frame"] = 11+i/4
        state["samples"].append(row)
    return data


class VariantMetricsTests(unittest.TestCase):
    def test_shared_correspondence_for_all_time_groups(self):
        a, b = variant(), variant(split, factor=.01, scale=1.)
        b["snapshot"]["bones"].reverse()
        before = deepcopy((a, b))
        result = variant_metrics(a, b, 11, 12)
        self.assertEqual((a, b), before)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertFalse(result["issues"])
        self.assertEqual(result["mapping"], [2, 0, 1, 2, 3])
        self.assertAlmostEqual(result["rest"]["Side"]["received_length"], .00625)
        for name, n in (("all", 5), ("integer", 2), ("fractional", 3)):
            group = result[name]
            self.assertEqual(group["frames"], n)
            self.assertEqual(group["peaks"]["skin"]["count"], 5*n)
            self.assertEqual(group["peaks"]["tail"]["count"], 3*n)
            self.assertEqual(group["bones"]["Side"]["peaks"]["head"]["count"], n)
            self.assertAlmostEqual(group["tail_max"], 0.)

    def test_reconstructed_leaf_length_is_distinct_from_direction_or_skin_motion(self):
        b = variant()
        snap = b["snapshot"]
        snap["bones"][2]["tail"][0] += .375
        for row in snap["samples"]:
            row["pose"]["Side"]["tail"][0] += .375
        result = variant_metrics(variant(), b, 11, 12)
        self.assertEqual(set(result["issues"]), {"REST_TAIL", "REST_LENGTH", "MOTION_TAIL", "MOTION_LENGTH"})
        self.assertAlmostEqual(result["rest"]["Side"]["length_error"], .00375)
        self.assertAlmostEqual(result["all"]["bones"]["Side"]["tail_max"], .00375)
        self.assertEqual(result["integer"]["peaks"]["tail"]["index"], "Side")
        self.assertEqual(result["fractional"]["peaks"]["tail"]["violations"], 3)
        for key in ("direction", "head", "travel", "skin", "shape"):
            self.assertAlmostEqual(result["all"][key+"_max"], 0.)

    def test_branch_rotation_and_peak_at_quarter_frame(self):
        b = variant(split)
        row = b["snapshot"]["samples"][1]
        row["pose"]["Side"]["tail"] = [0, 1.625, 0]
        row["shape"] = .375
        row["vertices"][3][1] += .2
        result = variant_metrics(variant(), b, 11, 12)
        self.assertEqual(set(result["issues"]), {"MOTION_TAIL", "MOTION_DIRECTION", "MOTION_SHAPE", "MOTION_SKIN"})
        self.assertAlmostEqual(result["all"]["direction_max"], pi/2)
        self.assertAlmostEqual(result["integer"]["direction_max"], 0.)
        self.assertAlmostEqual(result["fractional"]["skin_max"], .002)
        self.assertAlmostEqual(result["fractional"]["shape_max"], .375)
        self.assertEqual(result["fractional"]["peaks"]["skin"]["index"], 2)
        self.assertEqual(result["fractional"]["peaks"]["shape"]["frame"], 11.25)
        self.assertEqual(result["fractional"]["peaks"]["tail"]["violations"], 1)
        self.assertEqual(result["fractional"]["bones"]["Tip"]["tail_max"], 0.)

    def test_absolute_root_and_travel_use_clip_start_even_in_fractional_group(self):
        a, b = variant(branch=False), variant(branch=False)
        for row in b["snapshot"]["samples"]:
            for key in ("root", "head", "tail"):
                row[key][1] += .75
        result = variant_metrics(a, b, 11, 12)
        self.assertIn("MOTION_ROOT", result["issues"])
        self.assertNotIn("MOTION_TRAVEL", result["issues"])
        self.assertAlmostEqual(result["all"]["root_max"], .0075)
        self.assertAlmostEqual(result["all"]["travel_max"], 0.)
        b["snapshot"]["samples"][1]["root"][0] += .125
        result = variant_metrics(a, b, 11, 12)
        self.assertIn("MOTION_TRAVEL", result["issues"])
        self.assertAlmostEqual(result["fractional"]["travel_max"], .00125)
        self.assertEqual(result["fractional"]["peaks"]["travel"]["frame"], 11.25)
        self.assertEqual(result["integer"]["peaks"]["travel"]["violations"], 0)

    def test_matching_seconds_and_different_receiver_rate(self):
        a, b = variant(), variant()
        a["snapshot"].update(fps=30, fps_base=1.001)
        ratio = 24/(30/1.001)
        for row in b["snapshot"]["samples"]:
            row["received_frame"] = row["frame"]*ratio
        for key in ("rig_clips", "mesh_clips"):
            b[key]["items"][0]["key_range"] = [11*ratio, 12*ratio]
        result = variant_metrics(a, b, 11, 12)
        self.assertEqual(result["issues"], ["FPS"])
        self.assertAlmostEqual(result["fps"], 30/1.001)
        self.assertAlmostEqual(result["time_max"], 0.)
        self.assertEqual(result["integer"]["frames"], 2)
        self.assertAlmostEqual(result["fractional"]["peaks"]["root"]["received_frame"], 11.25*ratio)
        b["snapshot"]["samples"][1]["received_frame"] += .1
        result = variant_metrics(a, b, 11, 12)
        self.assertIn("SAMPLE_TIME", result["issues"])
        self.assertAlmostEqual(result["time_max"], .1/24)

    def test_range_binding_weight_texture_and_hierarchy(self):
        b = variant()
        b["rig_clips"]["items"][0]["key_range"] = [1., 12.]
        b["mesh_clips"]["items"][0]["muted"] = 1
        b["texture"][0]["pixels"][3] = 0.
        b["snapshot"]["weights"][0]["Root"] = .25
        b["snapshot"]["bones"][2]["parent"] = "Tip"
        result = variant_metrics(variant(), b, 11, 12)
        self.assertTrue({"RIG_RANGE", "SHAPE_INACTIVE", "TEXTURE", "WEIGHTS", "HIERARCHY"}
                        <= set(result["issues"]))
        self.assertAlmostEqual(result["weight_max"], .75)
        self.assertEqual(result["rig_range"], [1., 12.])
        self.assertFalse(result["shape_active"])

    def test_reject_missing_invalid_duplicate_or_nonfinite_data(self):
        for start, end in ((True, 12), (11., 12), (11, 11), (12, 11), (11, 13)):
            with self.subTest(bounds=(start, end)), self.assertRaises(ValueError):
                variant_metrics(variant(), variant(), start, end)
        for change in (lambda s: s.update(fps_base=0),
                       lambda s: s.update(fps=float("inf")),
                       lambda s: s["samples"].pop(),
                       lambda s: s["samples"][2].update(frame=11.45),
                       lambda s: s["samples"][3].update(received_frame=11.5),
                       lambda s: s["samples"][1].update(shape=None),
                       lambda s: s["samples"][2]["vertices"].pop(),
                       lambda s: s["samples"][2]["pose"].pop("Side"),
                       lambda s: s["samples"][2]["pose"]["Side"].update(head=[1, 2]),
                       lambda s: s["samples"][2]["pose"]["Side"].update(tail=[0, 1, float("nan")]),
                       lambda s: s["samples"][2].update(root=[0, 0, 0]),
                       lambda s: s["bones"].append(s["bones"][0]),
                       lambda s: s["weights"][0].update(Root=float("nan")),
                       lambda s: s["uv"][0][0].append(0.)):
            b = variant()
            change(b["snapshot"])
            with self.subTest(change=change), self.assertRaises(ValueError):
                variant_metrics(variant(), b, 11, 12)
        with self.assertRaises(ValueError):
            variant_metrics(variant(), variant(branch=False), 11, 12)


if __name__ == "__main__":
    unittest.main()
