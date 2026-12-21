"""离线核对动作 ID、槽、直接绑定及实际动画所有者。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from test_queries import LayerObjects, block, geometry, instance


class Action:
    """与 user_map 的 ID 键一致，按身份区分同名动作。"""

    def __init__(self, name, uid, *slots):
        self.name, self.session_uid, self.library = name, uid, None
        self.slots, self.layers = list(slots), []
        self.users = 0
        self.frame_range, self.curve_frame_range = (1, 20), (1.25, 15.5)
        self.use_frame_range, self.use_cyclic, self.use_fake_user = True, False, False


def slot(handle, label, kind="OBJECT"):
    return NS(handle=handle, identifier=label, name_display=label[2:], target_id_type=kind,
              active=False, select=False)


def link(action=None, bound=None):
    return NS(action=action, action_slot=bound, action_slot_handle=bound.handle if bound else 0,
              last_slot_identifier=bound.identifier if bound else "OBLast")


def animation(action=None, bound=None):
    return NS(**vars(link(action, bound)), drivers=[], nla_tracks=[], action_blend_type="REPLACE",
              action_extrapolation="HOLD", action_influence=0.75, use_nla=True, use_tweak_mode=False,
              action_tweak_storage=None, action_slot_handle_tweak_storage=0)


def clip(action, bound, mute=False):
    return NS(**vars(link(action, bound)), type="CLIP", name="Walk", mute=mute)


class AnimationTests(unittest.TestCase):
    def setUp(self):
        self.mesh = mesh = geometry(2, 2)
        mesh.id_type, mesh.shape_keys, mesh.animation_data = "MESH", None, None
        self.obj = obj = instance("Hero", 1, mesh)
        obj.id_type, obj.users, obj.animation_data = "OBJECT", 1, None
        self.objects = LayerObjects([obj])
        self.objects.active = obj
        self.scene = block("Scene", 30, objects=self.objects, frame_current=12, frame_subframe=0.25,
                           render=NS(fps=24, fps_base=1.001))
        self.ctx = NS(scene=self.scene, view_layer=NS(objects=self.objects))
        self.users = {}
        self.data = NS(actions=[], user_map=Mock(side_effect=lambda *, subset: {a: self.users.get(a, [])
                                                                             for a in subset}))
        modules = patch.dict(sys.modules, {"bpy": NS(context=self.ctx, data=self.data)})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, tool="animation", **args):
        result = bt.call(tool, **args)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def error(self, tool, code, **args):
        result = bt.call(tool, **args)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["error"]["code"], code, result)

    def shared(self):
        first, second = slot(-7, "OBHero"), slot(8, "MEForm", "MESH")
        second.active = True
        a = Action("Walk", 10, first, second, slot(9, "OBEmpty"))
        a.users = 13
        a.layers = [NS(strips=[NS(type="KEYFRAME", channelbags=[
            NS(slot_handle=-7, fcurves=range(2)), NS(slot_handle=8, fcurves=range(4))])]),
                    NS(strips=[NS(type="KEYFRAME", channelbags=[NS(slot_handle=-7, fcurves=range(1))])])]
        b = Action("Walk", 11, slot(-7, "OBHero"))
        b.library = block("External", 70)
        self.data.actions = [b, a]
        ad = self.obj.animation_data = animation(a, first)
        ad.use_nla = False
        meta = NS(**vars(link()), name="Meta", type="META", mute=False, strips=[clip(a, first, mute=True)])
        ad.nla_tracks = [NS(name="Muted", mute=True, is_solo=False,
                            strips=[clip(a, first), clip(b, b.slots[0]), meta])]
        self.mesh.animation_data = animation(a, second)
        self.mesh.shape_keys = block("Keys", 3, id_type="KEY", users=1, animation_data=animation(a))
        other = block("Other", 4, id_type="OBJECT", animation_data=animation(b, b.slots[0]))
        other.animation_data.action_tweak_storage = a
        # user_map 中还可能有仅用于微调暂存、约束等的引用，不能推断存在活动动作。
        self.users[a] = [other, self.mesh.shape_keys, self.obj, self.mesh, block("Indirect", 5)]
        self.users[b] = [other, self.obj]
        return a, b

    def test_offline_and_invalid_arguments_precede_host(self):
        with patch.dict(sys.modules, {"bpy": None}):
            for tool in ("animation", "actions", "action_slots", "action_bindings"):
                required = {} if tool in ("animation", "actions") else dict(action_uid=1)
                self.error(tool, "NO_HOST", **required)
                for bad in (dict(limit=True), dict(limit=101), dict(fields=[]), dict(fields=["unknown"])):
                    self.error(tool, "INVALID_ARGUMENT", **required, **bad)
                for value in (True, 0, -1, 1.0, "1"):
                    self.error(tool, "INVALID_ARGUMENT", **{"action_uid" if required else "uid": value})
                if required:
                    self.error(tool, "INVALID_ARGUMENT")
                if tool != "animation":
                    self.error(tool, "INVALID_ARGUMENT", offset=-1, **required)
            for value in (None, "KEY", "object", 1):
                self.error("animation", "INVALID_ARGUMENT", owner=value)
            for value in (False, 1.0, "0", -(2**31)-1, 2**31):
                self.error("action_bindings", "INVALID_ARGUMENT", action_uid=10, slot_handle=value)
            self.error("actions", "INVALID_ARGUMENT", name=" ")
            self.error("actions", "INVALID_ARGUMENT", fields=["uid", "uid"])

    def test_empty_scene_and_missing_action(self):
        self.objects.clear()
        self.objects.active = None
        self.error("animation", "NO_ACTIVE")
        self.error("animation", "NOT_FOUND", uid=1)
        self.assertEqual(self.read("actions")["items"], [])
        for tool in ("action_slots", "action_bindings"):
            self.error(tool, "ACTION_NOT_FOUND", action_uid=10)
        self.data.user_map.assert_not_called()
        self.ctx.scene = None
        self.error("actions", "NO_CONTEXT")

    def test_absent_block_and_animation_are_distinct(self):
        self.assertEqual(self.read()["slot_status"], "NO_ANIMATION")
        absent = self.read(owner="SHAPE_KEYS")
        self.assertEqual((absent["owner"], absent["slot_status"]), (None, "NO_OWNER"))
        self.assertIsNone(self.mesh.shape_keys)
        self.assertIsNone(self.obj.animation_data)
        self.obj.animation_data = animation()
        self.assertEqual(self.read()["slot_status"], "NO_ACTION")
        self.obj.data = None
        self.assertEqual(self.read(owner="DATA")["slot_status"], "NO_OWNER")
        self.error("animation", "IDENTITY_MISMATCH", uid=1, name="hero")

    def test_empty_action_and_unassigned_slot(self):
        action = Action("Empty", 10)
        self.data.actions.append(action)
        self.obj.animation_data = animation(action)
        self.users[action] = [self.obj]
        row, = self.read("actions")["items"]
        self.assertEqual((row["slot_total"], row["bag_total"], row["curve_total"], row["binding_total"]),
                         (0, 0, 0, 1))
        self.assertEqual(self.read("action_slots", action_uid=10)["items"], [])
        self.assertEqual(self.read()["slot_status"], "UNASSIGNED")
        item, = self.read("action_bindings", action_uid=10)["items"]
        self.assertEqual((item["slot"], item["slot_status"]), (None, "UNASSIGNED"))
        self.error("action_bindings", "SLOT_NOT_FOUND", action_uid=10, slot_handle=0)
        self.assertEqual((action.layers, action.slots), ([], []))

    def test_bound_slot_only_and_shared_data(self):
        a, b = self.shared()
        fields = bt.help("animation")["fields"]
        result = self.read(name="Hero", uid=1, fields=fields)
        self.assertEqual((result["owner"]["uid"], result["slot_handle"], result["slot_status"]), (1, -7, "BOUND"))
        self.assertEqual((result["bag_total"], result["curve_total"], result["strip_total"]), (2, 3, 4))
        self.assertEqual((result["frame"], result["subframe"], result["fps"], result["fps_base"]), (12, 0.25, 24, 1.001))
        mesh = self.read(owner="DATA", fields=fields)
        self.assertEqual((mesh["owner"]["uid"], mesh["owner_users"], mesh["curve_total"]), (2, 2, 4))
        keys = self.read(owner="SHAPE_KEYS", fields=fields)
        self.assertEqual((keys["owner"]["uid"], keys["slot_status"], keys["curve_total"]), (3, "UNASSIGNED", 0))
        self.assertEqual(keys["last_slot_identifier"], "OBLast")
        self.assertEqual(self.read(uid=1, fields=["action"])["action"]["uid"], a.session_uid)
        self.assertIsNot(self.obj.animation_data.action, b)
        self.data.user_map.assert_not_called()

    def test_driver_preview_and_projection(self):
        self.shared()
        self.obj.animation_data.drivers = [
            NS(data_path="location", array_index=2, mute=True, driver=NS(type="SUM", variables=[1, 2])),
            NS()]  # 第二项缺少字段，第一页不应读取。
        row = self.read(fields=["drivers"], limit=1)
        self.assertEqual(row, dict(driver_total=2, drivers_truncated=True, drivers=[
            dict(data_path="location", array_index=2, mute=True, type="SUM", variable_total=2)]))
        self.assertEqual(self.read(fields=["frame"]), {"frame": 12})

    def test_file_actions_user_count_and_matching(self):
        a, _ = self.shared()
        page = self.read("actions", name="Walk", limit=1, fields=bt.help("actions")["fields"])
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.data.user_map.assert_called_once_with(subset=[a])
        row, = page["items"]
        self.assertEqual((row["uid"], row["users"], row["binding_total"], row["owner_total"]), (10, 13, 5, 3))
        self.assertEqual((row["active_total"], row["nla_total"], row["bag_total"], row["curve_total"]), (3, 2, 3, 7))
        self.assertEqual((row["strip_total"], row["layer_total"], row["slot_total"]), (2, 2, 3))
        self.assertIs(row["use_frame_range"], True)
        self.assertEqual((row["frame_range"], row["curve_frame_range"]), ([1, 20], [1.25, 15.5]))
        second = self.read("actions", offset=1, fields=["uid", "library_uid"])
        self.assertEqual(second["items"], [dict(uid=11, library_uid=70)])
        self.assertFalse(second["truncated"])
        self.assertEqual(self.read("actions", name="walk")["total"], 0)
        self.assertEqual(self.read("actions", name="Walk", uid=12)["total"], 0)
        self.assertEqual(self.data.user_map.call_count, 1)

    def test_slots_include_empty_and_ignore_ui_active(self):
        self.shared()
        page = self.read("action_slots", action_uid=10, fields=bt.help("action_slots")["fields"])
        first, second, empty = page["items"]
        self.assertEqual((first["handle"], first["active"], first["curve_total"]), (-7, False, 3))
        self.assertEqual((first["owner_total"], first["active_total"], first["nla_total"]), (1, 1, 2))
        self.assertEqual((second["handle"], second["active"], second["binding_total"]), (8, True, 1))
        self.assertEqual((empty["curve_total"], empty["binding_total"], empty["bag_total"]), (0, 0, 0))
        self.assertEqual(self.read("action_bindings", action_uid=10, slot_handle=9)["total"], 0)
        self.data.user_map.reset_mock()
        short = self.read("action_slots", action_uid=10, offset=1, limit=1, fields=["index", "handle"])
        self.assertEqual(short["items"], [dict(index=1, handle=8)])
        self.assertEqual(short["next_offset"], 2)
        self.data.user_map.assert_not_called()

    def test_binding_identity_and_nested_nla(self):
        self.shared()
        query = dict(action_uid=10, slot_handle=-7, fields=bt.help("action_bindings")["fields"])
        page = self.read("action_bindings", **query, limit=2)
        self.assertEqual((page["total"], page["next_offset"]), (3, 2))
        active, nla = page["items"]
        self.assertEqual((active["kind"], active["path"], active["track_index"]), ("ACTIVE", None, None))
        self.assertEqual((nla["kind"], nla["path"], nla["owner"]["uid"]), ("NLA", [0], 1))
        self.assertTrue(nla["track_mute"] and not nla["strip_mute"] and not nla["use_nla"])
        nested, = self.read("action_bindings", **query, offset=2)["items"]
        self.assertEqual((nested["path"], nested["strip_mute"], nested["slot_handle"]), ([2, 0], True, -7))
        other = self.read("action_bindings", action_uid=11, slot_handle=-7, fields=["kind", "path"])
        self.assertEqual(other["items"], [dict(kind="NLA", path=[1]), dict(kind="ACTIVE", path=None)])
        self.error("action_bindings", "SLOT_NOT_FOUND", action_uid=11, slot_handle=8)
        all_rows = self.read("action_bindings", action_uid=10)["items"]
        self.assertEqual([row["owner"]["uid"] for row in all_rows], [2, 1, 1, 1, 3])
        self.assertEqual(all_rows[-1]["slot_status"], "UNASSIGNED")
