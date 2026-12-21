"""合成多槽动作，核对通道归属、动作时间采样和原始关键帧。"""

from copy import copy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, call, patch

import BlenderTools as bt
from BlenderTools import _fcurves


PATH = r'pose.bones["Hand.\"L\\1"].rotation_euler'
FIND = dict(action_uid=8, slot_handle=-3, data_path=PATH, array_index=2)


def key(x, y):
    return NS(co=(x, y), interpolation="BEZIER", easing="EASE_IN", type="BREAKDOWN",
              handle_left=(x - 0.5, y - 1), handle_right=(x + 1, y + 2),
              handle_left_type="FREE", handle_right_type="ALIGNED", amplitude=0.5, back=0.25, period=0.75,
              select_control_point=False, select_left_handle=True, select_right_handle=False)


def curve(index, *, path=PATH):
    return NS(data_path=path, array_index=index, mute=False, extrapolation="LINEAR",
              lock=True, is_valid=True, group=NS(name="Hand"),
              keyframe_points=[key(8, 9), key(-1, 0), key(2.5, 3.5)], sampled_points=[],
              modifiers=[NS(type="CYCLES"), NS(type="NOISE")], evaluate=Mock(side_effect=lambda x: x + 1),
              update=Mock(side_effect=AssertionError("read must not sort or recalculate")))


def strip(*bags):
    return NS(channelbags=bags, channelbag=Mock(side_effect=AssertionError("no implicit creation")))


