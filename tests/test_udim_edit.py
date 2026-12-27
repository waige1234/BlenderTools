"""UDIM 编号、路径、缺块策略、字节核对和临时目录保护。"""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _material_edit as edit, _udim as udim, _udim_copy as copy
from BlenderTools._core import QueryError
from test_texture_edit import image


def tile(n):
    return NS(number=n, label=str(n), is_generated_tile=False, generated_type="BLANK",
              generated_width=2, generated_height=2, use_generated_float=False, generated_color=[0]*4)


def packed(n, data):
    return NS(tile_number=n, filepath=f"tile.{n}.png", packed_file=NS(size=len(data), data=data))


class UdimTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = image(2, self.root/"tile.<UDIM>.png")
        self.a.source = "TILED"
        self.a.tiles = [tile(1011), tile(1001)]
        self.b = image(3, self.root/"other.png")
        self.host = NS(data=NS(images=[self.a, self.b], filepath=""), path=NS(abspath=lambda s, **kw: s))
        self.args = dict(uid=1, material_uid=4, slot=0, node="Image", image_uid=2, tile=1011)
        self.one = self.root/"tile.1001.png"
        self.one.write_bytes(b"first")
        Path(self.b.filepath).write_bytes(b"other")

    def error(self, code, fn, *args):
        with self.assertRaises(QueryError) as raised:
            fn(*args)
        self.assertEqual(raised.exception.code, code)

    def query(self, **kwargs):
        with patch.object(udim, "_host", return_value=(self.host, None, None)):
            r = bt.udim_tiles(image_uid=2, **kwargs)
        self.assertTrue(r["ok"], r)
        return r["data"]

    def test_validate(self):
        for k, v in (("tile", True), ("tile", 1000), ("tile", 2001), ("replacement_tile", 1.5),
                     ("required_tiles", [1001, 1001]), ("required_tiles", "1001"),
                     ("required_tiles", [False]), ("replacement_uid", False), ("path", ["a"]*9)):
            r = bt.plan_udim_edit(**dict(self.args, **{k: v}))
            self.assertEqual(r["error"]["code"], "INVALID_ARGUMENT")
        for kw in (dict(check_files=1), dict(limit=101), dict(required_tiles=[-1])):
            self.assertEqual(bt.udim_tiles(image_uid=2, **kw)["error"]["code"], "INVALID_ARGUMENT")

    def test_model_dispatch(self):
        p = edit.plan_udim_edit(**self.args)
        self.assertEqual(p.spec["replacement_tile"], 1011)
        self.assertEqual(p.spec["replacement_uid"], 2)
        self.assertEqual(bt.model(plan={"args": p.spec})["error"]["code"], "NO_HOST")
        self.assertTrue(bt.help("plan_udim_edit")["execution_temp_files"])

    def test_sparse_paging(self):
        r = self.query(check_files=True, limit=1)
        self.assertEqual((r["declared"], r["total"], r["next_offset"]), (2, 2, 1))
        self.assertEqual(r["counts"], {"EXISTS": 1, "MISSING": 1})
        self.assertEqual(self.query()["counts"], {"UNCHECKED": 2})
        r = self.query(check_files=True, required_tiles=[1002], offset=1)
        self.assertEqual([(x["number"], x["u"], x["v"], x["status"]) for x in r["items"]],
                         [(1002, 1, 0, "UNDECLARED"), (1011, 0, 1, "MISSING")])

    def test_packed_by_number(self):
        self.a.packed_files = [packed(1011, b"packed")]
        r = self.query(check_files=True)
        self.assertTrue(r["complete"])
        self.assertEqual(r["counts"], {"EXISTS": 1, "PACKED": 1})
        _, _, hashes = udim.inspect_set(self.host, self.a, 1011)
        self.assertEqual(hashes[1011], sha256(b"packed").hexdigest())
        self.a.packed_files.append(packed(1001, b"internal"))
        _, _, hashes = udim.inspect_set(self.host, self.a, 1001)
        self.assertEqual(hashes[1001], sha256(b"internal").hexdigest())

    def test_ambiguous(self):
        for nums in ((1011, 1011), (1003,)):
            self.a.packed_files = [packed(n, b"p") for n in nums]
            self.assertFalse(self.query()["complete"])
            self.error("UNSAFE_UDIM", udim.inspect_set, self.host, self.a, 1011)

    def test_template(self):
        self.assertEqual(udim.extension("//local.<UDIM>.PNG"), ".png")
        self.a.filepath = str(self.root/"tile.<UVTILE>.png")
        self.assertEqual(self.query()["items"][1]["file"], "tile.u1_v2.png")
        self.a.filepath = str(self.root/"tile.1001.png")
        self.error("UNSAFE_UDIM", udim.inspect_set, self.host, self.a, 1011)

    def test_refuse_other_gaps(self):
        self.error("INCOMPLETE_UDIM", udim.inspect_set, self.host, self.a, 1001, (), True)
        self.error("INCOMPLETE_UDIM", udim.inspect_set, self.host, self.a, 1011, [1002], True)
        self.error("UNDECLARED_TILE", udim.inspect_set, self.host, self.a, 1002)
        self.a.tiles[0].is_generated_tile = True
        self.error("INCOMPLETE_UDIM", udim.inspect_set, self.host, self.a, 1011, (), True)

    def test_allow_repair_only_with_valid_donor(self):
        p = edit.plan_udim_edit(**self.args, replacement_uid=3)
        states = udim.image_state(self.host, p.spec)
        self.assertIsNone(states[2]["sha256"])
        self.assertEqual(states[3]["sha256"], sha256(b"other").hexdigest())
        self.b.alpha_mode = "NONE"
        self.error("IMAGE_SETTINGS", udim.image_state, self.host, p.spec)
        self.error("INCOMPLETE_UDIM", udim.image_state, self.host, edit.plan_udim_edit(**self.args).spec)

    def test_same_image_source(self):
        plan = edit.plan_udim_edit(**self.args, replacement_tile=1001)
        original = udim.image_state(self.host, plan.spec)[2]
        self.assertEqual(original["replacement_sha256"], sha256(b"first").hexdigest())
        self.assertIsNone(original["sha256"])
        plan = edit.plan_udim_edit(**self.args, replacement_tile=1002)
        self.error("UNDECLARED_TILE", udim.image_state, self.host, plan.spec)

    def test_neighbor_fingerprint(self):
        self.a.packed_files = [packed(1011, b"packed")]
        original = udim.inspect_set(self.host, self.a, 1011)[0]
        self.one.write_bytes(b"other")
        now = udim.inspect_set(self.host, self.a, 1011)[0]
        self.assertNotEqual(original["content"], now["content"])
        self.assertEqual(original["sha256"], now["sha256"])

    def test_limits(self):
        with patch.object(udim, "TOTAL_BYTES", 3):
            self.error("IMAGE_LIMIT", udim.inspect_set, self.host, self.a, 1011, (), True)
        with patch.object(udim, "MAX_TILES", 1):
            self.error("IMAGE_LIMIT", udim.inspect_set, self.host, self.a, 1011, (), True)

    def test_stage_cleanup(self):
        with self.assertRaises(KeyboardInterrupt):
            with copy._stage({1001: self.one}, {1001: sha256(b"first").hexdigest()}, ".png") as folder:
                self.assertEqual((folder/"tile.1001.png").read_bytes(), b"first")
                raise KeyboardInterrupt
        self.assertFalse(folder.exists())
        self.assertEqual(self.one.read_bytes(), b"first")

    def test_stage_stale(self):
        with self.assertRaises(QueryError) as err:
            with copy._stage({1001: self.one}, {1001: "changed"}, ".png"):
                self.fail("changed input")
        self.assertEqual(err.exception.code, "STALE_PLAN")

    def test_stage_preserves_external_edits(self):
        test = self.root/"owned"
        test.mkdir()
        with patch.object(copy, "mkdtemp", return_value=str(test)), self.assertRaises(QueryError) as err:
            with copy._stage({1001: self.one, 1011: self.one},
                             {n: sha256(b"first").hexdigest() for n in (1001, 1011)}, ".png") as folder:
                changed = folder/"tile.1001.png"
                changed.write_bytes(b"external")
        self.assertEqual(err.exception.code, "STAGING_CONFLICT")
        self.assertEqual(changed.read_bytes(), b"external")
        self.assertFalse((folder/"tile.1011.png").exists())
