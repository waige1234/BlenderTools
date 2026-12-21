"""用双等长铰链验证局部 IK 的只读入口、按误差插键和整批保护。"""

from copy import deepcopy
from math import acos, atan2, cos, dist, hypot, pi, sin, tau
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._ik_support import solve
from BlenderTools._support_fk import prepare
from test_adaptive import value
from test_retarget_map import bone
from test_support_fk import world
from test_transfer_keys import rows, single


TOOL = "plan_support_ik"
ROOT = ("Root", "location", 0)
SIDES = (("Upper.L", "Lower.L", 1), ("Upper.R", "Lower.R", -1))


class Entry(unittest.TestCase):
    def test_offline_contract_and_frozen_inputs(self):
        info = bt.help(TOOL)
        self.assertTrue(info["batch"] and info["read_only"])
        self.assertEqual((info["max_supports"], info["support_points"], info["hinge"],
                          info["angle_unit"], info["chain_length"]), (8, ["TAIL"], "LOCAL_Z", "RADIANS", 2))
        args = info["example"]["args"]
        with patch.dict(sys.modules, {"bpy": None}):
            self.assertEqual(bt.call(TOOL, **args)["error"]["code"], "NO_HOST")
        args["supports"] = [dict(bone=str(i), point="TAIL") for i in range(8)]
        spec = bt.PLANNERS[TOOL](**dict(args, max_angle=pi)).spec
        args["supports"][0]["bone"] = "Other"
        self.assertEqual(spec["supports"][0]["bone"], "0")
        self.assertNotIn("max_correction", spec)
        self.assertEqual((spec["action"], spec["max_depth"], spec["max_keys"]), ("SUPPORT_IK", 8, 1024))

    def test_invalid_batch_stops_before_first_read(self):
        args = bt.help(TOOL)["example"]["args"]
        points = [dict(bone=str(i), point="TAIL") for i in range(9)]
        bad = (dict(max_angle=True), dict(max_angle=0), dict(max_angle=pi+.01), dict(max_angle=float("nan")),
               dict(supports=[]), dict(supports=points), dict(supports=points[:1]*2),
               dict(supports=[dict(bone="A", point="HEAD")]), dict(tolerance=0), dict(max_correction=.01),
               dict(max_depth=13), dict(max_keys=False), dict(mode="AUTO"), dict(end=args["start"]))
        for changes in bad:
            with self.subTest(changes=changes), patch.object(bt, "_read") as read:
                result = bt.batch([dict(tool="scene"), dict(tool=TOOL, args=dict(args, **changes))])
                self.assertEqual((result["phase"], result["failed_index"], result["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()


def z(name):
    return name, "rotation_euler", 2


def track(*values):
    keys = rows(1, 3)
    for key, v in zip(keys, values, strict=True):
        key.update(value=single(v), type="EXTREME", handle_left_type="FREE", handle_right_type="FREE")
    return keys


def sample(length, direction=1):
    # 两端的根运动使每个骨尾保持原点。左右肘各在相反的半平面弯曲。
    root = (0, direction*length/1.5)
    rest, curves, chains = {"Root": bone(length=length)}, {ROOT: track(*root)}, []
    for upper, lower, sign in SIDES:
        a = rest[upper] = bone("Root", (sign*length/4, length, 0), length=length)
        a["connected"] = False
        rest[lower] = bone(upper, a["tail"], length=length)
        chains.append(prepare(rest, world(), "Root", lower, "TAIL"))
        # 等腰三角形底边的中垂线平分顶角。
        angles = []
        for x in root:
            dx, dy = sign*.375*length-x, 1.5*length
            half = sign*acos(hypot(dx, dy)/(2*length))
            angles.append((atan2(-dx, dy)-half, 2*half))
        curves[z(upper)], curves[z(lower)] = [track(*column) for column in zip(*angles)]
    return chains, curves


def tip(curves, side, t, length=1.5):
    upper, lower, sign = SIDES[side]
    u, v = (value(curves[z(name)], t) for name in (upper, lower))
    return (value(curves[ROOT], t) + length*(sign/4-sin(u)-sin(u+v)), length*(1+cos(u)+cos(u+v)), 0)


class SupportIK(unittest.TestCase):
    def setUp(self):
        self.src, self.dst = sample(1), sample(1.5)
        self.settings = {name: dict(locked=False, limits=None) for a, b, _ in SIDES for name in (a, b)}

    def predict(self, count=2, **options):
        spec = dict(dict(start=1, end=3, mode="PLANT", tolerance=.001, max_angle=.3,
                         max_depth=8, max_keys=1024, limit=100, offset=0), **options)
        return solve(spec, 1.5, "Root", (self.src[0][:count], self.dst[0][:count]),
                     (self.src[1], self.dst[1]), 2, settings=self.settings)

    def blocked(self, code, **options):
        info, edits, check, issues = self.predict(**options)
        self.assertIn(code, issues)
        self.assertEqual((edits, check, info["items"]), ({}, None, []))
        return info["conflicts"]

    def test_conflicting_supports_recovered_on_same_unkeyed_grid(self):
        original = deepcopy((self.src, self.dst, self.settings))
        info, edits, check, issues = self.predict()
        self.assertEqual(issues, [])
        self.assertGreater(info["root_conflicts"], 0)
        self.assertEqual(set(edits), {z(name) for name in self.settings})
        self.assertEqual(check["root"], [.5, 0, 0])
        self.assertLessEqual(info["predicted"]["linear_bound"], .001)
        merged = {**self.dst[1], **edits}
        for key, keys in edits.items():
            self.assertEqual([keys[0], keys[-1]], self.dst[1][key])
            self.assertTrue(all(p["interpolation"] == "LINEAR" for p in keys))
        for i, p in enumerate(info["predicted"]["per_support"]):
            first = tip(merged, i, 1)
            self.assertGreater(p["before"], .02)
            self.assertLessEqual(p["after"], .001)
            self.assertLess(dist(check["after"][i], first), 1e-6)
            self.assertLess(max(dist(tip(merged, i, 1+k/127), first) for k in range(1, 254)), .001)
        self.assertEqual((self.src, self.dst, self.settings), original)

    def test_single_side_and_pagination_do_not_expand_or_reduce_edits(self):
        info, edits, _, issues = self.predict(count=1)
        self.assertFalse(issues)
        self.assertEqual(set(edits), {z("Upper.L"), z("Lower.L")})
        self.assertEqual(info["root_conflicts"], 0)
        page, changes, _, issues = self.predict(count=1, offset=1, limit=1)
        self.assertFalse(issues)
        self.assertEqual((page["items"], page["next_offset"]), (info["items"][1:2], 2))
        self.assertEqual(edits, changes)

    def test_match_source_distinguishes_absolute_slide_from_extra_error(self):
        info, edits, _, issues = self.predict(mode="MATCH_SOURCE")
        self.assertEqual((edits, issues, info["item_total"]), ({}, [], 0))
        self.src = sample(1, -1)
        _, edits, _, issues = self.predict(mode="MATCH_SOURCE", max_angle=1.)
        self.assertFalse(issues)
        self.assertTrue(edits)
        merged = {**self.dst[1], **edits}
        for i in range(2):
            def delta(curves, t, length):
                return [a-b for a, b in zip(tip(curves, i, t, length), tip(curves, i, 1, length))]

            self.assertGreater(hypot(*delta(merged, 2, 1.5)), .02)
            for k in range(1, 127):
                t = 1+2*k/127
                self.assertLess(dist(delta(merged, t, 1.5), [1.5*x for x in delta(self.src[1], t, 1)]), .001)

    def test_sparse_rotation_tracks_protect_source_only_anchor(self):
        # 仅源根在早期子帧有键。目标误差已在容限内，需要在加密段左端补保护键。
        t = 1+1/512
        self.src[1][ROOT].insert(1, dict(self.src[1][ROOT][0], frame=t, value=single((t-1)/3)))
        info, edits, _, issues = self.predict(count=1)
        self.assertFalse(issues)
        self.assertEqual(info["anchor_total"], 3)
        for key, keys in edits.items():
            self.assertEqual(len(keys), info["item_total"]+3)
            self.assertEqual(keys[1]["frame"], t)
            self.assertEqual(keys[1]["value"], single(value(self.dst[1][key], t)))
        self.blocked("KEY_LIMIT", count=1, max_keys=2*info["item_total"])

    def test_old_keys_are_protected_even_when_only_source_has_a_key(self):
        self.src[1][ROOT].insert(1, dict(self.src[1][ROOT][0], frame=2, value=single(1/3)))
        rows = self.blocked("PROTECTED_ANCHOR", offset=1, limit=1)
        self.assertEqual([(p["support"], p["frame"]) for p in rows], [(1, 2)])

    def test_limits_block_entire_request_even_if_first_side_succeeded(self):
        _, edits, _, issues = self.predict()
        self.assertFalse(issues)
        total = sum(len(track)-2 for track in edits.values())
        for options, code in ((dict(max_keys=total-1), "KEY_LIMIT"), (dict(max_angle=.001), "IK_ANGLE_LIMIT"),
                              (dict(max_depth=1), "DEPTH_LIMIT")):
            with self.subTest(code=code):
                self.blocked(code, **options)
        self.settings["Lower.R"]["locked"] = True
        self.assertEqual(self.blocked("IK_LOCKED")[0]["support"], 1)

    def test_joint_limit_only_hit_between_original_keys(self):
        upper = max(p["value"] for p in self.dst[1][z("Lower.L")])
        self.assertLess(upper, 1.42)
        self.settings["Lower.L"]["limits"] = [0, 1.42]
        row = self.blocked("IK_JOINT_LIMIT")[0]
        self.assertEqual((row["bone"], row["frame"]), ("Lower.L", 2))

    def test_missing_and_off_axis_channels(self):
        self.dst[1]["Lower.R", "rotation_euler", 1] = track(.1, .1)
        del self.dst[1][z("Upper.L")]
        rows = self.blocked("MISSING_TARGET_CHANNEL")
        self.assertIn("IK_ROTATION", [r["reason"] for r in rows])

    def test_overlap_is_not_solved_as_independent_branches(self):
        # 两个末端拥有同一上段，即使初始位置相同也不能逐支写入。
        first = bone("Root", (.375, 1.5, 0), length=1.5)
        rest = {"Root": bone(length=1.5), "Upper.L": first,
                "Lower.R": bone("Upper.L", first["tail"], length=1.5)}
        self.dst[0][1] = prepare(rest, world(), "Root", "Lower.R", "TAIL")
        self.dst[1][z("Lower.R")] = deepcopy(self.dst[1][z("Lower.L")])
        rows = self.blocked("IK_OVERLAP")
        self.assertEqual([p["bone"] for p in rows], ["Upper.L", "Upper.L"])

    def test_equal_endpoints_do_not_hide_full_turn_across_singularities(self):
        self.dst[1][z("Lower.R")][1]["value"] += tau
        row = self.blocked("IK_SINGULAR")[0]
        self.assertEqual((row["bone"], row["support"]), ("Lower.R", 1))

    def test_source_rotation_can_request_unreachable_goal_between_keys(self):
        self.src[1]["Root", "rotation_euler", 0] = track(0, tau)
        row = self.blocked("IK_UNREACHABLE", mode="MATCH_SOURCE")[0]
        self.assertEqual(row["frame"], 2)
        self.assertGreater(row["distance"], 0)


if __name__ == "__main__":
    unittest.main()
