"""跨角色传递的公开入口、范围和写入边界。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _transfer as transfer, _transfer_channels as channels
from BlenderTools._core import QueryError


TOOL = "plan_retarget_transfer"


def arguments(**changes):
    return dict(bt.help(TOOL)["example"]["args"], **changes)


class EntryPoint(unittest.TestCase):
    def test_contract_without_blender(self):
        info = bt.help(TOOL)
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertEqual(info["operations"], ["REPLACE_CURVES"])
        self.assertIn(TOOL, bt.PLANNERS)
        with patch.dict(sys.modules, {"bpy": None}):
            self.assertEqual(bt.call(TOOL, **arguments())["error"]["code"], "NO_HOST")

    def test_reject_before_host(self):
        for bad in (dict(source_action_uid=False), dict(target_action_uid=0), dict(source_slot_handle=2**31),
                    dict(target_slot_handle=1.0), dict(root_scale=True), dict(root_scale=0), dict(root_scale=-1),
                    dict(root_scale=float("nan")), dict(root_scale=float("inf")), dict(root_scale=1e40),
                    dict(root_scale=1e-100),
                    dict(compensate_rest=1), dict(limit=True), dict(limit=101), dict(offset=-1), dict(offset=0.5)):
            with self.subTest(bad=bad), patch.object(bt, "_read") as read:
                result = bt.batch([dict(tool="scene"), dict(tool=TOOL, args=arguments(**bad))])
                self.assertEqual((result["phase"], result["failed_index"], result["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()

    def test_freeze_and_rebuild(self):
        args = arguments(root_scale=2)
        request = transfer.plan_retarget_transfer(**args)
        args["mapping"].clear()
        args["supports"][0]["point"] = "HEAD"
        self.assertEqual(request.spec["mapping"], arguments()["mapping"])
        self.assertEqual(request.spec["supports"][0]["point"], "TAIL")
        with patch.object(transfer, "assess", return_value=({"ready": True}, None, {})) as assess:
            with self.assertRaises(QueryError) as e:
                transfer.execute(request, {"ready": True, "uid": 8}, True, {})
            self.assertEqual(e.exception.code, "STALE_PLAN")
            assess.assert_called_once_with(request.spec)

    def test_binding_requires_action(self):
        request = transfer.plan_retarget_transfer(**arguments())
        with patch.object(transfer.keys, "locate", return_value=(None, None, None, NS(animation_data=None))):
            with self.assertRaises(QueryError) as e:
                transfer._bound(request.spec, "source")
        self.assertEqual(e.exception.code, "NO_ACTION")


class ChannelScope(unittest.TestCase):
    def setUp(self):
        bone = NS(use_inherit_rotation=True, use_local_location=True, inherit_scale="FULL", use_connect=False)
        self.pose = NS(bone=bone, rotation_mode="XYZ", rotation_euler=[0]*3, scale=[1]*3, location=[0]*3,
                       lock_rotation=[False]*3, lock_location=[False]*3)
        self.curve = NS(lock=False, mute=False, is_valid=True, group=None, extrapolation="CONSTANT")

    def read(self, writing=True, prop="rotation_euler", bone="Root"):
        reasons = []
        with patch.object(channels, "_targets", return_value={"path": (self.pose, bone, prop)}), \
                patch.object(channels, "pose_bone", return_value=self.pose), \
                patch.object(channels, "points", return_value=[42]):
            found = channels._channels(None, {("path", 2): self.curve}, {"Root", "Tip"}, "Root", writing, reasons)
        return found, set(reasons)

    def test_locked_donor_is_readable_but_muted_curve_is_not(self):
        self.pose.lock_rotation[2] = self.curve.lock = True
        self.assertEqual(self.read(False), ({("Root", "rotation_euler", 2): [42]}, set()))
        self.assertEqual(self.read()[1], {"LOCKED_CHANNEL", "LOCKED_CURVE"})
        self.curve.mute = True
        self.assertEqual(self.read(False)[1], {"MUTED_CURVE"})

    def test_only_root_location_and_mapped_rotations(self):
        self.assertEqual(self.read(prop="location")[1], set())
        self.assertEqual(self.read(prop="location", bone="Tip")[1], {"UNSUPPORTED_CHANNEL"})
        self.assertEqual(self.read(prop="scale")[1], {"UNSUPPORTED_CHANNEL"})
        self.assertEqual(self.read(bone="Extra"), ({}, set()))

    def test_nonstandard_components(self):
        self.pose.bone.inherit_scale = "NONE"
        self.pose.rotation_mode = "ZXY"
        self.pose.location[1] = 0.1
        self.pose.scale[0] = 2
        self.curve.extrapolation = "LINEAR"
        self.assertEqual(self.read()[1], {"BONE_INHERITANCE", "STATIC_COMPONENT", "BONE_SCALE",
                                          "ROTATION_MODE", "CURVE_EXTRAPOLATION"})


if __name__ == "__main__":
    unittest.main()
