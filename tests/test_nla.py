"""原始 NLA 归属、轨道与嵌套条带分页。离线样例不执行动画求值。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._core import QueryError, time_budget
from BlenderTools._nla import iter_strips
from test_queries import LayerObjects, block, geometry, instance


def track(name, *strips):
    return NS(name=name, active=False, select=False, is_solo=False, mute=False, lock=False, strips=strips)


def strip(name, start, end, *children):
    return NS(name=name, type="META" if children else "CLIP", strips=children, action=None, action_slot=None,
              frame_start=start, frame_end=end, action_frame_start=1, action_frame_end=4.75, scale=1.5,
              repeat=2, use_reverse=True, use_auto_blend=False, blend_in=1, blend_out=0.25, blend_type="ADD",
              extrapolation="HOLD_FORWARD", use_sync_length=False, use_animated_influence=False,
              use_animated_time=False, use_animated_time_cyclic=False, strip_time=1.25, influence=0.625,
              fcurves=[], modifiers=[], mute=False, active=False, select=True)


def curve(path):
    return NS(data_path=path, array_index=0, mute=False, keyframe_points=range(2),
              sampled_points=(), modifiers=(), extrapolation="CONSTANT")


class NlaTests(unittest.TestCase):
    def setUp(self):
        mesh = geometry(11, 1)
        mesh.id_type, mesh.shape_keys, mesh.animation_data = "MESH", None, None
        self.obj = obj = instance("Rig", 1, mesh)
        obj.id_type, obj.animation_data = "OBJECT", None
        layer = LayerObjects([obj])
        layer.active = obj
        self.scene = block("Scene", 10, frame_current=8, frame_subframe=0.125, objects=layer,
                           render=NS(fps=24, fps_base=1.001))
        ctx = NS(scene=self.scene, view_layer=NS(objects=layer), mode="OBJECT")
        host = NS(context=ctx, data=NS(objects=layer, actions=[]))
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def setup_tracks(self):
        self.clip = strip("片段", 7.5, 18.75)
        self.clip.action = block("Walk", 23, id_type="ACTION")
        self.clip.action_slot = NS(handle=3, identifier="OBLeg", target_id_type="OBJECT")
        nested = strip("内层", 7.5, 18.75, self.clip)
        outer = strip("外层", 6, 20, strip("片段", 6, 7), nested)
        self.base = track("底", strip("首段", -2.25, 4), outer)
        self.base.mute = self.base.lock = True
        self.top = track("上", strip("片段", 3, 19))
        self.top.is_solo = self.top.active = True
        self.top.strips[0].mute = True
        self.ad = self.obj.animation_data = NS(
            action=block("Current", 21, id_type="ACTION"),
            action_slot=NS(handle=2, identifier="OBRig", target_id_type="OBJECT"),
            action_blend_type="REPLACE", action_influence=1.0, action_extrapolation="HOLD",
            drivers=[], use_nla=False, use_tweak_mode=False, nla_tracks=[self.base, track("空"), self.top])

    def read(self, tool="nla_strips", **args):
        response = bt.call(tool, **args)
        self.assertTrue(response["ok"], response)
        json.dumps(response, allow_nan=False)
        return response["data"]

    def test_absent_owner_and_empty_animation(self):
        self.assertEqual(list(iter_strips(None)), [])
        for tool in ("nla_tracks", "nla_strips"):
            for owner in ("OBJECT", "DATA", "SHAPE_KEYS"):
                data = self.read(tool, owner=owner, offset=4)
                self.assertEqual((data["total"], data["track_total"], data["strip_total"]), (0, 0, 0))
                self.assertEqual(data["items"], [])
                self.assertIsNone(data["next_offset"])
        self.assertIsNone(self.obj.animation_data)
        self.assertIsNone(self.obj.data.animation_data)
        self.assertIsNone(self.obj.data.shape_keys)

    def test_track_ranges_and_totals(self):
        self.setup_tracks()
        result = self.read("nla_tracks", limit=1)
        self.assertEqual((result["frame"], result["subframe"], result["use_nla"]), (8, 0.125, False))
        self.assertEqual((result["track_total"], result["strip_total"], result["next_offset"]), (3, 6, 1))
        row, = result["items"]
        self.assertTrue(row["mute"] and row["lock"])
        self.assertEqual((row["top_level_total"], row["strip_total"]), (2, 5))
        self.assertEqual((row["frame_start"], row["frame_end"]), (-2.25, 20))
        page = self.read("nla_tracks", fields=bt.help("nla_tracks")["fields"], offset=1)
        empty, top = page["items"]
        self.assertEqual((empty["frame_start"], empty["frame_end"], empty["strip_total"]), (None, None, 0))
        self.assertTrue(top["active"] and top["is_solo"] and not top["mute"])
        self.assertEqual(top["track_index"], 2)

    def test_owner_does_not_fall_back_to_object(self):
        self.setup_tracks()
        mesh = self.obj.data
        mesh.shape_keys = block("Morphs", 12, id_type="KEY", animation_data=self.ad)
        self.obj.animation_data = None
        self.assertEqual(self.read(owner="OBJECT")["total"], 0)
        self.assertEqual(self.read(owner="DATA")["total"], 0)
        page = self.read(owner="SHAPE_KEYS", name=self.obj.name, uid=self.obj.session_uid, limit=1)
        self.assertEqual((page["owner"]["uid"], page["owner_kind"], page["total"]), (12, "SHAPE_KEYS", 6))
        self.assertEqual(page["items"][0]["name"], "首段")

    def test_meta_path_filter_and_pagination(self):
        self.setup_tracks()
        found = [(i, path, s.name) for i, _, path, s in iter_strips(self.ad)]
        self.assertEqual(found, [(0, [0], "首段"), (0, [1], "外层"), (0, [1, 0], "片段"),
                                 (0, [1, 1], "内层"), (0, [1, 1, 0], "片段"), (2, [0], "片段")])
        result = self.read(track_index=0, offset=1, limit=2, fields=["name", "path"])
        self.assertEqual((result["strip_total"], result["total"], result["next_offset"]), (6, 5, 3))
        self.assertEqual(result["items"], [{"name": "外层", "path": [1]}, {"name": "片段", "path": [1, 0]}])
        self.assertFalse(self.read(track_index=0, offset=3, limit=2)["truncated"])
        for index in (1, 3, 99):
            self.assertEqual(self.read(track_index=index)["total"], 0)
        last, = self.read(track_index=2)["items"]
        self.assertTrue(last["track_solo"] and not last["track_mute"] and last["mute"])
        self.assertEqual((last["track_index"], last["path"]), (2, [0]))

    def test_slot_and_raw_values_are_not_current_action_or_final_influence(self):
        self.setup_tracks()
        page = self.read(offset=3, limit=2)
        nested, row = page["items"]
        self.assertIsNone(nested["action"])
        self.assertIsNone(nested["slot"])
        self.assertEqual((page["action"]["uid"], page["slot"]["handle"]), (21, 2))
        self.assertEqual((row["action"]["uid"], row["slot"]["handle"]), (23, 3))
        self.assertEqual((row["frame_start"], row["frame_end"]), (7.5, 18.75))
        self.assertEqual((row["action_frame_start"], row["action_frame_end"]), (1, 4.75))
        self.assertEqual((row["blend_type"], row["scale"], row["repeat"]), ("ADD", 1.5, 2))
        self.assertTrue(row["track_mute"] and not row["mute"] and row["use_reverse"])
        self.assertEqual(row["influence"], 0.625)

    def test_control_curves_bounded_and_no_evaluation(self):
        self.setup_tracks()
        self.clip.fcurves = [curve("strip_time"), curve("influence")]
        self.clip.use_animated_time = self.clip.use_animated_influence = True
        self.clip.use_animated_time_cyclic = True
        self.clip.modifiers.append(NS())
        row, = self.read(offset=4, limit=1, fields=bt.help("nla_strips")["fields"])["items"]
        self.assertTrue(row["use_animated_time"] and row["use_animated_time_cyclic"] and row["use_animated_influence"])
        self.assertEqual((row["strip_time"], row["modifier_total"]), (1.25, 1))
        controls, = self.read(offset=4, limit=1, fields=["fcurves"])["items"]
        self.assertEqual(set(controls), {"fcurves", "fcurve_total", "fcurves_truncated"})
        self.assertTrue(controls["fcurves_truncated"])
        self.assertEqual(controls["fcurve_total"], 2)
        first, = controls["fcurves"]
        self.assertEqual((first["data_path"], first["keyframe_total"], first["sampled_total"]), ("strip_time", 2, 0))
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe), (8, 0.125))

    def test_only_requested_rows_and_fields(self):
        self.setup_tracks()
        del self.clip.fcurves, self.clip.action, self.clip.action_slot
        self.assertEqual(self.read(track_index=2)["total"], 1)
        page = self.read(offset=4, limit=1, fields=["track", "name"])
        self.assertEqual(page["items"], [{"track": "底", "name": "片段"}])

    def test_validation(self):
        for args in (dict(track_index=-1), dict(track_index=False), dict(track_index=0.5),
                     dict(fields=["bogus"]), dict(fields=["path", "path"]), dict(limit=0),
                     dict(offset=False), dict(owner="BAD")):
            with self.subTest(args=args):
                self.assertEqual(bt.call("nla_strips", **args)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.call("nla_tracks", fields=["path"])["error"]["code"], "INVALID_ARGUMENT")

    def test_deep_meta_and_timeout(self):
        leaf = NS(type="CLIP")
        nested = leaf
        for _ in range(1050):
            nested = NS(type="META", strips=[nested])
        ad = NS(nla_tracks=[track("深", nested)])
        _, _, path, last = next(r for r in iter_strips(ad) if r[-1] is leaf)
        self.assertEqual(path, [0]*1051)
        self.assertIs(last, leaf)
        with self.assertRaises(QueryError) as error, time_budget(1e-20):
            next(iter_strips(ad))
        self.assertEqual(error.exception.code, "TIMEOUT")
