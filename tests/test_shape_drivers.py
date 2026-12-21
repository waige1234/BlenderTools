"""形态键驱动归属、直接引用、目标及动作槽的离线验收。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._core import QueryError, time_budget
from BlenderTools._shape_drivers import driver_dependencies
from test_queries import LayerObjects, block, geometry, instance


class KeyID:
    name = "Key"
    session_uid = 23
    id_type = "KEY"
    library = None
    is_missing = False


def shape(name):
    path = "key_blocks[" + json.dumps(name, ensure_ascii=False) + "]"
    return NS(name=name, path_from_id=lambda: path)


def target(owner=None, path="", bone=""):
    return NS(id=owner, id_type=owner.id_type if owner else "OBJECT", data_path=path,
              transform_space="LOCAL_SPACE", transform_type="LOC_X", bone_target=bone,
              context_property="ACTIVE_SCENE", is_fallback_used=False)


def variable(*targets, kind="SINGLE_PROP"):
    return NS(type=kind, name="v", targets=targets)


def curve(path, *variables, muted=False, valid=True):
    driver = NS(type="SCRIPTED", is_valid=valid, variables=variables,
                expression="never_call(v)", use_self=False)
    return NS(data_path=path, array_index=0, mute=muted, is_valid=True, driver=driver)


def animation(*curves):
    return NS(action=None, action_slot=None, nla_tracks=[], use_nla=False, drivers=list(curves))


class DriverTests(unittest.TestCase):
    def setUp(self):
        mesh = geometry(11, 1)
        self.keys = mesh.shape_keys = KeyID()
        self.base, self.a, self.b = self.keys.key_blocks = (
            shape("Basis"), shape('眨眼 "左"\\A]'), shape("B"))
        self.path = self.a.path_from_id() + ".value"
        self.other = self.b.path_from_id() + ".value"
        self.keys.animation_data = None
        obj = self.obj = instance("Skin", 8, mesh)
        obj.vertex_groups = []
        obj.use_dynamic_topology_sculpting = False
        layer = LayerObjects([obj])
        layer.active = obj
        scene = block("Scene", 30, objects=layer, frame_current=7, frame_subframe=0.25,
                      unit_settings=NS(system="METRIC", scale_length=1))
        context = NS(scene=scene, mode="OBJECT", view_layer=NS(objects=layer))
        self.rig = block("Rig", 5, id_type="OBJECT", is_missing=False, pose=NS(bones={"A": NS()}))
        self.users = [mesh]
        self.bpy = NS(context=context, data=NS(objects=layer,
                      user_map=Mock(return_value={self.keys: self.users})))
        modules = patch.dict(sys.modules, {"bpy": self.bpy})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **kwargs):
        reply = bt.call("shape_drivers", **kwargs)
        self.assertTrue(reply["ok"], reply)
        json.dumps(reply, allow_nan=False)
        return reply["data"]

    def test_no_keys_no_resource_creation_and_validation(self):
        self.obj.data.shape_keys = None
        reply = self.read()
        self.assertEqual((reply["total"], reply["items"], reply["key_uid"]), (0, [], None))
        self.assertFalse(reply["animation"]["present"])
        self.assertIsNone(self.obj.data.shape_keys)
        self.assertEqual(driver_dependencies(self.bpy, None), dict(incoming=0, outgoing=0))
        self.bpy.data.user_map.assert_not_called()
        for args in (dict(key=" "), dict(limit=True), dict(offset=-1), dict(fields=["unknown"])):
            self.assertEqual(bt.call("shape_drivers", **args)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.call("shape_drivers", key="B")["error"]["code"], "SHAPE_KEY_NOT_FOUND")
        self.obj.mode = "EDIT"
        self.assertEqual(bt.call("shape_drivers")["error"]["code"], "WRONG_MODE")

    def test_escaped_key_names_indices_and_unmatched_paths(self):
        self.keys.animation_data = animation(curve(self.path), curve("key_blocks[1].mute"),
                                             curve(self.other + "_extra"), curve("eval_time"),
                                             curve(self.b.path_from_id() + "junk.value"))
        result = self.read(key=self.a.name, limit=1)
        self.assertEqual((result["key_uid"], result["incoming"], result["outgoing"]), (23, 5, 0))
        self.assertEqual((result["total"], result["next_offset"]), (2, 1))
        row, = result["items"]
        self.assertEqual((row["index"], row["direction"], row["key"]), (0, "INCOMING", self.a.name))
        self.assertNotIn("expression", row)
        self.assertEqual(self.read(key=self.a.name, offset=1, fields=["index", "expression"])["items"],
                         [dict(index=1, expression="never_call(v)")])
        self.assertEqual(self.read(key="B", fields=["index"])["items"], [{"index": 2}])
        self.assertEqual(self.read(offset=3, fields=["key"])["items"], [{"key": None}, {"key": None}])

    def test_reverse_dependencies_count_curves_not_variables_or_owners(self):
        self.keys.animation_data = animation(curve(self.path, variable(target(self.keys, self.other))))
        self.rig.animation_data = animation(curve("scale", variable(target(self.rig, self.path))),
                                            curve("location", variable(target(self.keys, self.path)),
                                                  variable(target(self.keys, self.other)), muted=True, valid=False),
                                            curve("scale", variable(target(self.keys))))
        self.users.extend([self.rig, self.keys])
        self.assertEqual(driver_dependencies(self.bpy, self.keys), dict(incoming=1, outgoing=2))
        page = self.read(key="B", limit=1, offset=1)
        self.assertEqual((page["incoming"], page["outgoing"], page["total"]), (1, 2, 2))
        item, = page["items"]
        self.assertEqual((item["direction"], item["owner"]["uid"], item["index"]), ("OUTGOING", 5, 1))
        self.assertTrue(item["mute"] and item["curve_valid"] and not item["is_valid"])
        self.assertIsNone(item["key"])
        self.assertTrue(item["keys_truncated"] and item["variables_truncated"])
        self.assertEqual(item["variable_total"], 2)
        self.assertEqual(item["variables"][0]["targets"][0]["key"], self.a.name)
        self.assertEqual(self.read(fields=["keys"])["items"][0],
                         dict(keys=[self.a.name, "B"], key_total=2, keys_truncated=False))
        self.assertEqual(self.read(offset=2)["items"][0]["key"], None)

    def test_missing_targets_and_context_not_silently_dropped(self):
        diff = variable(target(self.rig, bone="A"), target(self.rig, bone="Unknown"), kind="LOC_DIFF")
        context = variable(target(path="frame_current"), kind="CONTEXT_PROP")
        transform = variable(target(self.rig, bone="A"), kind="TRANSFORMS")
        self.keys.animation_data = animation(curve(self.other, diff, context, transform, variable(target())))
        short = self.read(limit=1)["items"][0]
        self.assertEqual(short["missing_targets"], 2)
        self.assertTrue(short["variables"][0]["targets_truncated"])
        self.assertEqual(short["variables"][0]["target_total"], 2)
        variables = self.read(fields=["variables"])["items"][0]["variables"]
        row = variables[1]["targets"][0]
        self.assertFalse(row["missing"])
        self.assertEqual((row["context_property"], row["data_path"]), ("ACTIVE_SCENE", "frame_current"))
        row = variables[2]["targets"][0]
        self.assertEqual((row["bone_target"], row["transform_type"], row["transform_space"]),
                         ("A", "LOC_X", "LOCAL_SPACE"))
        self.assertEqual(row["id"]["uid"], 5)
        self.assertTrue(variables[-1]["targets"][0]["missing"])

    def test_active_slot_only_and_meta_strip_counts(self):
        ad = self.keys.animation_data = animation()
        ad.action_slot = NS(identifier="KEFace", target_id_type="KEY", handle=9)
        bags = [NS(slot_handle=8, fcurves=[curve(self.other)]),
                NS(slot_handle=9, fcurves=[curve(self.path), curve("eval_time")])]
        ad.action = block("Face", 55, layers=[NS(name="Base", strips=[NS(channelbags=bags)])])
        child = NS(name="Walk", type="CLIP", mute=False, action=ad.action, action_slot=ad.action_slot)
        strip = NS(name="Meta", type="META", mute=True, action=None, action_slot=None, strips=[child])
        ad.nla_tracks = [NS(name="Stack", mute=False, strips=[strip])]
        row = self.read(key="B", limit=1)["animation"]
        self.assertEqual((row["slot"]["handle"], row["channel_total"], row["channels"][0]["key"]),
                         (9, 2, self.a.name))
        self.assertEqual((row["nla_tracks"], row["strip_total"]), (1, 2))
        self.assertTrue(row["channels_truncated"] and row["strips_truncated"])
        self.assertEqual(self.read()["animation"]["strips"][1]["slot"]["identifier"], "KEFace")
        ad.action_slot = None
        self.assertEqual(self.read()["animation"]["channel_total"], 0)

    def test_guard_obeys_deadline(self):
        with patch("BlenderTools._core.monotonic", side_effect=[0, 2]), time_budget(1):
            with self.assertRaises(QueryError) as caught:
                driver_dependencies(self.bpy, self.keys)
        self.assertEqual(caught.exception.code, "TIMEOUT")

    def test_guard_reuses_supplied_users_without_reading_user_map(self):
        self.keys.animation_data = animation(curve(self.path, muted=True))
        self.rig.animation_data = animation(curve("scale", variable(target(self.keys, self.path))))
        self.assertEqual(driver_dependencies(self.bpy, self.keys, users=[self.rig, self.keys]),
                         dict(incoming=1, outgoing=1))
        self.assertEqual(driver_dependencies(self.bpy, self.keys, users=set()),
                         dict(incoming=1, outgoing=0))
        self.bpy.data.user_map.assert_not_called()
        with self.assertRaises(TypeError):
            driver_dependencies(self.bpy, self.keys, self.users)
