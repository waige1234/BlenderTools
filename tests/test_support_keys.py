"""支撑区间保护时刻、线性求值和只增不改的根位移键。"""

from copy import deepcopy
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._keyframe_data import insert_points, patch_curve, points
from BlenderTools._support_keys import evaluate, insert, schedule
from test_keyframe_data import curve, motion
from test_transfer_keys import rows, single


def channels(*components):
    return {("Root", "location", i): points for i, points in enumerate(components)}


class SupportSchedule(unittest.TestCase):
    def test_union_of_all_channels_and_boundaries(self):
        a = channels(rows(-8, -1, 1, 3, 8), rows(-1, 1.5, 3))
        b = channels(rows(-1, 2, 3), rows(-1, 1, 3))
        original = deepcopy((a, b))
        anchors, samples, blockers = schedule(a, b, -1, 3, 2)
        self.assertEqual(blockers, [])
        self.assertEqual(anchors, [-1, 1, 1.5, 2, 3])
        self.assertEqual(samples, [0, 1.25, 1.75, 2.5])
        self.assertEqual((a, b), original)

    def test_fractional_subdivisions_and_sample_budget(self):
        a = channels(rows(0, 1))
        self.assertEqual(schedule(a, a, 0, 1, 3), ([0, 1], [single(1/3), single(2/3)], []))
        a = channels(rows(*range(257)))
        anchors, samples, blockers = schedule(a, a, 0, 255, 16)
        self.assertEqual((len(anchors), len(samples), blockers), (256, 255 * 15, []))
        self.assertEqual(schedule(a, a, 0, 256, 16), ([], [], ["SAMPLE_LIMIT"]))
        for count in (True, 3.5, 1, 17):
            self.assertEqual(schedule(a, a, 0, 1, count), ([], [], ["INVALID_SUPPORT_GRID"]))

    def test_boundary_required_on_every_curve(self):
        a = channels(rows(1, 2))
        for bad in (rows(1, 3), rows(0, 2), rows(1, single(2.0001), 3)):
            self.assertEqual(schedule(a, channels(rows(1, 2), bad), 1, 2, 2),
                             ([], [], ["MISSING_BOUNDARY_KEY"]))
        self.assertEqual(schedule({}, a, 1, 2, 2), ([], [], ["SOURCE_KEYS"]))
        self.assertEqual(schedule(a, channels(rows(1)), 1, 2, 2), ([], [], ["TARGET_KEYS"]))

    def test_invalid_curves_even_outside_window(self):
        a = channels(rows(0, 1))
        for field, value, issue in (("value", float("inf"), "INVALID_SOURCE_KEY"),
                                    ("handle_left", [0, float("nan")], "INVALID_SOURCE_KEY"),
                                    ("interpolation", "BEZIER", "NON_LINEAR_SOURCE")):
            other = rows(-4, 0, 1)
            other[0][field] = value
            self.assertEqual(schedule(channels(other), a, 0, 1, 2), ([], [], [issue]))
            self.assertEqual(insert(other, {0.5: 2}), ([], [issue.replace("SOURCE", "TARGET")]))
        self.assertEqual(schedule(channels(rows(0, 1, -1)), a, 0, 1, 2), ([], [], ["TIME_PRECISION"]))

    def test_collision_before_or_after_rounding(self):
        a = channels(rows(0, 1, 2))
        for t in (1 + 1e-8, 1.00009, 1.00019):
            self.assertEqual(schedule(a, channels(rows(0, t, 2)), 0, 2, 2), ([], [], ["TIME_PRECISION"]))
        large = channels(rows(65536, 65536.0078125))
        self.assertEqual(schedule(large, large, 65536, 65536.0078125, 2), ([], [], ["TIME_PRECISION"]))