class FCurveTests(unittest.TestCase):
    def setUp(self):
        self.curve = curve(2)
        self.duplicate = curve(2)
        self.duplicate.mute = True
        self.bag = NS(slot_handle=-3, fcurves=[curve(0), self.curve])
        other = NS(slot_handle=6, fcurves=[self.duplicate, curve(2, path="location")])
        self.layer = NS(name="Main", strips=[strip(self.bag, other)])
        self.action = NS(session_uid=8, name="Action", library=None, layers=[self.layer],
                         slots=[NS(handle=h) for h in (-3, 6, 99)])
        resolver = patch.object(_fcurves, "resolve_action", return_value=self.action)
        self.resolve = resolver.start()
        self.addCleanup(resolver.stop)

    def data(self, result):
        self.assertTrue(result["ok"], result)
        return result["data"]

    def error(self, result, code):
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], code, result)

    def test_page_precedes_evaluation_and_keeps_order_and_duplicates(self):
        frames = [2.5, -0.25, 2.5]
        page = self.data(bt.fcurves(action_uid=8, frames=frames, offset=1, limit=1))
        self.assertEqual((page["time_basis"], page["action_uid"], page["total"], page["next_offset"]),
                         ("ACTION", 8, 4, 2))
        row, = page["items"]
        self.assertEqual((row["layer_index"], row["layer"], row["strip_index"], row["slot_handle"],
                          row["index"], row["data_path"], row["array_index"]), (0, "Main", 0, -3, 1, PATH, 2))
        self.assertEqual((row["keyframe_total"], row["sampled_total"], row["keyframe_range"]), (3, 0, [-1, 8]))
        self.assertEqual((row["modifiers"], row["modifier_total"], row["modifiers_truncated"]),
                         (["CYCLES"], 2, True))
        self.assertEqual(row["samples"], [dict(frame=x, value=x + 1) for x in frames])
        self.assertEqual(self.curve.evaluate.call_args_list, [call(x) for x in frames])
        self.bag.fcurves[0].evaluate.assert_not_called()
        self.duplicate.evaluate.assert_not_called()
        self.curve.update.assert_not_called()
        self.assertEqual(self.curve.keyframe_points[0].co, (8, 9))

    def test_selective_reads_exact_path_index_and_slot(self):
        keys = ["index", "slot_handle", "is_valid", "lock", "group", "mute"]
        page = self.data(bt.fcurves(action_uid=8, data_path=PATH, array_index=2, frames=[1], fields=keys))
        self.assertEqual(page["items"], [
            dict(index=1, slot_handle=-3, is_valid=True, lock=True, group="Hand", mute=False),
            dict(index=0, slot_handle=6, is_valid=True, lock=True, group="Hand", mute=True)])
        self.assertEqual(self.data(bt.fcurves(**FIND))["total"], 1)
        self.assertEqual(self.data(bt.fcurves(action_uid=8, data_path="rotation_euler"))["total"], 0)
        self.assertEqual(self.data(bt.fcurves(action_uid=8, array_index=2))["total"], 3)
        self.assertFalse(self.data(bt.fcurves(**FIND, frames=[1], offset=1))["items"])
        self.curve.evaluate.assert_not_called()
        self.duplicate.evaluate.assert_not_called()

    def test_key_coordinates_and_handles_are_raw_storage_order(self):
        page = self.data(bt.keyframes(**FIND, offset=1, limit=1))
        self.assertEqual((page["time_basis"], page["layer_index"], page["strip_index"], page["index"],
                          page["slot_handle"], page["total"], page["next_offset"]), ("ACTION", 0, 0, 1, -3, 3, 2))
        self.assertEqual(page["items"], [dict(
            index=1, frame=-1, value=0, interpolation="BEZIER", easing="EASE_IN", type="BREAKDOWN",
            handle_left=[-1.5, -1], handle_right=[0, 2], handle_left_type="FREE", handle_right_type="ALIGNED")])
        keys = ["period", "select_left_handle"]
        end = self.data(bt.keyframes(**FIND, fields=keys, offset=2))
        self.assertEqual(end["items"], [dict(period=0.75, select_left_handle=True)])
        self.assertIsNone(end["next_offset"])
        self.curve.update.assert_not_called()
        self.curve.evaluate.assert_not_called()

    def test_ambiguity_across_layers_strips_and_same_bag(self):
        self.layer.strips.append(strip(copy(self.bag)))
        self.action.layers.append(NS(name="Second", strips=[strip(), strip(copy(self.bag))]))
        for options in ({}, {"layer_index": 0}, {"strip_index": 1}):
            self.error(bt.keyframes(**FIND, **options), "AMBIGUOUS_FCURVE")
        selected = self.data(bt.keyframes(**FIND, layer_index=1, strip_index=1))
        self.assertEqual((selected["layer"], selected["strip_index"]), ("Second", 1))
        self.error(bt.keyframes(**FIND, layer_index=1, strip_index=0), "FCURVE_NOT_FOUND")
        self.bag.fcurves.append(curve(2))
        self.error(bt.keyframes(**FIND, layer_index=0, strip_index=0), "AMBIGUOUS_FCURVE")
        self.curve.evaluate.assert_not_called()

    def test_empty_slot_and_sampled_curve_do_not_gain_keys(self):
        empty = dict(FIND, slot_handle=99)
        self.assertEqual(self.data(bt.fcurves(**empty))["items"], [])
        self.error(bt.keyframes(**empty), "FCURVE_NOT_FOUND")
        self.curve.keyframe_points.clear()
        self.curve.sampled_points.extend([NS(co=(3, 4)), NS(co=(5, 6))])
        row, = self.data(bt.fcurves(**FIND, fields=["keyframe_range", "sampled_range", "samples"]))["items"]
        self.assertEqual(row, dict(keyframe_range=None, sampled_range=[3, 5], samples=[]))
        data = self.data(bt.keyframes(**FIND))
        self.assertEqual((data["total"], data["sampled_total"], data["items"]), (0, 2, []))
        self.layer.strips[0].channelbag.assert_not_called()
        self.curve.update.assert_not_called()
        self.assertEqual(len(self.curve.keyframe_points), 0)
        self.action.layers.clear()
        self.assertEqual(self.data(bt.fcurves(action_uid=8))["total"], 0)

    def test_offline_validation_is_complete_before_host_or_batch(self):
        for value in ([], [0] * 101, "1", [True], [float("nan")], [float("inf")], [10**1000]):
            self.error(bt.fcurves(action_uid=8, frames=value), "INVALID_ARGUMENT")
        for options in (dict(action_uid=True), dict(slot_handle=2**31), dict(slot_handle=False),
                        dict(array_index=-1), dict(data_path=" "), dict(data_path="x\0"),
                        dict(data_path="\ud800"), dict(limit=101), dict(offset=False), dict(fields=["bogus"])):
            self.error(bt.fcurves(**dict(FIND, **options)), "INVALID_ARGUMENT")
        for options in (dict(array_index=None), dict(data_path=None), dict(slot_handle=None),
                        dict(layer_index=-1), dict(strip_index=True), dict(fields=["samples"])):
            self.error(bt.keyframes(**dict(FIND, **options)), "INVALID_ARGUMENT")
        result = bt.batch([dict(tool="fcurves", args=FIND),
                           dict(tool="keyframes", args=dict(FIND, array_index=[]))])
        self.assertEqual(result["phase"], "preflight")
        self.resolve.assert_not_called()

    def test_parameters_are_frozen_and_nonfinite_samples_rejected(self):
        times = [5, 1]
        operation = _fcurves.fcurves(**FIND, fields=["samples"], frames=times)
        times.clear()
        self.assertEqual(operation()["items"][0]["samples"], [dict(frame=5, value=6), dict(frame=1, value=2)])
        self.curve.evaluate.side_effect = lambda x: float("nan")
        self.error(bt.fcurves(**FIND, frames=[1]), "INVALID_RESULT")
        self.error(bt.fcurves(**FIND, timeout=1e-12), "TIMEOUT")
