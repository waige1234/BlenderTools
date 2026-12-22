"""接收端入口、指纹和事务保护。无需 Blender。"""

from copy import deepcopy
from hashlib import sha256
import json
from math import atan2, cos, pi, sin, sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _clip_conform as api
from BlenderTools._core import QueryError


def handoff():
    meta = dict(name="Take", format="GLTF", start=1, end=9, fps=30, fps_base=1.001, subdivisions=4,
                shape_animated=True, files={"sample.gltf": "a"*64}, parents={"Root": None},
                heads={"Root": [0., 0., 0.]}, tails={"Root": [0., .025, 0.]}, lengths={"Root": .025})
    return dict(meta=meta, digest=api.digest(meta))


def request():
    return dict(rig_uid=101, mesh_uid=102, handoff=handoff(), filepath="sample.gltf", fps=24)


def host():
    return NS(app=NS(background=True), data=NS(filepath="", is_saved=False)), None, Mock()


class PreflightTests(unittest.TestCase):
    def test_rotation_options(self):
        self.assertIn("rotation_tolerance", bt.help("plan_clip_conform")["signature"])
        self.assertIsNone(api._rotation(request()))
        for tol in (1e-6, pi):
            options = dict(rotation_tolerance=tol, rotation_max_depth=0, rotation_max_keys=0)
            self.assertTrue(callable(api.plan_clip_conform(**request(), **options)))
            self.assertEqual(api._rotation(options), dict(tolerance=tol, max_keys=0, max_depth=0))
        with patch.object(api, "_host") as get:
            for key, invalid in (("rotation_tolerance", [True, "0.1", 0., 1e-8, 4., float("nan"), float("inf")]),
                                 ("rotation_max_depth", [True, .5, -1, 17]),
                                 ("rotation_max_keys", [False, -1, 4097, 1.])):
                for value in invalid:
                    args = dict(request(), **{key: value})
                    result = bt.batch([dict(tool="scene"), dict(tool="plan_clip_conform", args=args)])
                    self.assertEqual((result["completed"], result["error"]["code"]), (0, "INVALID_ARGUMENT"))
            get.assert_not_called()

    def test_dispatch(self):
        self.assertTrue(bt.help("plan_clip_conform")["batch"])
        for tool in ("restore_clip", "conform_clip"):
            doc = bt.help(tool)
            self.assertFalse(doc["batch"] or doc["read_only"] or doc["writes_files"])
            r = bt.batch([dict(tool="scene"), dict(tool=tool)])
            self.assertEqual((r["completed"], r["error"]["code"]), (0, "WRITE_IN_BATCH"))
        self.assertEqual(bt.restore_clip(token="unknown")["error"]["code"], "INVALID_TOKEN")

    def test_reject_before_host(self):
        with patch.object(api, "_host") as get:
            for change in (dict(fps=True), dict(fps_base=0), dict(fps_base=float("nan")), dict(mesh_uid=101),
                           dict(handoff=[]), dict(filepath=""), dict(rig_uid=-2)):
                result = bt.plan_clip_conform(**dict(request(), **change))
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
            for n in (0, True, 3, 16, 4.):
                report = bt.plan_clip_exchange(format="GLB", clips=[dict(name="Take", start=1, end=9)],
                                               subdivisions=n)
                self.assertEqual(report["error"]["code"], "INVALID_ARGUMENT")
            get.assert_not_called()

    def test_integrity_and_bounds(self):
        src = json.loads(json.dumps(handoff()))
        self.assertEqual(api._metadata(src), src["meta"])
        src["meta"]["end"] += 1
        with self.assertRaises(QueryError):
            api._metadata(src)
        for change in (dict(end=500000), dict(start=-1), dict(fps=12000), dict(shape_animated=0),
                       dict(lengths={"Root": 0}), dict(heads={"Root": [1, 2]}), dict(subdivisions=True)):
            meta = dict(src["meta"], **change)
            with self.assertRaises(QueryError):
                api._metadata(dict(meta=meta, digest=api.digest(meta)))

    def test_files_and_dependencies(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()/"Take"
            folder.mkdir()
            path = folder/"sample.gltf"
            doc = dict(asset=dict(version="2.0"), buffers=[dict(byteLength=4, uri="sample.bin")])
            path.write_text(json.dumps(doc), encoding="utf8")
            asset = folder/"sample.bin"
            asset.write_bytes(b"data")
            meta = handoff()["meta"]
            meta["files"] = {p.name: sha256(p.read_bytes()).hexdigest() for p in (path, asset)}
            original = api._files(str(path), meta)
            self.assertEqual(api._files(str(path), meta), original)
            for other in ("sample.gltf", folder/"other.gltf", folder/".."/"Take"/path.name):
                with self.assertRaises(QueryError):
                    api._files(str(other), meta)
            asset.write_bytes(b"test")
            with self.assertRaises(QueryError):
                api._files(str(path), meta)
            asset.unlink()
            with self.assertRaises(QueryError):
                api._files(str(path), meta)

    def test_rest_identity(self):
        meta = handoff()["meta"]
        bone = NS(name="Root", parent=None, head_local=(0., 0., 0.), tail_local=(0., 1., 0.))
        rig = NS(data=NS(bones=[bone]), matrix_world=type("I", (), {"__matmul__": lambda s, v: v})())
        api._rig_check(rig, .01, meta)
        with self.assertRaises(QueryError):
            api._rig_check(rig, .01, meta, corrected=True)
        bone.tail_local = (0., 2.5, 0.)
        api._rig_check(rig, .01, meta, corrected=True)
        bone.tail_local = (0., -2.5, 0.)
        with self.assertRaises(QueryError):
            api._rig_check(rig, .01, meta)
        bone.head_local = (1., 0., 0.)
        with self.assertRaises(QueryError):
            api._rig_check(rig, .01, meta)
        bone.name = "Missing"
        with self.assertRaises(QueryError):
            api._rig_check(rig, .01, meta)

    def test_factory_empty_editor_and_import_container(self):
        empty = NS(type="EMPTY", constraints=[], parent_type="OBJECT", instance_type="NONE", children=[])
        layer = NS()
        scope = dict(library=None, override_library=None, is_editable=True)
        def make():
            return NS(**scope, data=NS(**scope, users=1, shape_keys=None), users_scene=[1], constraints=[],
                      visible_get=lambda view_layer: view_layer == layer, modifiers=[], children=[])
        rig, mesh = make(), make()
        rig.children.append(empty)
        rig.pose = NS(bones=[])
        mesh.modifiers.append(NS(type="ARMATURE", object=rig, show_viewport=True))
        scene = NS(objects=[rig, mesh], sequence_editor=NS(strips=[]), animation_data=None,
                   render=NS(frame_map_old=100, frame_map_new=100), unit_settings=NS(system="METRIC", scale_length=1.))
        bpy = NS(context=NS(mode="OBJECT"), data=NS(objects=scene.objects))
        api._scope(bpy, scene, layer, rig, mesh)
        for obj, name, value in ((scene.sequence_editor, "strips", [1]), (empty, "children", [make()]),
                                 (mesh.data, "users", 2), (empty, "parent_type", "BONE"), (rig, "constraints", [1])):
            with patch.object(obj, name, value), self.assertRaises(QueryError):
                api._scope(bpy, scene, layer, rig, mesh)


class LeafAxesTests(unittest.TestCase):
    def setUp(self):
        class World:
            def __matmul__(self, p):
                return (-p[1], 2*p[0], p[2])

            def __iter__(self):
                return iter(((0, -1, 0), (2, 0, 0), (0, 0, 1)))

        self.root = NS(name="Root", parent=None, head_local=(0., 0., 0.), tail_local=(.5, 0., 0.))
        self.rig = NS(data=NS(bones=[self.root], is_editmode=False), matrix_world=World())
        self.meta = handoff()["meta"]

    def test_public_plan_in_world_metres(self):
        params = request()
        render = NS(fps=24, fps_base=1., frame_map_old=1, frame_map_new=1)
        scene = NS(unit_settings=NS(scale_length=.01), render=render)
        with (patch.object(api, "_host", return_value=(host()[0], scene, None)),
              patch.object(api, "_objects", return_value=(self.rig, None)),
              patch.object(api, "_scope"), patch.object(api, "_files", return_value="f"),
              patch.object(api, "action_plan", return_value={}), patch.object(api, "_guard", return_value="g")):
            before = deepcopy((self.rig.data, scene, params))
            result = bt.plan_clip_conform(**params)
            self.assertEqual((self.rig.data, scene, params), before)
            self.root.tail_local = (-1.25, 0., 0.)
            before = deepcopy((self.rig.data, scene, params))
            error = bt.plan_clip_conform(**params)["error"]
            self.assertEqual((self.rig.data, scene, params), before)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        leaf = result["data"]["leaf"]
        self.assertEqual(leaf["leaf_count"], 1)
        self.assertAlmostEqual(leaf["changes"][0]["local_length"], 1.25)
        axes = leaf["axes"]
        self.assertEqual(axes["tolerance_m"], 2e-5)
        row = axes["bones"]["Root"]
        self.assertEqual(row["angle_rad"], 0.)
        self.assertAlmostEqual(row["tail_error_m"], .015)
        self.assertAlmostEqual(row["projected_error_m"], 0.)
        self.assertEqual(error["code"], "CLIP_RIG")
        self.assertEqual(error["details"], dict(bone="Root", tolerance_m=2e-5, angle_rad=pi,
                                               tail_error_m=.05, projected_error_m=.05))

    def test_oblique_equal_length_and_off_axis_shorter(self):
        for length in (2.5, 1.):
            self.root.tail_local = (.4*length, -.6*length, 0.)
            with self.assertRaises(QueryError) as failure:
                api._rig_check(self.rig, .01, self.meta)
            details = failure.exception.details
            self.assertEqual(failure.exception.code, "CLIP_RIG")
            self.assertEqual(details["bone"], "Root")
            self.assertAlmostEqual(details["angle_rad"], atan2(.6, .8))
            self.assertAlmostEqual(details["tail_error_m"], .01*sqrt((.6*length)**2+(.8*length-2.5)**2))
            self.assertAlmostEqual(details["projected_error_m"], .025*sqrt(.4))

    def test_small_angles_and_independent_maxima(self):
        side = NS(name="Side", parent=None, head_local=(0., 0., 0.))
        self.rig.data.bones.append(side)
        for field in ("heads", "tails", "lengths", "parents"):
            self.meta[field]["Side"] = self.meta[field]["Root"]
        for angle in (1e-10, .00079):
            side.tail_local = (1.25*cos(angle), 0., 2.5*sin(angle))
            axes = api._rig_check(self.rig, .01, self.meta)
            self.assertEqual(set(axes["bones"]), {"Root", "Side"})
            row, maxima = axes["bones"]["Side"], axes["maxima"]
            self.assertAlmostEqual(row["angle_rad"], angle, delta=1e-15)
            self.assertAlmostEqual(row["projected_error_m"], .05*sin(angle/2), delta=1e-15)
            for key in ("angle_rad", "projected_error_m"):
                self.assertEqual(maxima[key], dict(bone="Side", value=row[key]))
            self.assertEqual(maxima["tail_error_m"],
                             dict(bone="Root", value=axes["bones"]["Root"]["tail_error_m"]))
        side.tail_local = (1.25*cos(.00081), 0., 2.5*sin(.00081))
        with self.assertRaises(QueryError) as failure:
            api._rig_check(self.rig, .01, self.meta)
        self.assertEqual(failure.exception.details["bone"], "Side")
        self.assertGreater(failure.exception.details["projected_error_m"], axes["tolerance_m"])

    def test_head_offset_kept_and_corrected_check_uses_actual_endpoint(self):
        self.root.head_local = (0., -.001, 0.)
        self.root.tail_local = (.5, -.001, 0.)
        row = api._rig_check(self.rig, .01, self.meta)["bones"]["Root"]
        self.assertEqual(row["angle_rad"], 0.)
        self.assertAlmostEqual(row["projected_error_m"], 1e-5)
        with self.assertRaises(QueryError) as failure:
            api._rig_check(self.rig, .01, self.meta, corrected=True)
        self.assertGreater(failure.exception.details["tail_error_m"], 2e-5)


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(policy="CONFORM_CLIP", request=request(), guard="original", timing={}, leaf={})
        self.host = host()
        self.enterContext(patch.object(api, "_host", return_value=self.host))
        self.enterContext(patch.object(api, "plan_clip_conform", return_value=lambda: deepcopy(self.plan)))
        self.build = self.enterContext(patch.object(api, "_Transaction"))
        self.tx = self.build.return_value
        self.tx.expected = (24, 1., 100, 100)
        self.enterContext(patch.dict(api._pending, clear=True))

    def test_recompute_and_isolate(self):
        for changes in (dict(guard="stale"), dict(leaf=dict(changes=[]))):
            self.assertEqual(bt.conform_clip(plan=dict(self.plan, **changes))["error"]["code"], "STALE_PLAN")
        for background, path in ((True, "user.blend"), (False, "")):
            self.host[0].app.background, self.host[0].data.filepath = background, path
            self.assertEqual(bt.conform_clip(plan=self.plan)["error"]["code"], "ISOLATED_BACKGROUND_REQUIRED")
        self.build.assert_not_called()

    def test_recovery_after_apply_failure(self):
        self.tx.apply.side_effect = QueryError("TIMEOUT", "expired")
        self.assertEqual(bt.conform_clip(plan=self.plan, keep=True)["error"]["code"], "TIMEOUT")
        self.tx.restore.assert_called_once()
        self.assertFalse(api._pending)

    def test_preview_recovery_and_conflict(self):
        self.assertTrue(bt.conform_clip(plan=self.plan)["data"]["restored"])
        self.tx.restore.assert_called_once()
        self.assertFalse(api._pending)
        token = bt.conform_clip(plan=self.plan, keep=True)["data"]["token"]
        self.tx.restore.side_effect = [QueryError("RESTORE_CONFLICT", "external"), None]
        self.assertEqual(bt.restore_clip(token=token)["error"]["code"], "RESTORE_CONFLICT")
        self.assertIs(api._pending[token], self.tx)
        self.assertTrue(bt.restore_clip(token=token)["data"]["restored"])
        self.assertEqual(bt.restore_clip(token=token)["error"]["code"], "INVALID_TOKEN")
