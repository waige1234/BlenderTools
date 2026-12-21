"""动作传递的统一源网格、整条替换和单精度验收。"""

from copy import deepcopy
import json
from struct import pack, unpack
from types import SimpleNamespace as NS
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._keyframe_data import patch_curve, points
from BlenderTools._transfer_keys import build, grid
from test_fcurves import key
from test_keyframe_data import curve, motion


def rows(*frames):
    values = points(NS(keyframe_points=[key(x, i + 0.25) for i, x in enumerate(frames)]))
    for p in values:
        p["interpolation"] = "LINEAR"
    return values


def single(value):
    return unpack("!f", pack("!f", value))[0]


class TransferKeysTests(unittest.TestCase):
    def test_two_or_more_fractional_frames_shared_across_all_components(self):
        first = rows(-1.25, 0, 2.1, 3.75)
        second = deepcopy(first)
        second[0]["value"] = -35
        second[2]["type"] = "EXTREME"
        before = deepcopy((first, second))
        expected = [-1.25, 0, single(2.1), 3.75]
        self.assertEqual(grid([first, second]), (expected, []))
        self.assertEqual((first, second), before)
        self.assertEqual(grid([rows(-1048574, 1048574)]), ([-1048574, 1048574], []))

    def test_grid_rejects_missing_mismatched_or_non_linear_keys_without_partial_frames(self):
        self.assertEqual(grid([]), ([], ["SOURCE_KEYS"]))
        self.assertEqual(grid([[], []]), ([], ["SOURCE_KEYS"]))
        self.assertEqual(grid([rows(1)]), ([], ["SOURCE_KEYS"]))
        first = rows(1, 2, 4)
        for other in (rows(1, 4), rows(1, 3, 4), rows(1, 2 + 1e-8, 4)):
            self.assertEqual(grid([first, other]), ([], ["SOURCE_GRID_MISMATCH"]))
        other = rows(1, 2, 4)
        other[0]["interpolation"] = "BEZIER"
        other[-1]["interpolation"] = "CONSTANT"
        self.assertEqual(grid([first, other, other]), ([], ["NON_LINEAR_SOURCE"]))

    def test_spacing_is_checked_before_and_after_storage(self):
        for start, end in ((2, 2), (1, -1), (0, 1e-4), (0, 0.00005),
                           (4096 - 0.00006, 4096 + 0.00006)):
            with self.subTest(start=start, end=end):
                self.assertEqual(grid([rows(start, end)]), ([], ["TIME_PRECISION"]))
                self.assertEqual(build([start, end], [1, 2], rows(1)), ([], ["TIME_PRECISION"]))
        self.assertEqual(grid([rows(0, 0.00011)]), ([0, single(0.00011)], []))

    def test_invalid_snapshots_never_become_templates(self):
        invalid = [{}, None, dict(rows(1)[0], value=float("inf")),
                   dict(rows(1)[0], handle_left=[0, float("nan")]),
                   dict(rows(1)[0], frame=False), dict(rows(1)[0], amplitude=float("nan")),
                   dict(rows(1)[0], select_control_point=1), dict(rows(1)[0], handle_right_type="")]
        for bad in invalid:
            with self.subTest(point=bad):
                self.assertEqual(grid([[rows(0)[0], bad]]), ([], ["INVALID_SOURCE_KEY"]))
                self.assertEqual(build([0, 1], [1, 2], [*rows(0), bad]), ([], ["INVALID_TARGET_KEY"]))
        self.assertEqual(build([1, 2], [3, 4], []), ([], ["TARGET_KEYS"]))

    def test_entire_curve_replacement_quantization_and_matching_template(self):
        original = rows(-40, 2, 90)
        original[1].update(type="EXTREME", interpolation="BEZIER", select_right_handle=True, period=2.5)
        before = deepcopy(original)
        planned, reasons = build([0.25, 2, 4.5, 6.25], [1/3, -2, 0, 0.1], original)
        self.assertEqual(reasons, [])
        self.assertEqual([r["frame"] for r in planned], [0.25, 2, 4.5, 6.25])
        self.assertEqual([r["value"] for r in planned], [single(1/3), -2, 0, single(0.1)])
        for i, record in enumerate(planned):
            template = original[1 if i == 1 else 0]
            self.assertEqual(set(record), set(template))
            for field in ("type", "select_right_handle", "select_control_point", "period", "easing", "back"):
                self.assertEqual(record[field], template[field])
            self.assertEqual(record["interpolation"], "LINEAR")
            self.assertEqual((record["handle_left_type"], record["handle_right_type"]), ("VECTOR", "VECTOR"))
            self.assertIsNot(record["handle_left"], record["handle_right"])
        json.dumps(planned, allow_nan=False)
        # 使用纯 Python 假副本核对实际写入函数的字段契约，无需 bpy。
        action = motion()
        action.users = 0
        self.assertEqual(patch_curve(curve(action), planned), planned)
        planned[0]["handle_left"][0] = 99
        self.assertNotEqual(planned[0]["handle_left"], planned[-1]["handle_left"])
        self.assertEqual(original, before)

    def test_noop_keeps_all_handles_and_unrelated_fields_but_returns_detached_rows(self):
        original = rows(1, 2)
        original[1]["value"] = single(1/3)
        planned, blockers = build([1, 2], [0.25, 1/3], original)
        self.assertEqual((planned, blockers), (original, []))
        self.assertEqual(planned[0]["handle_left_type"], "FREE")
        planned[0]["handle_left"][1] = 50
        self.assertNotEqual(planned[0]["handle_left"], original[0]["handle_left"])
        original[1]["interpolation"] = "BEZIER"
        changed, blockers = build([1, 2], [0.25, 1/3], original)
        self.assertEqual(blockers, [])
        self.assertEqual(changed[1]["interpolation"], "LINEAR")
        self.assertEqual(changed[1]["handle_left_type"], "VECTOR")

    def test_target_accepts_one_template_and_rejects_unrepresentable_outputs(self):
        original = rows(100)
        planned, blockers = build([2, 3], [0, 1], original)
        self.assertEqual((len(planned), blockers), (2, []))
        for frames, values in (([], []), ([1], [1]), ([1, 2], [1])):
            self.assertEqual(build(frames, values, original), ([], ["INVALID_TRANSFER_GRID"]))
        for value in (True, "1", float("inf"), float("nan"), 10**1000, 1e-90, -1e-90):
            with self.subTest(value=value):
                self.assertEqual(build([1, 2], [value, value], original), ([], ["VALUE_PRECISION"]))
                self.assertEqual(build([0, value], [1, 2], original), ([], ["TIME_PRECISION"]))

    def test_deadline_is_not_converted_to_a_key_blocker(self):
        for function, arguments in ((grid, ([rows(1, 2)],)), (build, ([1, 2], [1, 2], rows(3)))):
            with self.assertRaises(QueryError) as caught, time_budget(1e-12):
                function(*arguments)
            self.assertEqual(caught.exception.code, "TIMEOUT")
