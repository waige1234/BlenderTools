"""单帧渲染的离线契约、目录交付和 PNG 完整性。"""

from hashlib import sha256
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

import BlenderTools as bt
from BlenderTools import _still_files as files
from BlenderTools._compositor_paths import identity
from BlenderTools._core import QueryError
from tools.run_image_exchange_test import png


def chunk(kind, data):
    return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))


def image(width, height, stream):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", header)+chunk(b"IDAT", stream[:4])
            +chunk(b"IDAT", stream[4:])+chunk(b"IEND", b""))


class StillTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.final = self.root/"output"
        self.output = dict(directory=str(self.final), parent=identity(self.root), filenames=["main.png"])
        self.raw = png((20, 70, 80))

    def test_help(self):
        info = bt.help("plan_render_still")
        self.assertTrue(info["batch"] and info["automatic_restore"] and info["read_only"])
        self.assertFalse(info["writes_files"] or info["renders"])
        self.assertTrue(bt.help(info["execute"])["renders"])
        self.assertFalse(bt.help(info["restore"])["batch"])

    def test_args(self):
        for uid, path in [(False, "new"), (1, None), (0, "a"), (1, "a\0b")]:
            reply = bt.plan_render_still(scene_uid=uid, output_dir=path)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_plan(self):
        for plan in [None, [], {}, dict(args={"a": 1}), dict(args=dict(scene_uid=1, output_dir="tmp"), x=float("inf"))]:
            self.assertEqual(bt.render_still(plan=plan)["error"]["code"], "INVALID_ARGUMENT")

    def test_batch(self):
        for name in ("render_still", "restore_still"):
            reply = bt.batch([dict(tool=name)])
            self.assertEqual(reply["error"]["code"], "WRITE_IN_BATCH")

    def test_unknown_token(self):
        self.assertEqual(bt.restore_still(token="absent")["error"]["code"], "UNKNOWN_RECOVERY")

    def reserve(self):
        layout, stamp = files.reserve(self.output)
        self.assertFalse(self.final.exists())
        self.assertNotEqual(Path(layout["directory"]), self.final)
        return layout, stamp

    def stage(self):
        layout, stamp = self.reserve()
        Path(layout["main"]).write_bytes(self.raw)
        return layout, stamp

    def test_empty(self):
        layout, stamp = self.reserve()
        self.assertFalse(files.release_empty(layout, stamp))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_partial(self):
        layout, stamp = self.stage()
        self.assertTrue(files.release_empty(layout, stamp))
        self.assertEqual(Path(layout["main"]).read_bytes(), self.raw)

    def test_unknown_file(self):
        layout, stamp = self.stage()
        extra = Path(layout["directory"])/"unknown"
        extra.touch()
        with self.assertRaises(QueryError):
            files.verify(layout, stamp, ["main.png"], [2, 2])
        self.assertTrue(files.release_empty(layout, stamp))
        self.assertTrue(extra.exists())

    def test_missing(self):
        layout, stamp = self.reserve()
        with self.assertRaises(QueryError):
            files.verify(layout, stamp, ["main.png"], [2, 2])

    def test_delivery(self):
        layout, stamp = self.stage()
        rows = files.verify(layout, stamp, ["main.png"], [2, 2])
        new_stamp = files.deliver(self.output, layout, stamp, rows)
        self.assertEqual(rows[0]["sha256"], sha256(self.raw).hexdigest())
        self.assertEqual(rows, files.verify(self.output, new_stamp, ["main.png"], [2, 2]))
        self.assertFalse(Path(layout["directory"]).exists())

    def test_late_occupancy(self):
        layout, stamp = self.stage()
        rows = files.verify(layout, stamp, ["main.png"], [2, 2])
        self.final.mkdir()
        with self.assertRaises(QueryError):
            files.deliver(self.output, layout, stamp, rows)
        self.assertEqual(list(self.final.iterdir()), [])
        self.assertTrue(Path(layout["main"]).is_file())

    def test_move_failure(self):
        layout, stamp = self.stage()
        rows = files.verify(layout, stamp, ["main.png"], [2, 2])
        with patch.object(os, "rename" if os.name == "nt" else "link", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                files.deliver(self.output, layout, stamp, rows)
        self.assertEqual(Path(layout["main"]).read_bytes(), self.raw)

    def test_replaced_staging(self):
        layout, stamp = self.stage()
        path = Path(layout["directory"])
        path.rename(self.root/"saved")
        path.mkdir()
        self.assertTrue(files.release_empty(layout, stamp))
        self.assertTrue(path.is_dir())

    def check_bad(self, data):
        path = self.root/"bad.png"
        path.write_bytes(data)
        with self.assertRaises(QueryError):
            files.inspect_png(path, [2, 2])

    def test_header_size(self):
        self.check_bad(image(1, 1, zlib.compress(bytes(4))))

    def test_truncation_and_crc(self):
        for raw in (self.raw[:12], self.raw[:-4], self.raw[:-1]+b"!", self.raw+b"x"):
            self.check_bad(raw)

    def test_zlib(self):
        for data in (b"bad", zlib.compress(bytes(14))[:-1], zlib.compress(bytes(14))+b"x"):
            self.check_bad(image(2, 2, data))

    def test_decompressed_length(self):
        for size in (13, 15, 2**20):
            self.check_bad(image(2, 2, zlib.compress(bytes(size))))

    def test_filter(self):
        self.check_bad(image(2, 2, zlib.compress(bytes(7)+bytes([5])+bytes(6))))

    def test_chunked_decode(self):
        path = self.root/"large.png"
        data = image(512, 512, zlib.compress(bytes(1537*512)))
        path.write_bytes(data)
        self.assertEqual(files.inspect_png(path, [512, 512])["sha256"], sha256(data).hexdigest())
