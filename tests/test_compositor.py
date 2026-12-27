"""合成树的实例级分支、路径保护和离线预检。"""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._compositor import layer_source
from BlenderTools._compositor_outputs import _item_name, _path
from test_material_queries import block, node, tree, wire


class CompositorTests(unittest.TestCase):
    def setUp(self):
        self.a = node("A", "RGB", outputs=["image"])
        self.b = node("B", "RGB", outputs=["image"])
        self.out = node("Result", "GROUP_OUTPUT", ["first", "second"], is_active_output=True)
        self.file = node("Save", "OUTPUT_FILE", ["raw"])
        self.file.directory = "//images/"
        self.file.file_name = "f####_"
        self.file.format = NS(media_type="IMAGE", file_format="PNG", color_mode="RGB", color_depth="8")
        self.file.save_as_render = True
        self.file.file_output_items = [NS(name="Raw", override_node_format=False)]
        self.tree = tree(9, [self.a, self.b, self.out, self.file], [
            wire(self.a.outputs[0], self.out.inputs[0]), wire(self.b.outputs[0], self.out.inputs[1]),
            wire(self.b.outputs[0], self.file.inputs[0])])
        self.tree.bl_idname = "CompositorNodeTree"
        render = NS(use_compositing=True, use_sequencer=False, use_single_layer=False, filepath="//out.png",
                    file_extension=".png", use_file_extension=True, use_multiview=False, image_settings=self.file.format,
                    engine="CYCLES", compositor_device="CPU", compositor_precision="AUTO",
                    resolution_x=32, resolution_y=16, resolution_percentage=100,
                    frame_path=Mock(return_value="frame.png"))
        self.scene = block(1, compositing_node_group=self.tree, frame_current=12, frame_subframe=0., render=render,
                           sequence_editor=None, view_layers=[], view_settings=NS(view_transform="Standard"))
        self.host = NS(data=NS(scenes=[self.scene], filepath=""), path=NS(abspath=Mock(side_effect=lambda p, **kw: p)),
                       context=NS(scene=self.scene, view_layer=NS(name="Blue")))
        mocked = patch.dict(sys.modules, bpy=self.host)
        mocked.start()
        self.addCleanup(mocked.stop)

    def get(self, name="compositor_outputs", **kw):
        result = bt.call(name, **kw)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_sequencer(self):
        self.scene.render.use_sequencer = True
        self.scene.sequence_editor = NS(strips_all=[])
        self.assertTrue(self.get()["has_editor"])
        self.assertNotIn("CHECK_SEQUENCER", self.get()["risks"])
        self.scene.sequence_editor.strips_all.append(object())
        self.assertIn("CHECK_SEQUENCER", self.get()["risks"])
        self.scene.render.use_sequencer = False
        self.assertNotIn("CHECK_SEQUENCER", self.get()["risks"])

    def test_help(self):
        for name in ("compositor", "compositor_nodes", "compositor_sockets", "compositor_outputs"):
            doc = bt.help(name)
            self.assertTrue(doc["batch"] and doc["read_only"])
            self.assertFalse(doc["writes_files"] or doc["renders"])

    def test_preflight(self):
        for tool, kw in (("compositor", dict(scene_uid=True)), ("compositor_nodes", dict(group_uid=-1)),
                         ("compositor", dict(max_depth=33)), ("compositor_nodes", dict(check_files=1)),
                         ("compositor_outputs", dict(include_paths=1)), ("compositor_outputs", dict(limit=101)),
                         ("compositor_sockets", dict(node="A", path=["B"], max_depth=0)),
                         ("compositor_sockets", dict(node="A", identifier=""))):
            reply = bt.batch([dict(tool="compositor"), dict(tool=tool, args=kw)])
            self.assertEqual((reply["phase"], reply["completed"]), ("preflight", 0))

    def test_empty(self):
        self.scene.compositing_node_group = None
        self.assertIn("NO_COMPOSITOR", self.get("compositor")["graph"]["warnings"])
        self.assertEqual(self.get()["total"], 0)
        self.assertIsNone(self.scene.compositing_node_group)

    def test_scene_lookup(self):
        self.assertEqual(bt.compositor(scene_uid=2)["error"]["code"], "NOT_FOUND")
        peer = block(2, compositing_node_group=self.tree, view_layers=[], frame_current=5, frame_subframe=.5,
                     render=self.scene.render, sequence_editor=None, view_settings=self.scene.view_settings)
        self.host.data.scenes.append(peer)
        other = self.get("compositor", scene_uid=2)
        self.assertEqual((other["active_layer"], other["current"], other["scene_users"]), (None, False, 2))
        self.assertIs(self.host.context.scene, self.scene)

    def test_routes(self):
        a, b = self.get("compositor_nodes", node_type="RGB")["items"]
        self.assertEqual((a["connection"], a["file_connection"]), ("OUTPUT", "UNUSED"))
        self.assertEqual((b["connection"], b["file_connection"]), ("UNUSED", "OUTPUT"))
        outputs = self.get()
        self.assertIn("MULTIPLE_IMAGE_OUTPUTS", outputs["risks"])
        self.assertEqual([r["primary"] for r in outputs["items"]], [True, False, False])

    def test_first_image(self):
        self.out.inputs[0].type = "VALUE"
        self.assertTrue(self.get()["items"][1]["primary"])
        self.out.inputs[1].type = "VALUE"
        self.assertIn("NO_IMAGE_OUTPUT", self.get()["graph"]["warnings"])

    def test_muted_link(self):
        self.tree.links[0].is_muted = True
        self.assertIn("UNLINKED_RESULT", self.get()["risks"])
        self.assertFalse(self.get()["items"][0]["candidate"])
        row, = self.get("compositor_sockets", node="Result", identifier="first")["items"]
        self.assertEqual((row["state"], row["peer"]["node"]), ("MUTED", "A"))

    def test_nested_muted_file(self):
        self.tree.nodes.remove(self.file)
        self.tree.links.pop()
        local = node("Source", "RGB", outputs=["out"])
        group = node("Child", "GROUP", node_tree=tree(5, [local, self.file],
                     [wire(local.outputs[0], self.file.inputs[0])]))
        self.tree.nodes.append(group)
        self.assertEqual(self.get()["file_candidates"], 1)
        group.mute = True
        self.assertEqual(self.get()["file_candidates"], 0)

    def test_disabled(self):
        self.scene.render.use_compositing = False
        self.assertFalse(any(r["candidate"] for r in self.get()["items"]))
        self.assertEqual(self.get("compositor_nodes")["items"][0]["connection"], "OUTPUT")

    def test_source(self):
        self.assertEqual(layer_source(NS(scene=None))["status"], "MISSING_SCENE")
        source = NS(scene=block(17, view_layers={}), layer="gone")
        self.assertEqual(layer_source(source)["status"], "MISSING_LAYER")
        source.scene.view_layers["gone"] = NS(use=False)
        self.assertEqual(layer_source(source)["status"], "DISABLED")

    def test_relative(self):
        row = self.get(check_files=True, include_paths=True)
        self.assertEqual(row["items"][-1]["destination"]["status"], "UNSAVED_RELATIVE")
        self.assertEqual(row["unresolved"], 1)
        self.host.path.abspath.assert_not_called()
        self.scene.render.frame_path.assert_not_called()

    def test_templates(self):
        for base in ("frame_{scene_name}", "a##b##", "sub/dir", "<UDIM>"):
            self.assertIsNone(_item_name(base, "raw", "PNG", False, 1))
        self.assertEqual(_item_name("f####_", "raw", "PNG", False, 7), "f0007_raw.png")
        self.assertEqual(_item_name("f", "raw", "PNG", False, 7), "fraw.png")

    def test_collision_before_paging(self):
        self.file.directory = os.getcwd()
        self.scene.render.filepath = os.path.join(self.file.directory, "f0012_Raw.png")
        r = self.get(limit=1)
        self.assertTrue(r["render"]["collision"])
        self.assertEqual((r["collisions"], r["next_offset"]), (1, 1))
        self.assertIsNone(r["render"]["still"]["path"])
        self.assertIsNone(self.get(offset=2)["items"][0]["directory"])

    def test_multilayer(self):
        self.file.directory = os.getcwd()
        self.file.format.media_type = "MULTI_LAYER_IMAGE"
        self.file.format.file_format = "OPEN_EXR_MULTILAYER"
        self.file.inputs.append(node("more", "OUTPUT_FILE", ["B"]).inputs[0])
        self.file.file_output_items.append(NS(name="B", override_node_format=False))
        self.tree.links.append(wire(self.a.outputs[0], self.file.inputs[1]))
        report = self.get()
        self.assertEqual((report["file_candidates"], report["collisions"]), (2, 0))
        self.assertEqual({i["destination"]["file"] for i in report["items"][2:]}, {"f0012_.exr"})

    def test_override(self):
        item = self.file.file_output_items[0]
        item.override_node_format = True
        item.format = NS(file_format="JPEG", color_mode="RGB", color_depth="8")
        item.save_as_render = False
        row = self.get()["items"][-1]
        self.assertEqual((row["format"], row["save_as_render"]), ("JPEG", False))

    def test_no_creation(self):
        with TemporaryDirectory() as folder:
            p = Path(folder)/"missing"/"file.png"
            info, _ = _path(self.host, self.scene, str(p), True, True)
            self.assertEqual(info["status"], "MISSING")
            self.assertFalse(p.parent.exists())