class SupportKeys(unittest.TestCase):
    def isolated_curve(self):
        action = motion()
        action.users = 0
        c = curve(action)
        keys = c.keyframe_points
        for p in keys:
            p.interpolation = "LINEAR"
        keys.sort = lambda: list.sort(keys, key=lambda p: p.co[0])
        c.evaluate = lambda f: next(p.co[1] for p in keys if p.co[0] == f)
        c.update = lambda: self.fail("should not recalculate old handles")
        return c

    def test_append_retains_old_points_and_settings(self):
        c = self.isolated_curve()
        original = list(c.keyframe_points)
        planned, _ = insert(points(c), {2.5: -1.25})
        self.assertEqual(insert_points(c, planned), planned)
        for old, kept in zip(original, c.keyframe_points[::2], strict=True):
            self.assertIs(old, kept)

    def test_refuse_modified_old_key_and_recalculated_handle(self):
        c = self.isolated_curve()
        original = points(c)
        planned, _ = insert(original, {2.5: -1.25})
        planned[0]["value"] += 1
        with self.assertRaises(QueryError):
            insert_points(c, planned)
        self.assertEqual(points(c), original)
        keys = c.keyframe_points
        sort = keys.sort

        def tamper():
            sort()
            keys[-1].handle_left = (4., 1.)

        keys.sort = tamper
        with self.assertRaises(QueryError) as raised:
            insert_points(c, insert(original, {2.5: -1.25})[0])
        self.assertEqual(raised.exception.code, "CHANGE_MISMATCH")

    def test_constant_extrapolation_and_linear_interpolation(self):
        original = rows(-3, -1, 3)
        self.assertEqual([evaluate(original, t) for t in (-4, -3, -2, -1, 0, 2, 3, 4)],
                         [0.25, 0.25, 0.75, 1.25, 1.5, 2, 2.25, 2.25])

    def test_original_keys_unchanged_and_insertions_detached(self):
        old = rows(-2, 0, 1, 3)
        old[0].update(select_control_point=True, select_left_handle=True, select_right_handle=True)
        old[1].update(type="BREAKDOWN", period=2.0)
        before = deepcopy(old)
        merged, issues = insert(old, {0.75: -2, 0.25: 1/3})
        self.assertEqual(issues, [])
        self.assertEqual([r["frame"] for r in merged], [-2, 0, 0.25, 0.75, 1, 3])
        self.assertEqual(merged[:2] + merged[-2:], before)
        self.assertEqual([r["value"] for r in merged[2:4]], [single(1/3), -2])
        for row in merged[2:4]:
            self.assertEqual((row["interpolation"], row["handle_left_type"], row["handle_right_type"]),
                             ("LINEAR", "VECTOR", "VECTOR"))
            self.assertFalse(row["select_control_point"] or row["select_left_handle"] or row["select_right_handle"])
        action = motion()
        action.users = 0
        self.assertEqual(patch_curve(curve(action), merged), merged)
        merged[0]["handle_left"][0] += 10
        merged[2]["handle_right"][0] = 99
        self.assertNotEqual(merged[2]["handle_left"], merged[2]["handle_right"])
        self.assertEqual(old, before)
        self.assertEqual(insert(old, {}), (before, []))

    def test_block_entire_curve_on_invalid_or_colliding_additions(self):
        original = rows(0, 1, 2)
        for t in (0, 1, 2, 0.99995, 1e-90, 0.50005, True, "1", float("nan")):
            self.assertEqual(insert(original, {0.5: 0, t: 2}), ([], ["TIME_PRECISION"]))
        for bad in (True, float("inf"), "5", 1e-90, 1e45):
            self.assertEqual(insert(original, {0.5: 0, 1.5: bad}), ([], ["VALUE_PRECISION"]))
        self.assertEqual(insert(original, {-1: 0}), ([], ["OUTSIDE_CURVE"]))
        self.assertEqual(insert(rows(4095, 4097), {4096 - 0.00006: 0, 4096 + 0.00006: 1}),
                         ([], ["TIME_PRECISION"]))

    def test_timeout_propagates(self):
        a = rows(0, 1)
        for func, args in ((schedule, (channels(a), channels(a), 0, 1, 2)),
                           (insert, (a, {0.5: 1})), (evaluate, (a, 0.5))):
            with self.assertRaises(QueryError) as e, time_budget(1e-12):
                func(*args)
            self.assertEqual(e.exception.code, "TIMEOUT")
