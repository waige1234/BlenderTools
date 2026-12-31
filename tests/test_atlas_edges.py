"""图集实际掩码、边缘供体及 PNG 复读。所有输入均为临时合成数据。"""

from array import array
import base64
from pathlib import Path
import random
import struct
from tempfile import TemporaryDirectory
import unittest
import zlib

import BlenderTools as bt
from BlenderTools._atlas_margin import donors, inspect_stage, pad_atlas
from BlenderTools._core import QueryError


def png(width, height, rgb):
    """从左下起的 RGB8 样例，输出无滤波 PNG。"""
    def chunk(kind, body):
        return (struct.pack(">I", len(body))+kind+body+
                struct.pack(">I", zlib.crc32(kind+body)))

    rows = b"".join(b"\0"+rgb[y*width*3:(y+1)*width*3] for y in reversed(range(height)))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))+chunk(b"IEND", b""))


class Pixels(unittest.TestCase):
    def test_against_square_neighborhoods(self):
        rng = random.Random(51)
        for width, height, radius in [(13, 8, 1), (21, 18, 2), (22, 25, 4)]:
            for _ in range(80):
                owners = bytearray(width*height)
                seeds = rng.sample([(x, y) for y in range(radius, height-radius)
                                    for x in range(radius, width-radius)], 4)
                allowed = [set() for _ in owners]
                for i, (x, y) in enumerate(seeds):
                    owners[x+width*y] = i % 2+1
                    for dy in range(-radius, radius+1):
                        for dx in range(-radius, radius+1):
                            allowed[x+dx+width*(y+dy)].add(i % 2+1)
                if any(len(m) > 1 for m in allowed):
                    with self.assertRaises(QueryError) as exc:
                        donors(owners, width, height, radius)
                    self.assertEqual(exc.exception.code, "ATLAS_MARGIN_COLLISION")
                else:
                    raster = donors(owners, width, height, radius)
                    self.assertEqual([set() if v == -1 else {owners[v]} for v in raster], allowed)
                    for i, v in enumerate(raster):
                        if v != -1:
                            self.assertLessEqual(max(abs(i % width-v % width), abs(i//width-v//width)), radius)

    def test_border_and_collision_do_not_write(self):
        for x, code in ((0, "ATLAS_MARGIN_BORDER"), (3, "ATLAS_MARGIN_COLLISION")):
            owners = bytearray(40)
            owners[16+x] = 1
            owners[20] = 2
            result = array("f", range(160))
            before = result[:]
            with self.assertRaises(QueryError) as exc:
                pad_atlas(result, owners, 8, 5, 1)
            self.assertEqual(exc.exception.code, code)
            self.assertEqual(result, before)

    def test_zero_radius_and_deterministic_tie(self):
        owners = bytearray(45)
        owners[19] = owners[21] = 1
        owners[25] = 2
        self.assertEqual(donors(owners, 9, 5, 0)[20], -1)
        self.assertEqual(donors(owners, 9, 5, 1)[20], 19)


class EdgeReports(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.image = Path(folder.name).resolve()/"atlas.png"
        self.owners = bytearray(48)
        self.owners[17], self.owners[29] = 1, 2
        pixels = array("f", [0., 0., 0., 1.])*48
        pixels[17*4], pixels[29*4+1] = 1., 1.
        result = pad_atlas(pixels, self.owners, 8, 6, 1)
        self.assertEqual((result["padded_pixels"], result["remaining"]), (16, 30))
        self.assertEqual(self.owners.count(0), 46)
        self.colors = bytearray(round(v*255) for i, v in enumerate(pixels) if i%4 != 3)
        self.write()
        data = inspect_stage(self.image, self.owners, None, 8, 6, 1)
        self.args = dict(path=str(self.image), profile=data["profile"])

    def write(self):
        self.image.write_bytes(png(8, 6, self.colors))

    def test_offline_pass_and_batch(self):
        report = bt.atlas_edges(**self.args)
        self.assertTrue(report["ok"])
        self.assertEqual(report["data"]["checked_pixels"], 16)
        self.assertEqual(report["data"]["status"], "PASS")
        self.assertEqual(bt.batch([dict(tool="atlas_edges", args=self.args)])["results"][0]["data"],
                         report["data"])
        help_info = bt.help("atlas_edges")
        self.assertTrue(help_info["offline"] and help_info["read_only"] and not help_info["writes_files"])

    def test_positive_detection_limit_and_tolerance(self):
        for i in (8, 9):
            self.colors[3*i] = 250
        self.write()
        report = bt.atlas_edges(**self.args, limit=1)["data"]
        self.assertEqual((report["status"], report["contaminated_pixels"], report["max_error"]), ("FAIL", 2, 5))
        self.assertEqual(report["items"][0]["pixel"], [0, 1])
        self.assertEqual(report["items"][0]["donor"], [1, 2])
        self.assertTrue(report["truncated"] and report["file_changed"] and not report["core_changed"])
        self.assertEqual(bt.atlas_edges(**self.args, tolerance=5)["data"]["status"], "PASS")
        with self.assertRaises(QueryError) as ex:
            inspect_stage(self.image, self.owners, None, 8, 6, 1)
        self.assertEqual(ex.exception.code, "ATLAS_EDGE_CONTAMINATION")

    def test_repainted_core_is_a_separate_failure(self):
        self.colors[17*3] = 8
        self.write()
        report = bt.atlas_edges(**self.args, tolerance=255)["data"]
        self.assertTrue(report["core_changed"])
        self.assertEqual((report["status"], report["contaminated_pixels"]), ("FAIL", 0))

    def test_untouched_background_is_out_of_scope(self):
        self.colors[0] = 111
        self.write()
        report = bt.atlas_edges(**self.args)["data"]
        self.assertEqual(report["status"], "PASS")
        self.assertTrue(report["file_changed"])

    def test_invalid_profile_and_bounded_decode(self):
        profile = self.args["profile"]
        packed = base64.b64encode(zlib.compress(bytes(1000000))).decode("ascii")
        for invalid in (dict(size=[8, 5]), dict(size=[8, True]), dict(margin_px=0), dict(version=True),
                        dict(coverage=packed), dict(coverage_sha256="0"*64), dict(coverage="!")):
            self.assertFalse(bt.atlas_edges(path=str(self.image), profile={**profile, **invalid})["ok"])
        for invalid in (dict(tolerance=-1), dict(tolerance=True), dict(limit=0), dict(path="relative.png")):
            self.assertFalse(bt.atlas_edges(**{**self.args, **invalid})["ok"])

    def test_corruption_and_missing_file_are_execution_errors(self):
        self.image.write_bytes(self.image.read_bytes()[:-5])
        self.assertEqual(bt.atlas_edges(**self.args)["error"]["code"], "INVALID_RENDER")
        self.image.unlink()
        self.assertEqual(bt.atlas_edges(**self.args)["error"]["code"], "ATLAS_READ_FAILED")
