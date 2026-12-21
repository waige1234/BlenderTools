"""离线核对精确权重和成批归一化，输入均为合成的原始组记录。"""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._plans import digest
from BlenderTools._weight_values import propose, validate


def args(**overrides):
    return dict(dict(uid=11, modifier="骨架", armature_uid=12, indices=[0],
                     operation="NORMALIZE", values=None, max_influences=4, tolerance=1e-5, limit=10),
                **overrides)


def vertices(*rows):
    return [SimpleNamespace(index=i, groups=[SimpleNamespace(group=g, weight=w) for g, w in row])
            for i, row in enumerate(rows)]


class WeightValueTests(unittest.TestCase):
    def setUp(self):
        kinds = ["DEFORM"] * 4 + ["AUXILIARY", "UNMATCHED"]
        names = ["A", "B", "C", "D", "辅助", "遮罩"]
        self.groups = {i: dict(index=i, name=name, locked=i in (0, 3), kind=kinds[i])
                       for i, name in enumerate(names)}

    def run_plan(self, rows, **kwargs):
        spec = validate(**args(**kwargs))
        before = deepcopy((spec, self.groups, rows))
        details, blockers, changes = propose(spec, self.groups, rows)
        self.assertEqual((spec, self.groups, rows), before)
        self.assertEqual(details["change_total"], len(changes))
        self.assertEqual(details["changes"], changes[:spec["limit"]])
        self.assertEqual(details["changed_count"], len({c["vertex"] for c in changes}))
        self.assertEqual(json.loads(json.dumps(details, allow_nan=False)), details)
        return details, blockers, changes

    def test_validation_requires_explicit_identity_scope_operation_and_limits(self):
        cases = dict(uid=[False, 0], armature_uid=[None, True, -2], modifier=[None, "", " ", 5, "x\0"],
                     indices=[None, [], [True], [1.0], [1, 1], [-1], [2**31], list(range(10001))],
                     operation=[{}, "set", "ADD", None], values=[{}, {"B": 1}],
                     max_influences=[False, 0, 1.0, 2**31], tolerance=[-1, 1, True, float("nan")],
                     limit=[True, 0, 101])
        for key, inputs in cases.items():
            for value in inputs:
                with self.subTest(key=key), self.assertRaises(QueryError) as raised:
                    validate(**args(**{key: value}))
                self.assertEqual(raised.exception.code, "INVALID_ARGUMENT")
                self.assertEqual(raised.exception.details["parameter"], key)

    def test_set_requires_group_names_and_finite_representable_weights(self):
        invalid = [None, {}, [], {None: 1}, {" ": 1}, {"坏" * 22: 1}, {"\ud800": 1}, {"错\0": 1}]
        invalid.extend({"B": v} for v in (True, "0.5", [], 1.01, -1, float("nan"), float("inf"), 2**-151))
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(QueryError) as raised:
                validate(**args(operation="SET", values=value))
            self.assertEqual(raised.exception.details["parameter"], "values")

    def test_spec_is_independent_sorted_and_rounded_once(self):
        values, indices = {"C": 0.1, "B": 2**-149}, [3, 1]
        spec = validate(**args(operation="SET", indices=indices, values=values))
        indices.clear()
        values.clear()
        self.assertEqual(spec["action"], "WEIGHT_EDIT")
        self.assertEqual(spec["indices"], [1, 3])
        self.assertEqual(spec["values"], {"B": 2**-149, "C": 0.10000000149011612})
        self.assertEqual(list(spec["values"]), ["B", "C"])
        restored = json.loads(json.dumps(spec))
        restored.pop("action")
        self.assertEqual(spec, validate(**restored))

    def test_zero_written_as_json_integer_retains_guard(self):
        first = validate(**args(operation="SET", values={"B": -0.0}, tolerance=0.0))
        second = validate(**args(operation="SET", values={"B": 0}, tolerance=0))
        self.assertEqual(digest(first), digest(second))

    def test_set_existing_zeros_no_implicit_normalization_and_complete_changes(self):
        rows = vertices([(0, 0.25), (1, 0.25), (2, 0), (4, 1), (5, 0.5)], [(1, 1)],
                        [(1, 0), (2, 1)])
        info, reasons, changes = self.run_plan(rows, operation="SET", indices=(2, 0),
                                              values={"B": 0, "C": 0.5}, limit=1)
        self.assertFalse(reasons)
        self.assertEqual(changes, [
            dict(vertex=0, index=1, name="B", before=0.25, after=0.0),
            dict(vertex=0, index=2, name="C", before=0.0, after=0.5),
            dict(vertex=2, index=2, name="C", before=1.0, after=0.5)])
        self.assertTrue(info["changes_truncated"] and info["samples_truncated"])
        sample, = info["samples"]
        self.assertEqual((sample["before_sum"], sample["after_sum"], sample["locked_sum"]),
                         (0.5, 0.75, 0.25))
        self.assertEqual((sample["before_influences"], sample["after_influences"]), (2, 2))

    def test_set_never_targets_locked_even_when_unchanged_or_non_deform(self):
        rows = vertices([(0, 0.5), (1, 0.5), (4, 1), (5, 0)])
        info, reasons, changes = self.run_plan(rows, operation="SET", limit=1,
                                              values={"A": 0.5, "B": 0, "辅助": 0, "遮罩": 1, "X": 1})
        self.assertEqual(reasons, ["LOCKED_GROUP", "GROUP_NOT_FOUND", "NON_DEFORM_GROUP"])
        self.assertEqual(info["blocked_group_count"], 4)
        self.assertEqual(info["blocked_groups"], [dict(name="A", reason="LOCKED_GROUP")])
        self.assertTrue(info["blocked_groups_truncated"])
        self.assertEqual(changes, [])

    def test_missing_assignment_after_sample_blocks_batch_even_when_setting_zero(self):
        rows = vertices([(0, 1), (1, 0.5)], [(0, 1)], [(1, 0.5), (4, 1)])
        info, reasons, _ = self.run_plan(rows, operation="SET", indices=[0, 1, 2], values={"B": 0}, limit=1)
        self.assertEqual(reasons, ["MISSING_ASSIGNMENT", "UNBOUND"])
        self.assertEqual(info["blocked_count"], 2)
        self.assertTrue(info["blocked_truncated"])
        blocked, = info["blocked_vertices"]
        self.assertEqual((blocked["vertex"], blocked["missing_group"]), (1, "B"))
        self.assertIsNone(blocked["after_sum"])

    def test_set_checks_final_influence_count_and_no_change_at_host_precision(self):
        rows = vertices([(0, 0.5), (1, 0), (2, 0.10000000149011612)])
        _, reasons, changes = self.run_plan(rows, operation="SET", values={"C": 0.1})
        self.assertEqual((reasons, changes), ([], []))
        _, reasons, _ = self.run_plan(rows, operation="SET", values={"B": 0.5}, max_influences=2)
        self.assertEqual(reasons, ["OVER_LIMIT"])
        info, reasons, _ = self.run_plan(rows, operation="SET", values={"B": 0.5, "C": 0}, max_influences=2)
        self.assertEqual((reasons, info["samples"][0]["after_influences"]), ([], 2))

    def test_normalize_tracks_actual_float32_values_and_protects_locks(self):
        rows = vertices([(0, 0.125), (1, 0.375), (4, 1)], [(1, 0.5), (2, 0.25)], [(0, 1)])
        info, reasons, changes = self.run_plan(rows, indices=[0, 1, 2])
        self.assertFalse(reasons)
        self.assertEqual([(c["vertex"], c["index"], c["after"]) for c in changes],
                         [(0, 1, 0.875), (1, 1, 0.6666666865348816), (1, 2, 0.3333333432674408)])
        self.assertEqual([s["after_sum"] for s in info["samples"]], [1.0, 1.0000000298023224, 1.0])
        _, reasons, _ = self.run_plan(rows, indices=[0, 1], tolerance=0)
        self.assertEqual(reasons, ["ROUNDING_LOSS"])

    def test_normalize_keeps_all_reasons_when_examples_are_truncated(self):
        rows = vertices([(0, 0.5)], [(0, 1), (1, 0.5)], [(0, 1), (3, 1)], [(4, 1)], [(1, 0)])
        info, reasons, changes = self.run_plan(rows, indices=list(range(5)), max_influences=1, limit=1)
        self.assertEqual(reasons, ["NO_ADJUSTABLE", "OVER_LIMIT", "NO_REMAINDER",
                                   "LOCKED_SUM_EXCEEDED", "UNBOUND"])
        self.assertEqual((info["blocked_count"], len(info["blocked_vertices"]), changes), (5, 1, []))

    def test_reject_invalid_scope_and_corruption_outside_selected_points(self):
        for rows, code in (([], "INDEX_OUT_OF_RANGE"), (vertices([], [(10, 0)]), "INVALID_GROUP"),
                           (vertices([], [(1, 1), (1, 0)]), "INVALID_GROUP"),
                           (vertices([], [(1, float("nan"))]), "INVALID_WEIGHT")):
            with self.assertRaises(QueryError) as raised:
                self.run_plan(rows)
            self.assertEqual(raised.exception.code, code)
        rows = vertices([(1, 1)])
        rows[0].index = 3
        with self.assertRaises(QueryError) as raised:
            self.run_plan(rows)
        self.assertEqual(raised.exception.code, "INVALID_GEOMETRY")
        self.groups[5]["name"] = "A"
        with self.assertRaises(QueryError) as raised:
            self.run_plan(vertices([(0, 1)]))
        self.assertEqual(raised.exception.code, "INVALID_GROUP")

    def test_respects_deadline(self):
        spec = validate(**args())
        with patch("BlenderTools._core.monotonic", side_effect=[0.0, 1.0]):
            with time_budget(1), self.assertRaises(QueryError) as raised:
                propose(spec, self.groups, vertices([(1, 0.5)]))
        self.assertEqual(raised.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
