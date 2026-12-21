"""自适应支撑修正。验证只读入口，并以解析圆弧对照插键间的世界误差。"""

from copy import deepcopy
from math import cos, hypot, pi, radians, sin
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._adaptive import solve
from BlenderTools._support_fk import prepare
from test_retarget_map import bone
from test_support_edit import sample
from test_support_fk import world


TOOL = "plan_adaptive_support"
X = ("Root", "location", 0)
Y = ("Root", "location", 1)


def args(**options):
    return dict(bt.help(TOOL)["example"]["args"], **options)


class Entry(unittest.TestCase):
    def test_contract_and_defaults(self):
        info = bt.help(TOOL)
        self.assertTrue(info["batch"] and info["read_only"])
        self.assertEqual(info["modes"], ["PLANT", "MATCH_SOURCE"])
        self.assertEqual(info["max_supports"], 8)
        self.assertNotIn("subdivisions", info["signature"])
        request = bt.PLANNERS[TOOL](**args())
        self.assertEqual((request.spec["max_depth"], request.spec["max_keys"]), (8, 1024))
        with patch.dict(sys.modules, {"bpy": None}):
            self.assertEqual(bt.call(TOOL, **info["example"]["args"])["error"]["code"], "NO_HOST")

    def test_eight_points_and_frozen_names(self):
        points = [dict(bone="Foot." + str(i), point="HEAD") for i in range(8)]
        request = bt.PLANNERS[TOOL](**args(supports=points, max_depth=12, max_keys=4096))
        points[0]["bone"] = "Other"
        points.pop()
        self.assertEqual(len(request.spec["supports"]), 8)
        self.assertEqual(request.spec["supports"][0]["bone"], "Foot.0")

    def test_rejected_before_first_batch_read(self):
        points = [dict(bone=str(i), point="TAIL") for i in range(9)]
        bad = (dict(max_depth=True), dict(max_depth=0), dict(max_depth=13), dict(max_depth=2.0),
               dict(max_keys=False), dict(max_keys=0), dict(max_keys=4097), dict(max_keys=1.5),
               dict(subdivisions=2), dict(supports=[]), dict(supports=points), dict(supports=points[:1]*2),
               dict(mode="AUTO"), dict(tolerance=0), dict(tolerance=float("nan")), dict(max_correction=-1),
               dict(max_correction=float("inf")), dict(start=9), dict(end=1.000000001),
               dict(limit=101), dict(offset=-1), dict(target_uid=1))
        for options in bad:
            with self.subTest(options=options), patch.object(bt, "_read") as read:
                report = bt.batch([dict(tool="scene"), dict(tool=TOOL, args=args(**options))])
                self.assertEqual((report["phase"], report["failed_index"], report["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()


def predict(src, dst, additional=(), **options):
    spec = dict(dict(start=1, end=2, mode="PLANT", max_depth=8, max_keys=1024,
                     max_correction=1., tolerance=1e-4, offset=0, limit=100), **options)
    chains = [src[0]], [dst[0]]
    for a, b in additional:
        chains[0].append(a)
        chains[1].append(b)
    return solve(spec, 1.5, "Root", chains, (src[1], dst[1]), 1.5)


def value(keys, t):
    for a, b in zip(keys, keys[1:]):
        if a["frame"] <= t <= b["frame"]:
            k = (t - a["frame"]) / (b["frame"] - a["frame"])
            return (1-k)*a["value"] + k*b["value"]
    raise AssertionError(t)


def drift(curves, angle, t):
    # 目标末端绕长 3 的子骨旋转。根平移的 X 和 Y 由实际计划键独立线性插值。
    theta = radians(angle)*(t - 1)
    return hypot(value(curves[X], t) - 3*sin(theta), value(curves[Y], t) + 3*(cos(theta)-1))


class Adaptive(unittest.TestCase):
    def setUp(self):
        self.a, self.b = sample(), sample(1.5)

    def test_refinement_preserves_anchors_and_reduces_unkeyed_error(self):
        original = deepcopy((self.a, self.b))
        info, edits, check, blockers = predict(self.a, self.b)
        self.assertFalse(blockers)
        self.assertIsInstance(check, dict)
        self.assertEqual(set(edits), {X, Y})
        self.assertGreater(info["refinement_total"], 1)
        self.assertGreaterEqual(info["sample_total"], info["refinement_total"])
        self.assertLessEqual(info["predicted"]["error"], 1e-4)
        self.assertEqual((self.a, self.b), original)
        for key, rows in edits.items():
            self.assertEqual([rows[0], rows[-1]], self.b[1][key])
        # 与二分采样错开。子段最大弦误差由半角决定。
        self.assertGreater(drift(self.b[1], 10, 1.5), 0.01)
        self.assertLess(max(drift(edits, 10, 1+i/127) for i in range(1, 127)), 1e-4)
        loose, _, _, blockers = predict(self.a, self.b, tolerance=0.004)
        self.assertFalse(blockers)
        self.assertLess(loose["refinement_total"], info["refinement_total"])

    def test_midpoint_alias_does_not_hide_two_turns(self):
        # 两整圈的首、尾、中点都稳定，但四分之一与四分之三处误差为直径。
        b = sample(1.5, 720)
        self.assertLess(drift(b[1], 720, 1.5), 1e-12)
        self.assertAlmostEqual(drift(b[1], 720, 1.25), 6)
        info, edits, _, blockers = predict(self.a, b, max_correction=7, tolerance=0.03)
        self.assertFalse(blockers)
        self.assertTrue(edits)
        self.assertLessEqual(info["predicted"]["error"], 0.03)
        merged = dict(b[1])
        merged.update(edits)
        for t in (1.25, 1.5, 1.75):
            self.assertLessEqual(drift(merged, 720, t), 0.03)

    def test_matching_source_needs_no_changes_after_alignment(self):
        b = sample(1.5, matrix=world([1, 2, 3], scale=2, z=pi/2))
        info, edits, _, blockers = predict(self.a, b, mode="MATCH_SOURCE")
        self.assertEqual((blockers, edits, info["refinement_total"]), ([], {}, 0))
        self.assertLess(info["predicted"]["error"], 1e-10)

    def test_limits_never_leak_partial_edits(self):
        for options, code in ((dict(max_depth=1), "DEPTH_LIMIT"), (dict(max_keys=1), "KEY_LIMIT"),
                              (dict(max_correction=0.001), "CORRECTION_LIMIT")):
            with self.subTest(code=code):
                _, edits, _, blockers = predict(self.a, self.b, **options)
                self.assertIn(code, blockers)
                self.assertEqual(edits, {})
        self.b[1][X][-1]["value"] += 0.05
        _, edits, _, blockers = predict(self.a, self.b)
        self.assertIn("PROTECTED_ANCHOR", blockers)
        self.assertEqual(edits, {})

    def test_pagination_never_restricts_edits(self):
        full, edits, _, blockers = predict(self.a, self.b)
        self.assertFalse(blockers)
        page, part, _, blockers = predict(self.a, self.b, limit=1, offset=1)
        self.assertFalse(blockers)
        self.assertEqual(page["items"], full["items"][1:2])
        self.assertEqual(page["next_offset"], 2)
        self.assertEqual(part, edits)

    def test_cannot_subdivide_below_storage_spacing(self):
        end = 1 + 1/4096  # 单精度可精确表示。二等分可存，四等分低于 0.0001 帧。
        for _, curves in (self.a, self.b):
            for keys in curves.values():
                keys[1]["frame"] = end
        _, edits, check, issues = predict(self.a, self.b, end=end)
        self.assertIn("TIME_PRECISION", issues)
        self.assertFalse(edits or check)

    def test_only_available_axis_cannot_cancel_vertical_error(self):
        target = sample(1.5, 360)
        del target[1][Y]
        _, edits, check, issues = predict(self.a, target, max_correction=10)
        self.assertIn("MISSING_TARGET_CHANNEL", issues)
        self.assertNotIn("MULTI_SUPPORT_CONFLICT", issues)
        self.assertFalse(edits or check)

    def test_probe_budgets_do_not_approve_an_incomplete_scan(self):
        for name, code in (("_MAX_PROBES", "SAMPLE_LIMIT"), ("_MAX_CHECK_DEPTH", "PROBE_LIMIT")):
            with self.subTest(name=name), patch("BlenderTools._adaptive." + name, 2 if code == "SAMPLE_LIMIT" else 0):
                _, edits, check, issues = predict(self.a, self.b, mode="MATCH_SOURCE", tolerance=1e-5)
                self.assertIn(code, issues)
                self.assertFalse(edits or check)

    def test_incompatible_head_and_tail_at_same_instant(self):
        def head(length):
            rest = {"Root": bone(length=length), "Tip": bone("Root", (0, length, 0), length=2*length)}
            return prepare(rest, world(), "Root", "Tip", "HEAD")

        # 首尾相同。转过半圈时，骨头保持原位，骨尾需要向上位移 6。
        info, edits, _, blockers = predict(self.a, sample(1.5, 360), [(head(1), head(1.5))], max_correction=7)
        self.assertIn("MULTI_SUPPORT_CONFLICT", blockers)
        self.assertTrue(info["conflicts"])
        self.assertEqual(edits, {})

    def test_parallel_supports_share_a_single_correction(self):
        def other(data, length):
            side = bone("Root", (length, length, 0), length=2*length)
            side["connected"] = False
            data[1]["Other", "rotation_euler", 2] = deepcopy(data[1]["Tip", "rotation_euler", 2])
            return prepare({"Root": bone(length=length), "Other": side}, world(), "Root", "Other", "TAIL")

        pair = (other(self.a, 1), other(self.b, 1.5))
        info, edits, _, blockers = predict(self.a, self.b, [pair])
        self.assertFalse(blockers)
        self.assertEqual(set(edits), {X, Y})
        self.assertFalse(info["conflicts"])
        self.assertLessEqual(info["predicted"]["error"], 1e-4)


if __name__ == "__main__":
    unittest.main()
