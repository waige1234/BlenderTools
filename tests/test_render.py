"""离线验证渲染只读契约、世界输出、图层归属和静帧复核。"""

from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _render as render
from BlenderTools._shader_graph import Graph
from test_material_queries import block, node, output, tree, wire
from tools.run_image_exchange_test import png
from tools.run_render_test import decode, srgb
from tools.review_phase_six import review


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.bg = node("HDR", "TEX_ENVIRONMENT", outputs=["color"], image=None, projection="EQUIRECTANGULAR")
        self.out = node("Output", "OUTPUT_WORLD", ["surface"], target="ALL", is_active_output=True)
        self.tree = tree(10, [self.out, self.bg], [wire(self.bg.outputs[0], self.out.inputs[0])])
        self.world = block(11, node_tree=self.tree, color=(0, 0, 0))
        self.layer = NS(name="View", world_override=None, use=True, objects=[], layer_collection=None)
        self.scene = block(12, world=self.world, frame_current=4, frame_subframe=.5,
                           render=NS(engine="CYCLES", film_transparent=True), view_layers={"View": self.layer})
        self.other = block(13, world=None, frame_current=1, frame_subframe=0, render=self.scene.render,
                           view_layers={})
        self.host = NS(app=NS(background=True), context=NS(scene=self.scene, view_layer=self.layer),
                       data=NS(scenes=[self.scene, self.other]))
        mock = patch.dict(sys.modules, bpy=self.host)
        mock.start()
        self.addCleanup(mock.stop)

    def test_help(self):
        for name in ("cameras", "lights", "world_environment", "render_settings"):
            doc = bt.help(name)
            self.assertTrue(doc["read_only"] and doc["batch"])
            self.assertFalse(doc["renders"] or doc["writes_files"])

    def test_validation(self):
        for name in ("cameras", "lights", "world_environment", "render_settings"):
            for args in (dict(scene_uid=False), dict(offset=-1), dict(limit=101), dict(limit=True)):
                self.assertEqual(bt.call(name, **args)["error"]["code"], "INVALID_ARGUMENT")

    def test_flags(self):
        for reply in [bt.lights(layer=""), bt.render_settings(check_files=1), bt.render_settings(include_paths=[]),
                      bt.world_environment(check_files=0), bt.world_environment(max_depth=33)]:
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_absent(self):
        self.assertEqual(bt.world_environment(layer="missing")["error"]["code"], "NOT_FOUND")
        self.assertEqual(bt.cameras(scene_uid=100)["error"]["code"], "NOT_FOUND")

    def test_other_scene(self):
        data = bt.world_environment(scene_uid=13)["data"]
        self.assertIsNone(data["layer"])
        self.assertIsNone(data["graph"])
        self.assertFalse(data["items"])
        self.assertIs(self.host.context.scene, self.scene)

    def test_world(self):
        data = bt.world_environment()["data"]
        self.assertEqual(data["graph"]["output"], "Output")
        self.assertEqual(data["items"][1]["connection"], "OUTPUT")
        self.assertIsNone(data["items"][1]["image"])
        self.assertTrue(data["film_transparent"])

    def test_world_page(self):
        data = bt.world_environment(offset=1, limit=1)["data"]
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["items"][0]["type"], "TEX_ENVIRONMENT")
        self.assertIsNone(data["next_offset"])

    def test_override(self):
        self.layer.world_override = block(16, node_tree=None, color=(1, 1, 1))
        data = bt.world_environment(layer="View")["data"]
        self.assertEqual(data["world"]["uid"], 16)
        self.assertEqual(data["scene_world"]["uid"], 11)
        self.assertEqual(data["items"], [])

    def test_target(self):
        self.tree.nodes += [node("Cycles", "OUTPUT_WORLD", ["surface"], target="CYCLES", is_active_output=True)]
        self.assertEqual(bt.world_environment()["data"]["graph"]["output"], "Cycles")
        self.scene.render.engine = "BLENDER_EEVEE"
        self.assertEqual(bt.world_environment()["data"]["graph"]["output"], "Output")

    def test_material_output_unchanged(self):
        self.tree.nodes.append(output())
        self.assertEqual(Graph(self.tree, 8, "CYCLES").output, "ALL")
        self.assertEqual(bt.world_environment()["data"]["graph"]["output"], "Output")

    def test_membership(self):
        def group(uid, children=(), hide=False, exclude=False):
            return NS(children=children, exclude=exclude,
                      collection=NS(hide_render=hide, objects=[block(uid, type="LIGHT")]))
        self.layer.layer_collection = group(1, [group(2, [group(3)], hide=True), group(2), group(4, exclude=True)])
        self.assertEqual(render._render_members(self.layer), {1, 2})
        self.assertIsNone(render._render_members(None))

    def test_headless(self):
        self.assertIsNone(render._camera_view(self.host, True))

    def test_local_camera(self):
        self.host.app.background = False
        view = NS(use_local_camera=True, camera=block(30), region_3d=NS(view_perspective="CAMERA"),
                  lens=50, clip_start=.1, clip_end=20)
        area = NS(type="VIEW_3D", spaces=NS(active=view))
        self.host.context.window = NS(screen=NS(name="Local", areas=[area]))
        self.assertIsNone(render._camera_view(self.host, False))
        data = render._camera_view(self.host, True)["views"][0]
        self.assertTrue(data["local"])
        self.assertEqual(data["camera"]["uid"], 30)

    def test_sampling(self):
        self.scene.render.engine = "BLENDER_WORKBENCH"
        self.assertIsNone(render._sampling(self.scene))
        self.scene.render.engine = "BLENDER_EEVEE"
        self.scene.eevee = NS(taa_render_samples=32, taa_samples=4)
        self.assertEqual(render._sampling(self.scene), {"samples": 32, "preview": 4})

    def test_transfer(self):
        self.assertEqual([srgb(x) for x in (0, .001, .5, 1)], [0, 3, 188, 255])

    def test_decoder_rejects_damage(self):
        raw = png((1, 2, 3))
        size = [int.from_bytes(raw[i:i+4], "big") for i in (16, 20)]
        self.assertEqual(decode(raw, *size), bytes([1, 2, 3])*size[0]*size[1])
        with self.assertRaises(RuntimeError):
            decode(raw[:-1]+bytes([raw[-1] ^ 1]), *size)

    def test_duplicate_folders(self):
        with self.assertRaises(RuntimeError):
            review([Path.cwd()]*8)
