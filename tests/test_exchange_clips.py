"""场景动画交换预检。只检查显式归属，包含分页外和静音引用。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._core import time_budget
from test_animation import Action, animation, slot
from test_nla import strip, track
from test_queries import LayerObjects, block, geometry, instance
from test_shape_drivers import curve as driver, shape


def channel(path, *times):
    return NS(data_path=path, array_index=0, mute=False, group=None, modifiers=[], sampled_points=[],
              keyframe_points=[NS(co=(t, .5)) for t in times])


def action(uid, *groups):
    result = Action("Move", uid, *(s for s, _ in groups))
    bags = [NS(slot_handle=s.handle, fcurves=curves) for s, curves in groups]
    result.layers = [NS(name="Layer", strips=[NS(type="KEYFRAME", channelbags=bags)])]
    return result


def clip(owner, bound, start=1, end=4):
    item = strip("Walk", start, end)
    item.action, item.action_slot = owner, bound
    return item


class ClipReport(unittest.TestCase):
    def setUp(self):
        self.mesh = geometry(2, 1)
        self.obj = instance("Body", 1, self.mesh)
        self.obj.vertex_groups = {"Mask": object()}
        objects = LayerObjects([self.obj])
        self.scene = block("Scene", 10, objects=objects, frame_start=1, frame_end=9)
        context = NS(scene=self.scene, view_layer=NS(objects=objects))
        modules = patch.dict(sys.modules, {"bpy": NS(context=context)})
        modules.start()
        self.addCleanup(modules.stop)

    def shapes(self):
        basis, main, child = shape("Basis"), shape('笑 "左"'), shape("Detail")
        for key, parent in ((basis, basis), (main, basis), (child, main)):
            key.relative_key, key.vertex_group, key.mute = parent, "", False
        keys = self.mesh.shape_keys = block("Keys", 3, reference_key=basis, use_relative=True,
                                           key_blocks=[basis, main, child])
        return keys, main, child

    def read(self, **kwargs):
        result = bt.plan_animation_export(**dict({"object_uid": 1, "format": "GLB"}, **kwargs))
        self.assertTrue(result["ok"], result)
        data = result["data"]
        json.dumps(data, allow_nan=False)
        return data

    def test_bad_arguments_fail_before_host(self):
        with patch.object(bt, "_read") as read:
            for args in (dict(object_uid=0), dict(object_uid=True), dict(format="glb"),
                         dict(format=1), dict(limit=0), dict(limit=101), dict(limit=True),
                         dict(offset=-1), dict(offset=.5)):
                with self.subTest(args=args):
                    params = dict({"object_uid": 1, "format": "GLB"}, **args)
                    p = bt.batch([dict(tool="scene"), dict(tool="plan_animation_export", args=params)])
                    self.assertEqual((p["phase"], p["failed_index"], p["error"]["code"]),
                                     ("preflight", 1, "INVALID_ARGUMENT"))
            read.assert_not_called()

    def test_public_help_and_no_host(self):
        info = bt.help("plan_animation_export")
        self.assertTrue(info["read_only"] and info["batch"] and not info["writes_files"])
        self.assertEqual(info["formats"], ["FBX", "GLTF", "GLB", "USD"])
        with patch.dict(sys.modules, {"bpy": None}):
            result = bt.plan_animation_export(**info["example"]["args"])
        self.assertEqual(result["error"]["code"], "NO_HOST")

    def test_missing_uid_and_cancellation(self):
        result = bt.plan_animation_export(object_uid=25, format="GLB")
        self.assertEqual(result["error"]["code"], "NOT_FOUND")
        with patch("BlenderTools._core.monotonic", side_effect=[0, 2, 3]), time_budget(1):
            result = bt.plan_animation_export(object_uid=1, format="GLB")
        self.assertEqual(result["error"]["code"], "TIMEOUT")

    def test_empty_owner_and_scene_options(self):
        self.obj.type, self.obj.data = "EMPTY", None
        for fmt in ("FBX", "GLTF", "GLB", "USD"):
            report = self.read(format=fmt)
            self.assertEqual((report["status"], report["policy"], report["total"]), ("CLEAR", "SCENE", 0))
            self.assertEqual((report["items"], report["owners"], report["shape"]["total"]), ([], [], 0))
            options = report["options"]
            if fmt == "FBX":
                self.assertFalse(options["bake_anim_use_nla_strips"] or options["bake_anim_use_all_actions"])
            elif fmt == "USD":
                self.assertTrue(options["export_shapekeys"])
            else:
                self.assertEqual(options["export_animation_mode"], "SCENE")
                self.assertTrue(options["export_morph"] and options["export_morph_animation"])
        self.assertFalse(hasattr(self.obj, "animation_data"))

    def test_multi_slot_multi_owner_and_same_named_actions(self):
        object_slot, data_slot = slot(-4, "OBBody"), slot(5, "MEMesh", "MESH")
        current = action(41, (object_slot, [channel("location", 3.5, 1)]),
                         (data_slot, [channel("custom", 5, 7, 9)]))
        other = action(42, (object_slot, [channel("scale", 10, 20)]))
        ad = self.obj.animation_data = animation(current, object_slot)
        ad.nla_tracks = [track("Other", clip(other, object_slot))]
        self.mesh.animation_data = animation(current, data_slot)
        a, b = self.read(limit=1), self.read(offset=1, limit=2)
        for name in ("warnings", "action_total", "slot_total", "total", "owners", "shape"):
            self.assertEqual(a[name], b[name])
        self.assertEqual((a["total"], a["active_total"], a["nla_total"]), (3, 2, 1))
        self.assertEqual((a["action_total"], a["slot_total"], a["next_offset"]), (2, 3, 1))
        self.assertIsNone(b["next_offset"])
        self.assertTrue({"MULTI_SLOT_ACTION", "MULTIPLE_ACTIONS"} <= set(a["warnings"]))
        self.assertNotIn("CHECK_ANIMATION_RANGE", a["warnings"])
        rows = a["items"] + b["items"]
        self.assertEqual([(v["owner_kind"], v["action"]["uid"], v["key_range"]) for v in rows], [
            ("OBJECT", 41, [1, 3.5]), ("OBJECT", 42, [10, 20]), ("DATA", 41, [5, 9])])
        self.assertEqual(rows[1]["strip_range"], [1, 4])
        self.assertEqual(rows[1]["action_window"], [1, 4.75])
        self.assertTrue(rows[1]["reverse"])
        self.assertEqual(self.read(offset=3)["items"], [])

    def test_muted_parent_and_solo_exclusion_do_not_drop_actions(self):
        s = slot(7, "OBBody")
        a = action(50, (s, [channel("scale", 1)]))
        ad = self.obj.animation_data = animation()
        nested = strip("Meta", 1, 9, clip(a, s))
        nested.mute = True
        ad.nla_tracks = [track("First", clip(a, s)), track("Only", nested, clip(a, s, 3, 12))]
        ad.nla_tracks[1].is_solo = True
        report = self.read()
        self.assertEqual((report["action_total"], report["nla_total"], report["disabled_total"]), (1, 3, 2))
        self.assertTrue({"NLA_DISABLED", "COMPLEX_NLA", "CHECK_ANIMATION_RANGE"} <= set(report["warnings"]))
        self.assertNotIn("MULTIPLE_ACTIONS", report["warnings"])
        first, middle, last = report["items"]
        self.assertTrue(first["other_solo"] and middle["parent_mute"])
        self.assertEqual(middle["path"], [0, 0])
        self.assertFalse(last["disabled"])
        ad.nla_tracks[1].strips[-1].mute = True
        self.assertEqual(self.read()["disabled_total"], 3)
        ad.nla_tracks[1].strips[-1].mute = False
        ad.use_nla = False
        self.assertEqual(self.read()["disabled_total"], 3)

    def test_missing_slot_and_empty_slot_are_not_inferred(self):
        first, second = slot(12, "OBFirst"), slot(13, "OBSecond")
        a = action(51, (first, [channel("location", 1, 9)]), (second, []))
        ad = self.obj.animation_data = animation(a)
        ad.nla_tracks = [track("Blank", clip(a, second), strip("Missing", 1, 3))]
        ad.use_tweak_mode = True
        p = self.read()
        self.assertTrue({"UNASSIGNED_SLOT", "EMPTY_ACTION_SLOT", "EMPTY_NLA_STRIP",
                         "NLA_TWEAK_MODE"} <= set(p["warnings"]))
        self.assertEqual((p["total"], p["slot_total"]), (2, 1))
        self.assertEqual([item["keys"] for item in p["items"]], [0, 0])
        self.assertIsNone(ad.action_slot)

    def test_escaped_and_indexed_keys_unused_slot_and_repeated_binding(self):
        keys, main, child = self.shapes()
        s, other = slot(-1, "KEFace", "KEY"), slot(9, "KEOther", "KEY")
        c = channel(main.path_from_id() + ".value", 1, 4.5, 9)
        c.group = NS(mute=True)
        a = action(60, (s, [c, channel("key_blocks[2].value", 7)]),
                   (other, [channel("key_blocks[0].value", 9)]))
        ad = keys.animation_data = animation(a, s)
        ad.nla_tracks = [track("Repeat", clip(a, s))]
        main.vertex_group, child.vertex_group, child.mute = "Mask", "Gone", True
        p = self.read(limit=1)
        sh = p["shape"]
        self.assertTrue({"SHAPE_ANIMATION", "MUTED_SHAPE", "CHAINED_SHAPE_KEYS",
                         "MISSING_SHAPE_MASK", "SHAPE_MASK"} <= set(p["warnings"]))
        self.assertEqual((sh["total"], sh["curves"], sh["keys"], sh["masked"], sh["chained"]), (3, 2, 4, 2, 1))
        self.assertEqual(sh["examples"][1]["relative_key"], main.name)
        self.assertEqual(set(sh["targets"]), {main.name, child.name})
        row = p["items"][0]
        self.assertEqual((row["owner_kind"], row["muted"], row["shape_curves"]), ("SHAPE_KEYS", 1, 2))
        self.assertEqual(sh, self.read(offset=1, limit=1)["shape"])

    def test_driver_only_and_invalid_paths(self):
        keys, main, child = self.shapes()
        ad = keys.animation_data = animation()
        ad.drivers = [driver("key_blocks[1].value"), driver("key_blocks[2].mute"),
                      driver("key_blocks[2].extra.value"), driver("key_blocks[3].value")]
        p = self.read()
        self.assertIn("CHECK_SHAPE_PATH", p["warnings"])
        self.assertIn("SHAPE_ANIMATION", p["warnings"])
        self.assertEqual((p["total"], p["driver_total"], p["shape"]["drivers"]), (0, 4, 4))
        self.assertEqual(p["shape"]["targets"], [main.name])
        self.assertNotIn("expression", p["shape"]["driver_examples"][0])

    def test_invalid_relation_and_absolute_eval_time(self):
        keys, main, child = self.shapes()
        main.relative_key = child
        self.assertEqual(self.read()["blockers"], ["INVALID_SHAPE_RELATION"])
        keys.use_relative = False
        s = slot(4, "KEFace", "KEY")
        keys.animation_data = animation(action(70, (s, [channel("eval_time", 2, 8)])), s)
        p = self.read()
        self.assertFalse(p["blockers"])
        self.assertIn("ABSOLUTE_SHAPE_KEYS", p["warnings"])
        self.assertEqual((p["shape"]["curves"], p["shape"]["keys"], p["shape"]["targets"]), (1, 2, []))

    def test_truncation_and_invalid_time_even_on_later_page(self):
        keys, _, _ = self.shapes()
        s = slot(1, "KEFace", "KEY")
        channels = [channel("key_blocks[1].value", 3) for _ in range(9)]
        keys.animation_data = animation(action(71, (s, channels)), s)
        row = self.read()["items"][0]
        self.assertEqual((row["shape_curves"], len(row["shape_examples"])), (9, 5))
        channels[-1].keyframe_points[0].co = (float("nan"), .5)
        result = bt.plan_animation_export(object_uid=1, format="GLB", offset=20)
        self.assertEqual(result["error"]["code"], "INVALID_RESULT")


if __name__ == "__main__":
    unittest.main()
