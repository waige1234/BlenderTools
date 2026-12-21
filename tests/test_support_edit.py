"""支撑修正的离线入口、预测、保护和作用域。"""

from copy import deepcopy
from math import cos, pi, radians, sin
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _support_edit as edit
from BlenderTools._core import QueryError
from BlenderTools._support_fk import prepare
from BlenderTools._support_values import solve
from test_retarget_map import bone
from test_support_fk import world
from test_transfer_keys import rows


TOOL = "plan_support_edit"


def args(**options):
    return dict(bt.help(TOOL)["example"]["args"], **options)


class Entry(unittest.TestCase):
    def test_contract(self):
        info = bt.help(TOOL)
        self.assertTrue(info["batch"] and info["read_only"])
        self.assertEqual(info["modes"], ["PLANT", "MATCH_SOURCE"])
        self.assertEqual(info["max_supports"], 1)
        self.assertIn(TOOL, bt.PLANNERS)
        with patch.dict(sys.modules, {"bpy": None}):
            self.assertEqual(bt.call(TOOL, **args())["error"]["code"], "NO_HOST")

    def test_validation_precedes_host(self):
        bad = (dict(start=True), dict(end=0), dict(start=9), dict(end=1.000000001), dict(subdivisions=True),
               dict(start=-1048575), dict(subdivisions=1), dict(subdivisions=17), dict(subdivisions=2.5),
               dict(max_correction=0), dict(max_correction=True), dict(max_correction=float("inf")),
               dict(tolerance=float("nan")), dict(tolerance=0), dict(mode="MATCH"), dict(mode=None),
               dict(supports=[]), dict(supports=[dict(bone=b, point="HEAD") for b in ("a", "b")]),
               dict(limit=101), dict(offset=False), dict(target_uid=1), dict(target_slot_handle=False))
        for options in bad:
            with self.subTest(options=options), patch.object(bt, "_read") as read:
                r = bt.batch([dict(tool="scene"), dict(tool=TOOL, args=args(**options))])
                self.assertEqual((r["phase"], r["failed_index"], r["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()

    def test_inputs_frozen_rebuilt_on_execute(self):
        params = args(mapping=[dict(source="Root", target="A")])
        request = edit.plan_support_edit(**params)
        params["supports"].clear()
        params["mapping"][0]["target"] = "B"
        self.assertEqual(request.spec["supports"], args()["supports"])
        self.assertEqual(request.spec["mapping"][0]["target"], "A")
        with patch.object(edit, "assess", return_value=({"ready": True}, None, {})) as assess:
            with self.assertRaises(QueryError) as e:
                edit.execute(request, {"ready": True, "uid": 9}, False, {})
            self.assertEqual(e.exception.code, "STALE_PLAN")
            assess.assert_called_once_with(request.spec)


def sample(length=1, angle=10, matrix=None):
    chain = prepare({"Root": bone(length=length), "Tip": bone("Root", (0, length, 0), length=2*length)},
                    matrix or world(), "Root", "Tip", "TAIL")
    curves = {}
    theta = radians(angle)
    for key, x in ((("Root", "location", 0), 2*length*sin(theta)),
                   (("Root", "location", 1), 2*length*(1-cos(theta))),
                   (("Tip", "rotation_euler", 2), theta)):
        keys = rows(1, 2)
        keys[0]["value"], keys[1]["value"] = 0., x
        curves[key] = keys
    return chain, curves


def predict(a, b, **changes):
    spec = dict(dict(start=1, end=2, subdivisions=2, tolerance=2e-5, mode="PLANT",
                     max_correction=1., offset=0, limit=5), **changes)
    return solve(spec, 1.5, "Root", (a[0], b[0]), (a[1], b[1]), 1.5)


class Prediction(unittest.TestCase):
    def setUp(self):
        self.source, self.target = sample(), sample(1.5)

    def test_relative_and_absolute_are_distinct(self):
        originals = deepcopy((self.source, self.target))
        report, updates, _, errors = predict(self.source, self.target, mode="MATCH_SOURCE")
        self.assertEqual((errors, updates), ([], {}))
        self.assertLess(report["before_peaks"]["extra"], 1e-12)
        report, updates, check, errors = predict(self.source, self.target)
        self.assertEqual(errors, [])
        self.assertEqual(len(updates), 2)
        self.assertAlmostEqual(report["before_peaks"]["target_drift"], 3*(1-cos(radians(5))))
        self.assertLess(report["predicted"]["target_drift"], 1e-6)
        self.assertGreater(report["predicted"]["extra"], 0.01)
        self.assertNotEqual(check["before"], check["after"])
        self.assertEqual(originals, (self.source, self.target))
        for key, points in updates.items():
            self.assertEqual(points[::2], self.target[1][key])

    def test_equal_magnitude_opposite_direction_in_rotated_space(self):
        target = sample(1.5, -10, world(offset=[1, 2, 3], scale=2, z=radians(90)))
        report, changes, _, errors = predict(self.source, target, mode="MATCH_SOURCE")
        self.assertFalse(errors)
        before = report["before_peaks"]
        self.assertAlmostEqual(before["expected_drift"], before["target_drift"])
        self.assertGreater(before["error"], 0.001)
        self.assertLess(report["predicted"]["error"], 1e-6)
        self.assertTrue(changes)

    def test_limits_and_unreachable_anchors_fail_closed(self):
        info, changes, check, blockers = predict(self.source, self.target, max_correction=0.001)
        self.assertIn("CORRECTION_LIMIT", blockers)
        self.assertFalse(changes or check)
        self.assertGreater(info["correction_peak"], 0.001)
        self.target[1]["Root", "location", 0][-1]["value"] += 0.05
        info, changes, check, blockers = predict(self.source, self.target)
        self.assertIn("PROTECTED_ANCHOR", blockers)
        self.assertEqual(info["anchor_conflicts"][0]["frame"], 2)
        self.assertFalse(changes or check)

    def test_pagination_does_not_limit_changes(self):
        report, full, _, errors = predict(self.source, self.target, subdivisions=4)
        page, part, _, _ = predict(self.source, self.target, subdivisions=4, offset=1, limit=1)
        self.assertFalse(errors)
        self.assertEqual(page["items"], report["items"][1:2])
        self.assertEqual(page["next_offset"], 2)
        self.assertEqual(full, part)

    def test_missing_root_axis(self):
        # 旋转完整一圈，首尾相同，但中点需要沿 Y 的补偿。
        target = sample(1.5, 360)
        del target[1]["Root", "location", 1]
        _, edits, check, blockers = predict(self.source, target, max_correction=7)
        self.assertIn("MISSING_TARGET_CHANNEL", blockers)
        self.assertFalse(edits or check)

    def test_sparse_root_channel_retains_other_channels_anchor(self):
        # X 的中间时刻没有键。Y 和旋转恰使三个保护时刻均稳定。
        key = ("Root", "location", 0)
        curves = self.target[1]
        for channel, values in ((key, [0, 0]), (("Root", "location", 1), [0, 6, 0]),
                                (("Tip", "rotation_euler", 2), [0, pi, 0])):
            points = rows(1, 2) if len(values) == 2 else rows(1, 1.5, 2)
            for p, value in zip(points, values, strict=True):
                p["value"] = value
            curves[channel] = points
        info, edits, check, errors = predict(self.source, self.target, max_correction=4)
        self.assertFalse(errors)
        self.assertEqual(info["anchor_total"], 3)
        self.assertEqual([p["frame"] for p in edits[key]], [1, 1.25, 1.5, 1.75, 2])
        self.assertEqual(edits[key][2]["value"], 0)
        self.assertEqual(check["before"], check["after"])


if __name__ == "__main__":
    unittest.main()
