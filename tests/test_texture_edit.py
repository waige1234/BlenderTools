"""纹理依赖、颜色配置、源文件指纹和副本保护的离线边界。"""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _material_edit as edit, _textures as tex
from BlenderTools._core import QueryError
from test_material_queries import block, node, output, tree, wire


class Image(NS):
    def keys(self):
        return ()


def image(uid, path):
    rna = NS(properties={"name": NS(enum_items={"sRGB": 1, "Non-Color": 2})})
    return Image(**vars(block(uid)), filepath=str(path), source="FILE", packed_file=None, packed_files=[],
                 has_data=False, type="IMAGE", use_multiview=False, asset_data=None, is_evaluated=False,
                 is_runtime_data=False, is_dirty=False, alpha_mode="STRAIGHT", use_fake_user=False,
                 use_view_as_render=False, use_half_precision=False, use_deinterlace=False,
                 display_aspect=[1, 1], seam_margin=8,
                 colorspace_settings=NS(name="sRGB", is_data=False, bl_rna=rna))


class TextureEdit(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"sample.png"
        self.path.write_bytes(b"source")
        self.a, self.b = image(2, self.path), image(3, self.path)
        self.args = dict(uid=1, slot=0, material_uid=4, node="Image", image_uid=2)
        tex1 = node("Image", "TEX_IMAGE", outputs=["Color"], image=self.a)
        tex2 = node("Unused", "TEX_IMAGE", outputs=["Color"], image=self.a)
        empty = node("Empty", "TEX_IMAGE", image=None)
        out = output()
        self.mat = block(4, node_tree=tree(5, [tex1, tex2, empty, out], [wire(tex1.outputs[0], out.inputs[0])]))
        self.host = NS(data=NS(materials=[self.mat], images=[self.a, self.b]),
                       path=NS(abspath=lambda s, **kw: s))

    def get(self, **args):
        with patch.object(tex, "_host", return_value=(self.host, None, None)):
            reply = bt.texture_dependencies(**args)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, code, fn, *args):
        with self.assertRaises(QueryError) as raised:
            fn(*args)
        self.assertEqual(raised.exception.code, code)

    def test_query_arguments(self):
        for args in ({}, {"material_uid": False}, {"image_uid": -1}, {"image_uid": 2, "expected_space": ""},
                     {"image_uid": 2, "max_depth": 33}, {"image_uid": 2, "target": "invalid"},
                     {"image_uid": 2, "check_files": 1}, {"material_uid": 4, "limit": 101}):
            self.assertEqual(bt.texture_dependencies(**args)["error"]["code"], "INVALID_ARGUMENT")

    def test_planner_arguments(self):
        for k, val in (("image_uid", True), ("replacement_uid", 0), ("slot", -1), ("path", [""]),
                       ("node", None), ("color_space", 0), ("color_space", "x\0y")):
            r = bt.plan_texture_edit(**dict(self.args, **{k: val}))
            self.assertEqual(r["error"]["code"], "INVALID_ARGUMENT")
        plan = edit.plan_texture_edit(**self.args)
        self.assertEqual(plan.spec["replacement_uid"], 2)
        self.assertEqual(bt.model(plan=dict(args=plan.spec))["error"]["code"], "NO_HOST")

    def test_summary_includes_empty_and_counts_once(self):
        row = self.get(material_uid=4, expected_space="Non-Color", limit=1)
        self.assertEqual((row["total"], row["empty"], row["nodes"], row["images"]), (3, 1, 3, 1))
        self.assertEqual((row["next_offset"], row["mismatches"], row["items"][0]["instances"]), (1, 1, 2))
        self.assertEqual(row["items"][0]["image"]["status"], "UNCHECKED")

    def test_combined_filter_and_orphan(self):
        row = self.get(material_uid=4, image_uid=3)
        self.assertEqual((row["image"]["uid"], row["images"], row["total"]), (3, 0, 0))
        row = self.get(image_uid=2, offset=1)
        self.assertEqual(row["items"][0]["node"], "Unused")
        self.assertEqual(row["connections"], {"OUTPUT": 1, "UNUSED": 1})

    def test_real_color_enum(self):
        tex._space(self.a, "Non-Color")
        self.error("COLOR_SPACE", tex._space, self.a, "NonColor")

    def test_cache_does_not_hide_missing_source(self):
        self.a.has_data = True
        self.path.unlink()
        row = self.get(image_uid=2, check_files=True)
        self.assertTrue(row["image"]["has_data"] and row["missing"] == 1)
        self.error("IMAGE_UNAVAILABLE", tex.inspect_image, self.host, self.a)
        self.assertIsNone(tex.inspect_image(self.host, self.a, True)["sha256"])

    def test_cache_residency_excluded(self):
        state = tex.inspect_image(self.host, self.a)
        self.a.has_data = True
        self.assertEqual(state, tex.inspect_image(self.host, self.a))
        self.a.alpha_mode = "NONE"
        self.assertNotEqual(state, tex.inspect_image(self.host, self.a))

    def test_same_size_file_changed(self):
        h = tex.file_hash(self.path)
        self.path.write_bytes(b"change")
        self.assertNotEqual(h, tex.file_hash(self.path))

    def test_read_limits(self):
        with patch.object(tex, "MAX_BYTES", 3):
            self.error("IMAGE_LIMIT", tex.file_hash, self.path)
        self.path.write_bytes(b"")
        self.error("EMPTY_FILE", tex.file_hash, self.path)
        self.path.unlink()
        self.error("IMAGE_ACCESS", tex.file_hash, self.path)

    def test_packed_precedence(self):
        self.a.packed_file = NS(size=3, data=b"abc")
        with patch.object(tex, "file_hash", side_effect=AssertionError):
            self.assertEqual(tex.inspect_image(self.host, self.a)["sha256"], sha256(b"abc").hexdigest())
        self.a.packed_files = [self.a.packed_file]*2
        self.error("UNSAFE_IMAGE", tex.inspect_image, self.host, self.a)

    def test_reject_unsafe_image(self):
        for key, value in (("is_dirty", True), ("source", "TILED"), ("source", "SEQUENCE"),
                           ("source", "MOVIE"), ("source", "GENERATED"), ("use_multiview", True),
                           ("asset_data", True), ("type", "MULTILAYER")):
            with patch.object(self.a, key, value):
                self.error("UNSAFE_IMAGE", tex.inspect_image, self.host, self.a)

    def test_donor_missing_cannot_be_used(self):
        self.path.unlink()
        self.error("IMAGE_UNAVAILABLE", tex.image_state, self.host, dict(image_uid=2, replacement_uid=3))
        self.error("IMAGE_UNAVAILABLE", tex.image_state, self.host, dict(image_uid=2, replacement_uid=2))

    def test_prebind_source_guard(self):
        spec = edit.plan_texture_edit(**self.args).spec
        old = tex.inspect_image(self.host, self.a)
        record = dict(spec=spec, copies=[9], image_copy=3, before=dict(source=old, donor=old))
        with patch.object(edit, "snapshot", return_value="test"), patch.object(edit, "locate", return_value=(self.host,)):
            self.a.users += 1
            edit._guard(record, preparing=True)
            self.a.colorspace_settings.name = "Non-Color"
            with self.assertRaisesRegex(QueryError, "复制期间"):
                edit._guard(record, preparing=True)
