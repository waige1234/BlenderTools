"""同一曲线内的区间时间规划。只用合成关键帧，核对保护策略和快照独立性。"""

from copy import deepcopy
import json
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._keyframe_values import arrange, destination_end, validate_interval


def spec(start=1, end=3, destination=6, operation="COPY", include_start=True, include_end=True):
    return validate_interval(start, end, destination, operation, include_start, include_end)


def key(frame):
    return dict(frame=frame, value=7, handle_left=[frame-0.5, 6], handle_right=[frame+0.25, 8],
                interpolation="BEZIER", handle_left_type="FREE", handle_right_type="FREE", type="BREAKDOWN",
                easing="AUTO", amplitude=0.5, period=0.25, back=1, select_control_point=False)


class KeyframeValuesTests(unittest.TestCase):
    def plan(self, frames, settings, limit=10):
        points = [key(frame) for frame in frames]
        initial = deepcopy(points)
        summary, planned = arrange(points, settings, limit)
        self.assertEqual(points, initial)
        self.assertEqual((summary["before_total"], summary["after_total"]), (len(points), len(planned)))
        if summary["blockers"]:
            self.assertEqual(planned, initial)
        json.dumps((summary, planned), allow_nan=False)
        return summary, [p["frame"] for p in planned]

    def test_valid_interval_and_precision(self):
        args = spec(-1048574, -1048574, 1048574, "MOVE")
        self.assertEqual(args, dict(start=-1048574, end=-1048574, destination=1048574, operation="MOVE",
                                    include_start=True, include_end=True))
        self.assertEqual(spec(0.1, 1, 2)["start"], 0.10000000149011612)
        for bad in (dict(start=2, end=1), dict(start=1, end=1+1e-9), dict(destination=1+1e-9),
                    dict(destination=1048573), dict(start=100000.1, end=100001)):
            with self.subTest(bad=bad), self.assertRaises(QueryError) as exc:
                spec(**bad)
            self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")

    def test_reject_invalid_arguments(self):
        invalid = (None, True, "0", [], float("nan"), float("-inf"), 1048575, -1048575, 10**400, 1e-60)
        for name, values in (("start", invalid), ("end", invalid), ("destination", invalid),
                             ("include_start", (1, None, "true")), ("include_end", (0, None)),
                             ("operation", ("copy", True, "SWAP", None, []))):
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(QueryError) as exc:
                    spec(**{name: value})
                self.assertEqual(exc.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(exc.exception.details["parameter"], name)
        for limit in (False, 0, -1, 101):
            with self.assertRaises(QueryError):
                arrange([], spec(), limit)

    def test_independent_copy_and_handle_translation(self):
        points = [key(-1.25), key(1.5)]
        points[0]["metadata"] = ["keep"]
        original = deepcopy(points)
        summary, planned = arrange(points, spec(-1.25, 1.5, -7), 1)
        self.assertEqual((summary["source_total"], summary["changed_count"], summary["relation"]), (2, 2, "DISJOINT"))
        self.assertTrue(summary["changes_truncated"])
        self.assertEqual(summary["changes"], [dict(before=-1.25, after=-7)])
        self.assertEqual(planned, [dict(key(-7), metadata=["keep"]), key(-4.25), *points])
        planned[0]["metadata"].append("edit")
        planned[0]["handle_left"][0] = 0
        self.assertEqual(planned[2:], original)
        planned[2]["handle_right"][1] = 0
        self.assertEqual(points, original)

    def test_move_uses_snapshot_both_directions(self):
        for dest, expected in ((2, [0, 2, 3, 4, 6]), (0.5, [0, 0.5, 1.5, 2.5, 6])):
            summary, frames = self.plan([0, 1, 2, 3, 6], spec(destination=dest, operation="MOVE"))
            self.assertEqual((summary["relation"], summary["blockers"], summary["changed_count"]), ("OVERLAP", [], 3))
            self.assertEqual(frames, expected)
        summary, frames = self.plan([1, 2, 3, 4], spec(destination=2, operation="MOVE"))
        self.assertEqual((summary["conflict_total"], summary["blockers"]), (1, ["KEY_CONFLICT"]))
        self.assertEqual(summary["conflicts"][0]["existing_frame"], 4)

    def test_copy_true_overlap_even_when_sparse(self):
        summary, _ = self.plan([1], spec(destination=2))
        self.assertEqual((summary["relation"], summary["blockers"]), ("OVERLAP", ["COPY_OVERLAP"]))
        summary, _ = self.plan([1, 2, 3], spec(destination=2))
        self.assertEqual(summary["blockers"], ["COPY_OVERLAP", "KEY_CONFLICT"])
        self.assertEqual(summary["conflict_total"], 2)

    def test_touching_intervals_and_open_boundaries(self):
        summary, _ = self.plan([1, 2, 3], spec(destination=3))
        self.assertEqual((summary["relation"], summary["conflict_total"]), ("TOUCH", 1))
        self.assertEqual(summary["conflicts"], [dict(kind="EXACT", source_frame=1, target_frame=3,
                                                     existing_frame=3, endpoint=True, target_endpoint=True)])
        summary, frames = self.plan([1, 2, 3], spec(destination=3, include_start=False))
        self.assertEqual((summary["blockers"], frames), ([], [1, 2, 3, 4, 5]))
        summary, frames = self.plan([1, 2, 3], spec(destination=-1, include_end=False))
        self.assertEqual((summary["relation"], frames), ("TOUCH", [-1, 0, 1, 2, 3]))
        summary, frames = self.plan([1, 2, 3, 6, 8], spec(include_start=False, include_end=False))
        self.assertEqual((summary["source_total"], frames), (1, [1, 2, 3, 6, 7, 8]))

    def test_occupied_interval_and_limit(self):
        settings = spec(operation="MOVE")
        summary, _ = self.plan([1, 3, 6, 6.5, 7, 8], settings, limit=1)
        self.assertEqual((summary["conflict_total"], len(summary["conflicts"])), (4, 1))
        self.assertTrue(summary["conflicts_truncated"] and summary["changes_truncated"])
        self.assertEqual(summary["blockers"], ["KEY_CONFLICT"])
        summary, _ = self.plan([1, 3, 6.5, 7.75], settings)
        self.assertEqual([x["kind"] for x in summary["conflicts"]], ["OCCUPIED", "OCCUPIED"])
        self.assertEqual([x["target_frame"] for x in summary["conflicts"]], [6, 8])
        self.assertFalse(any(x["endpoint"] for x in summary["conflicts"]))

    def test_near_collision_across_boundary(self):
        summary, _ = self.plan([1, 5.99995, 6.00005], spec(end=1))
        self.assertEqual(summary["conflict_total"], 2)
        self.assertTrue(all(x["kind"] == "NEAR" for x in summary["conflicts"]))
        summary, frames = self.plan([1, 5.999, 6.001], spec(end=1))
        self.assertEqual((summary["blockers"], frames), ([], [1, 5.999, 6, 6.001]))

    def test_same_or_empty_no_change(self):
        for operation in ("MOVE", "COPY"):
            summary, frames = self.plan([1, 2, 3], spec(destination=1, operation=operation))
            self.assertEqual((summary["source_total"], summary["relation"]), (3, "SAME"))
            self.assertEqual((summary["changes"], summary["blockers"], frames), ([], [], [1, 2, 3]))
        for frames, args in (([], spec()), ([9], spec(destination=2)),
                             ([1], spec(end=1, include_start=False)), ([1], spec(end=1, include_end=False))):
            summary, _ = self.plan(frames, args)
            self.assertEqual((summary["source_total"], summary["changed_count"], summary["blockers"]), (0, 0, []))
        summary, frames = self.plan([1], spec(end=1, destination=7.25))
        self.assertEqual((summary["changed_count"], frames), (1, [1, 7.25]))

    def test_single_precision_collapse_and_handle_drift(self):
        summary, _ = self.plan([1, 1.01], spec(1, 2, 1000000))
        self.assertIn("TIME_PRECISION", summary["blockers"])
        self.assertEqual(summary["conflicts"][0]["kind"], "COLLAPSED")
        summary, _ = self.plan([1, 1.00005], spec())
        self.assertEqual(summary["conflicts"][0]["kind"], "NEAR_TARGET")
        p = key(1)
        p["handle_left"][0] = 0.99
        summary, planned = arrange([p], spec(1, 1, 1000000), 1)
        self.assertGreater(summary["max_time_error"], summary["tolerance"])
        self.assertEqual((summary["blockers"], planned), (["TIME_PRECISION"], [p]))

    def test_open_endpoints_cannot_be_reached_by_rounding(self):
        for frame, start, end, edge in ((0.00005, False, True, 1000000), (0.99995, True, False, 1000001)):
            for operation in ("COPY", "MOVE"):
                settings = spec(0, 1, 1000000, operation, start, end)
                point = dict(key(frame), handle_left=[frame, 6], handle_right=[frame, 8])
                with self.subTest(frame=frame, operation=operation):
                    summary, planned = arrange([point], settings, 1)
                    self.assertLess(summary["max_time_error"], summary["tolerance"])
                    self.assertEqual(summary["changes"][0]["after"], edge)
                    self.assertEqual((summary["blockers"], planned), (["TIME_PRECISION"], [point]))

    def test_destination_end_uses_keyframe_precision(self):
        settings = spec(1.1, 1.2, 11.1)
        stop = destination_end(settings)
        summary, frames = self.plan([settings["end"]], settings)
        self.assertEqual(stop, 11.200000762939453)
        self.assertEqual((summary["destination_end"], frames[-1]), (stop, stop))
        self.assertFalse(summary["blockers"])

    def test_damaged_or_unordered_source(self):
        for frames in ([2, 1], [1, 1]):
            summary, _ = self.plan(frames, spec())
            self.assertIn("UNSORTED_KEYS", summary["blockers"])
        for broken in (None, {}, dict(key(2), frame=1e30), dict(key(2), frame=float("nan")),
                       dict(key(2), value=True), dict(key(2), handle_left=[]),
                       dict(key(2), handle_right=[0, float("inf")]), dict(key(2), back=float("nan"))):
            with self.subTest(point=broken), self.assertRaises(QueryError) as exc:
                arrange([key(1), broken], spec(), 1)
            self.assertEqual(exc.exception.code, "INVALID_RESULT")
            self.assertEqual(exc.exception.details["index"], 1)

    def test_cooperative_timeout(self):
        with self.assertRaises(QueryError) as exc, time_budget(1e-20):
            arrange([key(1)], spec(), 1)
        self.assertEqual(exc.exception.code, "TIMEOUT")
