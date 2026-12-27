"""离线检查分页、缓存归属、异常和原生状态，不依赖 bpy。"""

import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _physics as physics, _simulation_caches as caches
from BlenderTools._core import QueryError
from tools.review_phase_seven import review
from tools.run_physics_test import _distance


TOOLS = ("physics", "cloth", "hair", "simulation_caches", "simulation_result")


def block(name, uid):
    return NS(name=name, session_uid=uid, library=None)


class PhysicsTests(unittest.TestCase):
    def test_catalog(self):
        for key in TOOLS:
            info = bt.help(key)
            self.assertTrue(info["read_only"] and info["batch"])
            self.assertFalse(info["bakes"] or info["writes_files"] or info["advances_time"])
            self.assertEqual(info["limit"], [1, 100])

    def test_batch_preflight(self):
        for key in TOOLS:
            for arg, value in (("object_uid", True), ("object_uid", -1), ("limit", 0), ("offset", -1),
                               ("limit", 101), ("limit", 1.0), ("offset", False)):
                args = dict(object_uid=1)
                args[arg] = value
                r = bt.batch([dict(tool="scene"), dict(tool=key, args=args)])
                self.assertEqual((r["phase"], r["completed"], r["failed_index"]), ("preflight", 0, 1))

    def test_result_requires_identity(self):
        for args in ({}, dict(object_uid=None), dict(object_uid=1, particle_system=" ")):
            self.assertEqual(bt.simulation_result(**args)["error"]["code"], "INVALID_ARGUMENT")

    def test_no_operators_or_time_change(self):
        for module in (physics, caches):
            tree = ast.parse(Path(module.__file__).read_text(encoding="utf8"))
            attrs = {x.attr for x in ast.walk(tree) if isinstance(x, ast.Attribute)}
            self.assertFalse(attrs & {"ops", "frame_set", "evaluated_depsgraph_get", "select_set",
                                      "free_bake", "user_clear", "save", "new", "unlink", "remove"})

    def test_status(self):
        cache = NS(is_baked=False, is_frame_skip=False, is_outdated=False, is_baking=False)
        self.assertEqual(caches._flags(cache), "UNBAKED")
        for flag, expected in (("is_baked", "BAKED"), ("is_frame_skip", "SKIPPED"),
                               ("is_outdated", "OUTDATED"), ("is_baking", "BAKING")):
            setattr(cache, flag, True)
            self.assertEqual(caches._flags(cache), expected)
        self.assertTrue(cache.is_baked)

    def test_active_slot_uses_index(self):
        class Slots(list):
            active_index = 1
        same_name = [NS(name="", index=-1), NS(name="", index=-1)]
        owner = {"kind": "CLOTH"}
        rows = list(caches._points(owner, NS(point_caches=Slots(same_name))))
        self.assertEqual([x[-2:] for x in rows], [(0, False), (1, True)])
        self.assertEqual(list(caches._points(owner, None)), [])

    def test_frame_boundary_and_flags(self):
        pc = NS(name="", index=-1, is_baked=True, is_outdated=True, is_baking=False, is_frame_skip=True,
                frame_start=2, frame_end=5, frame_step=1, filepath="//missing", use_disk_cache=True,
                use_external=True, use_library_path=True, info="任意语言")
        for frame, sub, expected in ((1, .5, False), (2, 0, True), (5, 0, True), (5, .1, False)):
            row = caches._describe(NS(frame_current=frame, frame_subframe=sub), {}, pc, 0, True)
            self.assertEqual(row["in_range"], expected)
            self.assertEqual(row["status"], "OUTDATED")
            self.assertTrue(row["is_baked"] and row["is_frame_skip"])
            self.assertFalse(row["playback_verified"])

    def test_node_is_configuration(self):
        entry = NS(node=None, bake_id=15, bake_mode="STILL", bake_target="INHERIT",
                   use_custom_simulation_frame_range=True, use_custom_path=True,
                   frame_start=4, frame_end=10, directory="//example")
        row = caches._describe(None, {}, entry, None, NS(bake_target="DISK"))
        self.assertEqual((row["status"], row["frames"], row["node"]), ("CONFIG_ONLY", [4, 10], None))
        self.assertNotIn("is_baked", row)

    def test_world_filter(self):
        scene = block("A", 9)
        collection = block("B", 14)
        collection.all_objects = [block("shared", 5)]
        scene.rigidbody_world = NS(collection=collection, point_cache=object())
        with patch.object(caches, "_points", return_value=[1]):
            self.assertEqual(list(caches._rows(scene, [], 5)), [1])
            self.assertEqual(list(caches._rows(scene, [], 3)), [])
            self.assertEqual(list(caches._rows(scene, [], None)), [1])

    def test_empty_and_paging(self):
        scene = block("scene", 1)
        scene.objects = []
        scene.frame_current, scene.frame_subframe = 8, .5
        scene.render = NS(fps=30, fps_base=1.25)
        scene.unit_settings = NS(scale_length=1)
        scene.rigidbody_world = None
        with patch.object(physics, "_host", return_value=(None, scene, None)):
            for f in (bt.cloth, bt.hair, bt.simulation_caches):
                self.assertEqual(f()["data"]["total"], 0)
            for uid in (12, 11):
                obj = block("shared", uid)
                obj.type = "CURVES"
                obj.particle_systems = []
                obj.data = block("strands", 19)
                obj.data.__dict__.update(curves=[1], points=[1, 2], surface=None, surface_uv_map="", users=2)
                scene.objects.append(obj)
            page = bt.hair(limit=1)["data"]
            self.assertEqual((page["next_offset"], page["items"][0]["object"]["uid"], page["fps"]), (1, 11, 24))
            self.assertEqual(bt.hair(limit=1, offset=1)["data"]["items"][0]["users"], 2)
            self.assertEqual(bt.hair(object_uid=42)["error"]["code"], "NOT_FOUND")

    def test_missing_hair_settings(self):
        row = physics._hair(block("mesh", 3), NS(name="ps", seed=2, settings=None))
        self.assertEqual(row["kind"], "MISSING_SETTINGS")

    def test_missing_particle_system(self):
        with self.assertRaises(QueryError):
            physics._particles(NS(particle_systems={}), "absent", 0, 10)

    def test_particle_paging(self):
        obj = NS(particle_systems={"p": NS(settings=NS(type="EMITTER"),
                                          particles=[NS(alive_state="ALIVE", location=[2, 4, 8])])})
        result = physics._particles(obj, "p", 0, 1)
        self.assertEqual(result["items"][0]["location"], [2, 4, 8])
        self.assertEqual(physics._particles(obj, "p", 1, 2)["items"], [])

    def test_independent_measurement(self):
        self.assertEqual(_distance([[0, 0, 0]], [[0, 3, 4]]), 5)
        with self.assertRaises(ValueError):
            _distance([[0, 0, 0]], [])

    def test_duplicate_phase_folder(self):
        with self.assertRaisesRegex(RuntimeError, "six distinct batches"):
            review([Path.cwd()]*6)
