"""离线验证单点归一化预览的保护范围、精度和拒绝条件。"""

from copy import deepcopy
import json
from math import nextafter
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._weight_preview import preview


def group(index, weight, locked=False, kind="DEFORM"):
    return dict(index=index, name=f"组{index}", weight=weight, locked=locked, kind=kind)


class WeightPreviewTests(unittest.TestCase):
    def run_preview(self, entries, cap=4, tolerance=1e-6):
        original = deepcopy(entries)
        result = preview(entries, cap, tolerance)
        self.assertEqual(entries, original)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        if result["status"] == "BLOCKED":
            self.assertTrue(result["blockers"])
            self.assertIsNone(result["after_sum"])
            self.assertEqual(result["changes"], [])
        else:
            self.assertEqual(result["blockers"], [])
            self.assertLessEqual(abs(result["after_sum"] - 1.0), tolerance)
        return result

    def test_proportional_residual_keeps_locked_zero_and_other_groups(self):
        entries = [group(0, 0.25, True), group(7, 0.375), group(2, 0.125),
                   group(3, 0.75, True, "UNMATCHED"), group(4, 1.0, False, "AUXILIARY"),
                   group(5, 0.0), group(6, 0.0, True)]
        result = self.run_preview(entries, cap=3)
        self.assertEqual(result, dict(
            status="READY", before_sum=0.75, locked_sum=0.25, after_sum=1.0, blockers=[],
            changes=[dict(index=7, name="组7", before=0.375, after=0.5625),
                     dict(index=2, name="组2", before=0.125, after=0.1875)]))

    def test_reduce_free_weight_to_fill_remaining_budget(self):
        result = self.run_preview([group(0, 0.875, True), group(1, 0.75)])
        self.assertEqual(result["changes"], [dict(index=1, name="组1", before=0.75, after=0.125)])

    def test_unbound_never_invents_an_influence(self):
        for entries in ([], [group(0, 0.0), group(1, 0.0, True)],
                        [group(0, 1.0, True, "UNMATCHED"), group(1, 0.5, False, "AUXILIARY")]):
            result = self.run_preview(entries)
            self.assertEqual(result["blockers"], ["UNBOUND"])
            self.assertEqual((result["before_sum"], result["locked_sum"]), (0.0, 0.0))

    def test_locked_budget_prevents_partial_proposals(self):
        cases = [
            ([group(0, 0.75, True), group(1, 0.5, True), group(2, 0.25)], "LOCKED_SUM_EXCEEDED"),
            ([group(0, 1.0, True), group(1, 0.25)], "NO_REMAINDER"),
            ([group(0, 0.5, True), group(1, 0.0)], "NO_ADJUSTABLE"),
        ]
        for entries, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(self.run_preview(entries)["blockers"], [reason])

    def test_no_pruning_even_when_sum_is_one(self):
        result = self.run_preview([group(0, 0.5), group(1, 0.25), group(2, 0.25, True)], cap=2)
        self.assertEqual(result["blockers"], ["OVER_LIMIT"])
        result = self.run_preview([group(0, 0.75, True), group(1, 0.5, True)], cap=1)
        self.assertEqual(result["blockers"], ["OVER_LIMIT", "LOCKED_SUM_EXCEEDED"])

    def test_tolerance_is_inclusive_even_if_all_groups_are_locked(self):
        for w in (0.25, 0.5, 0.75):
            result = self.run_preview([group(0, 0.5, True), group(1, w, True)], tolerance=0.25)
            self.assertEqual(result["status"], "NO_CHANGE")
            self.assertEqual(result["before_sum"], result["after_sum"])
            self.assertEqual(result["changes"], [])
        entries = [group(0, 0.75)]
        self.assertEqual(self.run_preview(entries, tolerance=nextafter(0.25, 0))["status"], "READY")

    def test_verifies_float32_sum_and_refuses_unattainable_precision(self):
        entries = [group(i, 0.5) for i in range(3)]
        result = self.run_preview(entries)
        self.assertEqual([row["after"] for row in result["changes"]], [0.3333333432674408] * 3)
        self.assertEqual(result["after_sum"], 1.0000000298023224)
        self.assertEqual(self.run_preview(entries, tolerance=0)["blockers"], ["ROUNDING_LOSS"])

    def test_single_precision_cannot_drop_a_tiny_positive_influence(self):
        entries = [group(0, 0.875, True), group(1, 1.0), group(2, 2.0**-149)]
        self.assertEqual(self.run_preview(entries)["blockers"], ["ROUNDING_LOSS"])
        lone = self.run_preview([group(0, 0.5, True), group(1, 2.0**-149)])
        self.assertEqual(lone["changes"][0]["after"], 0.5)

    def test_preview_honors_outer_deadline(self):
        with patch("BlenderTools._core.monotonic", side_effect=[0.0, 1.0]):
            with time_budget(1), self.assertRaises(QueryError) as raised:
                preview([group(0, 0.5)], 4, 1e-6)
        self.assertEqual(raised.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
