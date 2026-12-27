"""不依赖 bpy 的烘焙参数、权限、像素及只读约束。"""

from array import array
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _bake as bake, _bake_output as output


class Pixels(list):
    def foreach_get(self, target):
        target[:] = array("f", self)


class BakeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.blockers = set()

    def test_help(self):
        doc = bt.help("plan_bake")
        self.assertTrue(doc["read_only"] and doc["batch"])
        self.assertFalse(doc["writes_files"] or doc["bakes"] or doc["execute"])
        self.assertEqual(doc["max_slots"], 32)

    def reject(self, **args):
        reply = bt.plan_bake(**dict(dict(object_uid=1), **args))
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_identity(self):
        for uid in (0, -1, True, "1", None):
            self.reject(object_uid=uid)

    def test_options(self):
        for args in (dict(uv_layer=""), dict(limit=0), dict(limit=101), dict(inspect_pixels=1), dict(output_dir="")):
            self.reject(**args)

    def test_filenames(self):
        self.reject(filenames=["a.png"])
        for names in ("a.png", [], ["a.png"]*33, ["x/leaf.png"], ["../x.png"], ["#1.png"],
                      ["a\\b.png"], ["a.png."], [" a.png"], ["a:stream.png"], ["a.exr"], [""]):
            self.reject(output_dir=str(self.root), filenames=names)

    def test_batch_preflight(self):
        reply = bt.batch([dict(tool="scene"), dict(tool="plan_bake", args=dict(object_uid=0))])
        self.assertEqual(reply["completed"], 0)
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_names_copy(self):
        names = ["a.png"]
        frozen = output.options("folder", names)
        names.clear()
        self.assertEqual(frozen, ["a.png"])

    def inspect(self, names=None, images=(1,)):
        return output.inspect(str(self.root), names, images, self.blockers)

    def test_internal(self):
        self.assertEqual(output.inspect(None, None, [1], self.blockers)["mode"], "INTERNAL")

    def test_no_reservation(self):
        data = self.inspect(images=(7, 9))
        self.assertEqual([row["file"] for row in data["files"]], ["bake_001.png", "bake_002.png"])
        self.assertEqual(data["permission"], "ALLOWED")
        self.assertFalse(data["reserved"] or self.blockers or list(self.root.iterdir()))

    def test_duplicate(self):
        self.inspect(["a.png", "A.png"], (1, 2))
        self.assertEqual(self.blockers, {"DUPLICATE_OUTPUT"})

    def test_wrong_count(self):
        self.inspect(["a.png"], (1, 2))
        self.assertEqual(self.blockers, {"OUTPUT_COUNT"})

    def test_existing(self):
        dest = self.root/"bake_001.png"
        dest.write_bytes(b"old")
        self.assertEqual(self.inspect()["files"][0]["status"], "OCCUPIED")
        self.assertEqual(dest.read_bytes(), b"old")
        self.assertIn("OUTPUT_OCCUPIED", self.blockers)

    def test_directory_as_file(self):
        (self.root/"bake_001.png").mkdir()
        self.assertEqual(self.inspect()["files"][0]["status"], "UNSAFE")

    def test_missing_directory(self):
        folder = self.root/"new"
        output.inspect(str(folder), None, [1], self.blockers)
        self.assertFalse(folder.exists())
        self.assertEqual(self.blockers, {"UNSAFE_OUTPUT"})

    def test_relative(self):
        output.inspect("relative", None, [1], self.blockers)
        self.assertEqual(self.blockers, {"UNSAFE_OUTPUT"})

    def test_denied(self):
        with patch.object(output, "_permission", return_value="DENIED"):
            self.inspect()
        self.assertEqual(self.blockers, {"OUTPUT_PERMISSION_DENIED"})

    def test_unknown(self):
        with patch.object(output, "_permission", return_value="UNKNOWN"):
            self.inspect()
        self.assertEqual(self.blockers, {"OUTPUT_PERMISSION_UNKNOWN"})

    def test_budget(self):
        image = NS(pixels=Pixels([0, 0, 0, 1]))
        budget = [4]
        self.assertEqual(bake._pixels(image, [1, 1], budget)["status"], "UNIFORM")
        self.assertEqual(bake._pixels(image, [1, 1], budget)["status"], "LIMIT")
        self.assertEqual(budget, [0])

    def test_content(self):
        image = NS(pixels=Pixels([0, 0, 1, 1]*2))
        initial = bake._pixels(image, [2, 1], [8])
        self.assertEqual(initial["status"], "UNIFORM")
        image.pixels[-1] = 0
        after = bake._pixels(image, [2, 1], [8])
        self.assertEqual(after["status"], "VARIED")
        self.assertNotEqual(initial["sha256"], after["sha256"])

    def test_nonfinite(self):
        image = NS(pixels=Pixels([0, float("nan"), 0, 1]))
        self.assertEqual(bake._pixels(image, [1, 1], [4])["status"], "NONFINITE")

    def test_edit_mode(self):
        result = bake._uv(NS(data=NS(is_editmode=True)), None, 5, self.blockers, set())
        self.assertIsNone(result)
        self.assertEqual(self.blockers, {"EDIT_MESH"})

    def test_missing_active_node(self):
        mat = NS(node_tree=NS(nodes=NS(active=None)))
        slot = dict(faces=3)
        self.assertIsNone(bake._slot(slot, mat, self.blockers, set()))
        self.assertEqual(slot["blockers"], ["NO_ACTIVE_IMAGE_NODE"])
