"""几何投射的参数、旧计划兼容和只读边界。"""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _projection as projection


class ProjectionTests(unittest.TestCase):
    def test_legacy_default(self):
        self.assertEqual(projection.request(1, "EMIT", None, 0., 0.), {})
        with patch.object(projection.state, "source", return_value="legacy") as source:
            self.assertEqual(projection.signature(1, None), "legacy")
            source.assert_called_once_with(1)

    def test_sources(self):
        sources = [3, 2]
        accepted = projection.request(1, "NORMAL", sources, .125, 1)
        sources.clear()
        self.assertEqual(accepted, dict(bake_type="NORMAL", source_uids=[2, 3],
                                        cage_extrusion=.125, max_ray_distance=1.))
        for value in (None, [], [1], [2, 2], [0], [False], [-1], ["2"], 2, list(range(2, 35))):
            with self.subTest(value=value):
                error = bt.plan_bake_execution(object_uid=1, output_dir="out", bake_type="AO", source_uids=value)
                self.assertEqual(error["error"]["code"], "INVALID_ARGUMENT")

    def test_projection_not_applied_to_emit(self):
        for args in (dict(source_uids=[]), dict(cage_extrusion=.5), dict(source_uids=[2]),
                     dict(max_ray_distance=1.), dict(bake_type="OTHER"), dict(bake_type=False)):
            with self.subTest(args=args):
                error = bt.plan_bake_execution(object_uid=1, output_dir="out", **args)
                self.assertEqual(error["error"]["code"], "INVALID_ARGUMENT")

    def test_distance(self):
        for key in ("cage_extrusion", "max_ray_distance"):
            for value in (None, True, -1., 1e7, float("inf"), float("nan"), "1"):
                with self.subTest(key=key, value=value):
                    reply = bt.plan_bake_execution(object_uid=1, output_dir="out", bake_type="NORMAL",
                                                   source_uids=[2], **{key: value})
                    self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_absent_or_wrong_source(self):
        for uid, expected in ((2, "SOURCE_NOT_MESH"), (3, "SOURCE_NOT_FOUND")):
            info = dict(bake_options={}, context=dict(target="IMAGE_TEXTURES", save_mode="INTERNAL"))
            host = NS(app=NS(background=True))
            scene = NS(objects=[NS(session_uid=2, type="LIGHT")])
            args = dict(projection.request(1, "AO", [uid], .1, 0), interactive=False)
            blockers = set()
            with patch.object(projection, "_host", return_value=(host, scene, None)):
                projection.describe(info, args, blockers)
            self.assertIn(expected, blockers)
            self.assertTrue(info["bake_options"]["use_selected_to_active"])
            self.assertFalse(info["projection"]["ray_hits_verified"])
            self.assertEqual(info["projection"]["sources"], [])

    def test_explicit_evaluation(self):
        default = projection.request(1, "NORMAL", [2], 0, 0)
        self.assertEqual(projection.request(1, "NORMAL", [2], 0, 0, "ORIGINAL"), default)
        self.assertNotIn("geometry_source", default)
        for value in (None, "EDIT", True, {}, "evaluated"):
            reply = bt.plan_bake_execution(object_uid=1, output_dir="out", bake_type="NORMAL",
                                           source_uids=[2], geometry_source=value)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        reply = bt.plan_bake_execution(object_uid=1, output_dir="out", geometry_source="EVALUATED")
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        for kind in ("NORMAL", "AO"):
            self.assertEqual(projection.request(1, kind, [2], 0, 0, "EVALUATED")["geometry_source"],
                             "EVALUATED")

    def test_eligible_slot_ownership(self):
        from BlenderTools import _projection_geometry as geometry
        from BlenderTools._core import QueryError
        mat = NS(session_uid=15)
        obj = NS(material_slots=[NS(material=mat, link="DATA")])
        slot = NS(material=NS(original=mat), link="DATA")
        view = NS(owner=NS(material_slots=[slot]), slots=1, data=NS(polygons=[NS(material_index=0)]))
        self.assertEqual(geometry._slots(obj, view), [1])
        for value in (None, NS(session_uid=16)):
            slot.material = NS(original=value)
            with self.assertRaises(QueryError):
                geometry._slots(obj, view)
        slot.material = NS(original=mat)
        view.data.polygons = []
        with self.assertRaises(QueryError):
            geometry._slots(obj, view)
        view.data.polygons = [NS(material_index=1)]
        with self.assertRaises(QueryError):
            geometry._slots(obj, view)

    def test_eligibility_preserves_other_blockers(self):
        info = dict(bake_options={}, context=dict(target="IMAGE_TEXTURES", save_mode="INTERNAL"))
        host = NS(app=NS(background=True))
        scene = NS(objects=[NS(session_uid=2, type="MESH", name="High", library=None,
                               data=NS(session_uid=3, polygons=[]))])
        args = dict(projection.request(1, "AO", [2], .1, 0, "EVALUATED"), object_uid=1, interactive=False)
        blockers = {"RENDER_MODIFIERS", "UNSUPPORTED_SETTINGS", "UNUSED_SLOT"}
        with patch.object(projection, "_host", return_value=(host, scene, None)), \
                patch.object(projection.geometry, "check_inputs") as guard:
            projection.describe(info, args, blockers)
        guard.assert_called_once()
        self.assertEqual(blockers, {"UNUSED_SLOT"})
        self.assertEqual(info["projection"]["geometry_source"], "EVALUATED")
        self.assertFalse(info["projection"]["render_equivalence_verified"])

    def test_no_host(self):
        with patch.dict("sys.modules", bpy=None):
            for name in ("NORMAL", "AO"):
                reply = bt.plan_bake_execution(object_uid=1, output_dir="out", bake_type=name, source_uids=(2,))
                self.assertEqual(reply["error"]["code"], "NO_HOST")
