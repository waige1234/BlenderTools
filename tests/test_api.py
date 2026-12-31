"""不连接宿主。核对离线发现、预检、逐项回执和时限。"""

import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _core


# CLI 需要冷启动独立解释器。该时限不参与 Blender 内的协作式查询计时。
CLI_TIMEOUT = 60


class ApiTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {"bpy": None})
        modules.start()
        self.addCleanup(modules.stop)

    def test_subtick_deadline_expires_even_at_low_uptime(self):
        with patch.object(_core, "monotonic", return_value=1.0):
            with _core.time_budget(_core._clock.resolution/100):
                with self.assertRaises(_core.QueryError) as error:
                    _core.check_time()
                self.assertEqual(error.exception.code, "TIMEOUT")
                with _core.recovery_scope():
                    _core.check_time()
            _core.check_time()

    def test_help_matches_shortcuts_without_host(self):
        rows = bt.catalog()
        self.assertEqual({r["name"] for r in rows},
                         {"compatibility", "quality_regression", "animation_check", "rig_check", "asset_check", "start_task", "task_status", "advance_task", "cancel_task", "task_result", "release_task",
                          "scene", "objects", "mesh", "topology", "uv", "modifiers", "plan_move",
                          "plan_bevel", "plan_boolean", "plan_single_user", "plan_weld",
                          "uv_islands", "uv_overlaps", "uv_self_overlaps", "atlas_edges", "atlas_mipmaps", "atlas_spacing", "atlas_projection", "delivery_check", "plan_uv_transform", "plan_uv_pack", "curve", "curve_points", "plan_curve_edit",
                          "sculpt", "plan_sculpt_edit", "model", "restore_model",
                          "armature", "bone_collections", "pose_bones", "constraints",
                          "bindings", "weight_groups", "weights", "plan_weight_edit",
                          "shape_keys", "shape_drivers", "plan_shape_edit", "pose_dependencies", "plan_pose_edit",
                          "constraint_dependencies", "plan_constraint_edit", "actions", "animation",
                          "action_slots", "action_bindings", "fcurves", "keyframes", "nla_tracks", "nla_strips",
                          "plan_keyframe_edit", "nla_time", "nla_contributions", "plan_nla_edit",
                          "plan_retarget", "retarget_motion", "plan_retarget_transfer", "plan_support_edit",
                          "plan_adaptive_support", "plan_support_ik", "plan_export", "exchange_formats",
                          "material_dependencies", "plan_animation_export",
                          "material_slots", "material_users", "shader_instances", "shader_nodes", "shader_sockets", "plan_material_edit",
                          "texture_dependencies", "plan_texture_edit", "udim_tiles", "plan_udim_edit",
                          "geometry_nodes", "geometry_inputs", "geometry_instances", "geometry_attributes",
                          "geometry_result", "plan_geometry_input_edit", "plan_compositor_edit",
                          "cache_manifest", "cache_slots_manifest", "cache_package", "plan_cache_playback", "plan_cache_repair", "repair_cache_copy",
                          "restore_cache_copy", "plan_cache_impact", "plan_cache_invalidation",
                          "physics", "cloth", "hair", "simulation_caches", "simulation_result",
                          "plan_bake_execution", "bake", "finish_bake", "restore_bake", "resume_bake",
                          "plan_bake", "viewports", "plan_viewport", "apply_viewport", "restore_viewport",
                          "plan_render_sequence", "render_sequence", "restore_sequence",
                          "plan_render_still", "render_still", "restore_still",
                          "cameras", "lights", "world_environment", "render_settings",
                          "compositor", "compositor_nodes", "compositor_sockets", "compositor_outputs",
                          "plan_clip_exchange", "export_clips", "restore_exchange",
                          "plan_clip_conform", "conform_clip", "restore_clip"})
        for row in rows:
            tool = row["name"]
            doc = bt.help(tool)
            self.assertEqual(row["signature"], tool + str(inspect.signature(getattr(bt, tool))))
            self.assertEqual(row["signature"], doc["signature"])
            self.assertEqual(doc["read_only"], tool not in (
                "start_task", "advance_task", "cancel_task", "release_task",
                "model", "restore_model", "export_clips", "restore_exchange", "conform_clip", "restore_clip",
                "repair_cache_copy", "restore_cache_copy", "bake", "finish_bake", "restore_bake", "resume_bake",
                "apply_viewport", "restore_viewport", "render_still", "restore_still", "render_sequence", "restore_sequence"))
            self.assertEqual(doc["batch"], doc["read_only"])
            self.assertTrue(set(doc["default_fields"]) <= set(doc["fields"]))
            self.assertTrue(doc["description"])
            if tool == "atlas_spacing":
                self.assertTrue(bt.call(tool, **doc["example"]["args"])["ok"])
            elif doc["read_only"]:
                expected = "INVALID_ARGUMENT" if tool in (
                    "cache_package", "plan_cache_playback", "plan_cache_repair", "atlas_edges", "atlas_mipmaps") else "NO_HOST"
                self.assertEqual(bt.call(tool, **doc["example"]["args"])["error"]["code"], expected)
            json.dumps(doc, allow_nan=False)
        self.assertEqual(bt.catalog("absent123"), [])
        self.assertIn("mesh", [r["name"] for r in bt.catalog("MeSH")])
        bt.help("mesh")["example"]["args"]["fields"].clear()
        self.assertTrue(bt.help("mesh")["example"]["args"]["fields"])

    def test_offline_command(self):
        def invoke(*args):
            p = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "BlenderTools", *args],
                               cwd=Path(__file__).resolve().parents[1], capture_output=True,
                               encoding="utf-8", timeout=CLI_TIMEOUT)
            self.assertFalse(p.stderr)
            return p.returncode, json.loads(p.stdout)
        self.assertEqual(invoke(), (0, bt.catalog()))
        self.assertEqual(invoke("catalog", "scene"), (0, bt.catalog("scene")))
        self.assertEqual(invoke("help", "mesh"), (0, bt.help("mesh")))
        self.assertEqual(invoke("help", "sculpt"), (0, bt.help("sculpt")))
        self.assertEqual(invoke("help", "_read")[0], 2)

    def test_uv_island_arguments(self):
        for kw in ({"tile_offset": False}, {"tile_offset": -1}, {"offset": 0.5},
                   {"limit": 101}, {"source": "EDIT_MESH"}, {"layer": ""},
                   {"epsilon": float("inf")}, {"fields": ["id"]}):
            with self.subTest(kw=kw):
                self.assertEqual(bt.uv_islands(**kw)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.help("uv_islands")["sources"], bt.help("uv")["sources"])
        self.assertEqual(bt.uv_islands(tile_offset=1, fields=["tiles"])["error"]["code"], "NO_HOST")

    def test_uv_transform_requires_scoped_valid_input(self):
        args = dict(uid=1, layer="UV", islands=[0])
        for kw in ({"uid": False}, {"layer": None}, {"layer": " "}, {"islands": None},
                   {"islands": []}, {"islands": [1, 1]}, {"islands": [True]}, {"islands": [-1]},
                   {"islands": list(range(101))}, {"islands": [1.0]}, {"scale": [0, 1]},
                   {"scale": [1, -1]}, {"scale": 1}, {"translate": [False, 1]},
                   {"rotation": float("nan")}, {"rotation": 10**400}, {"pivot": [0, 1, 2]},
                   {"pivot": [1, float("inf")]}, {"epsilon": -1}, {"limit": 0},
                   {"source": "EDIT"}, {"ignore_pins": True}):
            with self.subTest(kw=kw):
                self.assertEqual(bt.plan_uv_transform(**{**args, **kw})["error"]["code"],
                                 "INVALID_ARGUMENT")
        with patch.object(bt, "_read") as read:
            steps = [{"tool": "uv_islands"}, {"tool": "plan_uv_transform", "args": {"uid": 1}}]
            self.assertEqual(bt.batch(steps)["phase"], "preflight")
            read.assert_not_called()

    def test_uv_plan_frozen_and_json_roundtrip(self):
        args = dict(uid=1, layer="UV", islands=[2, 0], translate=[-0.5, 0])
        op = bt._prepare("plan_uv_transform", args)
        args["translate"].clear()
        args["islands"].clear()
        self.assertEqual(op.spec["islands"], [0, 2])
        self.assertEqual(op.spec["translate"], [-0.5, 0])
        plan = json.loads(json.dumps({"args": op.spec}))
        self.assertEqual(bt.model(plan=plan)["error"]["code"], "NO_HOST")
        self.assertEqual(bt.batch([{"tool": "model", "args": {"plan": plan}}])["error"]["code"],
                         "WRITE_IN_BATCH")

    def test_help_on_legacy_stdout(self):
        p = subprocess.run([sys.executable, "-B", "-m", "BlenderTools", "help", "mesh"],
                           cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=CLI_TIMEOUT,
                           env={**os.environ, "PYTHONIOENCODING": "cp1252"}, check=True)
        self.assertEqual(json.loads(p.stdout), bt.help("mesh"))

    def test_only_registered_tools(self):
        for name in ("", "objects()", "help", "batch", "_read", "__dict__", None, []):
            for fn in (bt.call, bt.help):
                self.assertEqual(fn(name)["error"]["code"], "UNKNOWN_TOOL")
        self.assertEqual(bt.catalog(1)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.scene(), bt.call("scene"))
        self.assertEqual(bt.objects(bad=1)["error"]["code"], "INVALID_ARGUMENT")

    def test_preflight_rejects_bad_values_without_bpy(self):
        for tool, args in (
            ("mesh", {"uid": False}), ("mesh", {"uid": 0}), ("mesh", {"name": ""}),
            ("objects", {"scope": "BAD"}), ("objects", {"type": "BAD"}),
            ("objects", {"visible": 1}), ("objects", {"selected": "false"}),
            ("objects", {"collection": []}), ("objects", {"offset": -1}),
            ("objects", {"offset": True}), ("objects", {"limit": 1.5}),
            ("scene", {"limit": True}), ("scene", {"limit": 0}), ("scene", {"limit": 101}),
            ("scene", {"fields": "mode"}), ("scene", {"fields": []}),
            ("scene", {"fields": ["mode", "mode"]}), ("mesh", {"fields": ["unknown"]}),
            ("mesh", {"fields": [{}]}),
        ):
            with self.subTest(tool=tool, args=args):
                self.assertEqual(bt.call(tool, **args)["error"]["code"], "INVALID_ARGUMENT")

    def test_batch_structure_and_no_partial_read_on_preflight_failure(self):
        for steps in (None, {}, [], [{"tool": "mesh"}] * 33):
            self.assertEqual(bt.batch(steps)["error"]["code"], "INVALID_BATCH")
        for bad in (None, {}, {"tool": "other"}, {"tool": "scene", "unknown": 1},
                    {"tool": "mesh", "args": []}, {"tool": "mesh", "args": {0: 1}},
                    {"tool": "objects", "args": {"limit": 0}},
                    {"tool": "scene", "args": {"timeout": 10}}):
            with self.subTest(step=bad), patch.object(bt, "_read") as read:
                r = bt.batch([{"tool": "scene"}, bad, {"tool": "mesh"}])
                read.assert_not_called()
                self.assertFalse(r["ok"])
                self.assertFalse(r["atomic"])
                self.assertEqual((r["requested"], r["completed"], r["failed_index"]), (3, 0, 1))
                self.assertEqual(r["phase"], "preflight")
                self.assertEqual([v["status"] for v in r["results"]], ["skipped", "error", "skipped"])

    def test_batch_stops_on_host_failure(self):
        with patch.dict(bt.QUERIES, {"scene": lambda: lambda: {"x": 0}}):
            r = bt.batch([{"tool": "scene"}, {"tool": "objects"}, {"tool": "scene"}])
            self.assertEqual((r["phase"], r["completed"], r["failed_index"]), ("read", 1, 1))
            self.assertEqual([v["status"] for v in r["results"]], ["ok", "error", "skipped"])
            self.assertEqual(r["results"][0]["data"], {"x": 0})
            self.assertEqual(r["results"][1]["error"]["code"], "NO_HOST")

    def test_timeouts_and_budget_release(self):
        for bad in (True, 0, -1, 3601, None, float("nan"), float("inf"), "5"):
            self.assertEqual(bt.scene(timeout=bad)["error"]["code"], "INVALID_ARGUMENT")
            self.assertEqual(bt.batch([{"tool": "scene"}], timeout=bad)["completed"], 0)
        now = [0.0]
        def slow():
            now[0] += 0.6
            return {}
        with patch.object(_core, "monotonic", side_effect=lambda: now[0]), \
                patch.dict(bt.QUERIES, {"scene": lambda: slow}):
            r = bt.batch([{"tool": "scene"}] * 3, timeout=1)
            self.assertEqual(r["error"]["code"], "TIMEOUT")
            self.assertEqual(r["completed"], 1)
            self.assertEqual(r["results"][-1]["status"], "skipped")
            self.assertEqual(bt.scene(timeout=0.5)["error"]["code"], "TIMEOUT")
            self.assertTrue(bt.scene(timeout=1)["ok"])

    def test_worker_cannot_read_bpy(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(bt.scene).result(timeout=5)
        self.assertEqual(result["error"]["code"], "WRONG_THREAD")

    def test_unsafe_results_and_exception_text_do_not_escape(self):
        def broken():
            raise RuntimeError("secret_path")
        for read, expected in ((broken, "HOST_ERROR"), (lambda: {"x": object()}, "INVALID_RESULT"),
                               (lambda: {"x": "\udcff"}, "INVALID_RESULT"),
                               (lambda: {"x": float("nan")}, "INVALID_RESULT")):
            with patch.dict(bt.QUERIES, {"scene": lambda: read}):
                r = bt.scene()
                self.assertEqual(r["error"]["code"], expected)
                self.assertNotIn("secret_path", json.dumps(r, allow_nan=False))


if __name__ == "__main__":
    unittest.main()
