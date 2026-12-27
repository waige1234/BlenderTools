"""合成预检的离线契约、实例前缀、路径占用与文件保留检查。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _compositor_paths as paths
from BlenderTools._compositor_edit import _branches, plan_compositor_edit
from BlenderTools._core import QueryError


class CompositorEditTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root/"isolated"
        self.args = dict(scene_uid=12, tree_uid=34, node="Save", identifier="Item_1", replacement=None,
                         output_dir=str(self.folder))
        self.bpy = NS(data=NS(filepath=""), path=NS(abspath=lambda x: x))
        self.scene = NS(render=NS(image_settings=NS(file_format="PNG"), use_multiview=False,
                                  filepath="//main.png"), frame_current=7)
        self.item = NS(name="Color", override_node_format=False)
        self.node = NS(type="OUTPUT_FILE", directory="//", format=NS(media_type="IMAGE", file_format="PNG"),
                       file_output_items=[self.item])
        self.graph = NS(nodes={(("A",), "Save"): self.node, (("B",), "Save"): self.node})

    def layout(self):
        return paths.layout(self.bpy, self.scene, self.graph, str(self.folder))

    def test_help(self):
        info = bt.help("plan_compositor_edit")
        self.assertTrue(info["read_only"] and info["batch"] and info["execution_creates_directory"])
        self.assertFalse(info["writes_files"] or info["renders"])
        self.assertEqual((info["execute"], info["restore"]), ("model", "restore_model"))

    def test_inputs(self):
        for k, value in (("scene_uid", True), ("tree_uid", 0), ("identifier", ""), ("node", 1),
                         ("output_dir", self.folder), ("path", "A"), ("path", [""]), ("path", ["A"]*9),
                         ("replacement", {}), ("replacement", dict(node="A", identifier=2))):
            reply = bt.plan_compositor_edit(**dict(self.args, **{k: value}))
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT", k)

    def test_copy_args(self):
        source = dict(node="A", identifier="Color")
        plan = plan_compositor_edit(**dict(self.args, replacement=source))
        source.clear()
        self.assertEqual(plan.spec["replacement"]["node"], "A")

    def test_paths(self):
        data = self.layout()
        self.assertFalse(self.folder.exists())
        self.assertEqual(data["filenames"], ["main.png", "branch_001_0007_Color.png", "branch_002_0007_Color.png"])

    def test_prefixes(self):
        group = NS(session_uid=10, users=2)
        self.graph.trees = {p: group for p in [(), ("A",), ("B",), ("A", "Leaf")]}
        rows = _branches(self.graph, ("A", "Leaf"), self.layout())
        self.assertEqual([i["path"] for i in rows], [[], ["A"], ["B"], ["A", "Leaf"]])

    def test_untrusted_paths(self):
        for name in ("relative", self.root/"a"/".."/"new", self.root, self.root/"missing"/"new",
                     self.root/"a##", self.root/"{frame}", self.root/"ends."):
            with self.assertRaises(QueryError, msg=str(name)):
                paths.destination(str(name))

    def test_names(self):
        for name in ("", " bad", "a/", "../escape", "X\\Y", "X:Y", "x#y", "{}", "x\n", "x."):
            self.item.name = name
            with self.assertRaises(QueryError, msg=name):
                self.layout()

    def test_alias(self):
        self.node.file_output_items.append(NS(name="color", override_node_format=False))
        with self.assertRaises(QueryError):
            self.layout()

    def test_original_destination(self):
        self.scene.render.filepath = str(self.folder/"original.png")
        with self.assertRaises(QueryError):
            self.layout()
        self.scene.render.filepath = "//"
        self.node.directory = str(self.folder)
        with self.assertRaises(QueryError):
            self.layout()

    def test_override(self):
        self.item.override_node_format = True
        self.item.format = NS(file_format="JPEG")
        with self.assertRaises(QueryError):
            self.layout()

    def test_multilayer(self):
        self.node.format.media_type = "MULTI_LAYER_IMAGE"
        with self.assertRaises(QueryError):
            self.layout()

    def test_race(self):
        data = self.layout()
        with patch.object(Path, "mkdir", side_effect=FileExistsError()):
            with self.assertRaises(QueryError):
                paths.reserve(data)

    def test_replaced(self):
        data = self.layout()
        stamp = paths.reserve(data)
        self.folder.rename(self.root/"saved")
        self.folder.mkdir()
        with self.assertRaises(QueryError):
            paths.release(data, stamp)
        self.assertTrue(self.folder.exists())

    def test_empty(self):
        data = self.layout()
        stamp = paths.reserve(data)
        paths.release(data, stamp)
        self.assertFalse(self.folder.exists())

    def test_keep(self):
        data = self.layout()
        stamp = paths.reserve(data)
        image = self.folder/"main.png"
        image.write_bytes(b"retained")
        paths.release(data, stamp)
        self.assertEqual(image.read_bytes(), b"retained")

    def test_unknown(self):
        data = self.layout()
        stamp = paths.reserve(data)
        other = self.folder/"unknown"
        other.touch()
        with self.assertRaises(QueryError):
            paths.release(data, stamp)
        self.assertTrue(other.exists())
