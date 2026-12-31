"""用显式展开的采样权重独立核对 MipMap 读数。"""

from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from test_atlas_edges import png


def reference(w, h, colors, core, level, linear, tolerance):
    """小尺寸对照用浮点中心坐标，独立枚举双线性覆盖的源像素。"""
    sx, sy = min(w, 2**level), min(h, 2**level)

    def axis(x, stride, length):
        p = (x+.5)/stride
        if not linear:
            return [(int(p), 1)]
        return [(min(length//stride-1, max(0, j)), 1-abs(j+.5-p))
                for j in range(int(p)-1, int(p)+2) if abs(j+.5-p) < 1]

    foreign = blank = risks = failures = peak = 0
    for i, tag in enumerate(core):
        if not tag:
            continue
        weights = {}
        for tx, a in axis(i % w, sx, w):
            for ty, b in axis(i//w, sy, h):
                for y in range(ty*sy, (ty+1)*sy):
                    for x in range(tx*sx, (tx+1)*sx):
                        k = y*w+x
                        weights[k] = weights.get(k, 0)+a*b
        tags = {core[k] for k in weights}
        foreign += bool(tags-{0, tag})
        blank += 0 in tags
        risks += len(tags) > 1

        def color(channel, own):
            keys = [k for k in weights if not own or core[k] == tag]
            return int(.5+sum(colors[k*3+channel]*weights[k] for k in keys)/sum(weights[k] for k in keys))

        error = max(abs(color(j, False)-color(j, True)) for j in range(3))
        failures += error > tolerance
        peak = max(error, peak)
    return foreign, blank, risks, failures, peak


class Mipmaps(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()/"sample.png"
        self.make(8, 4, bytes([1, 1, 1, 1, 2, 2, 2, 2])*4,
                  (bytes([255, 0, 0])*4+bytes([0, 255, 0])*4)*4)

    def make(self, w, h, core, colors):
        self.path.write_bytes(png(w, h, colors))
        self.args = dict(path=str(self.path), profile=inspect_stage(self.path, core, w, h, 0)["profile"])

    def scan(self, **options):
        reply = bt.atlas_mipmaps(**{**self.args, **options})
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def test_core_centers_clamp_and_rgb(self):
        data = self.scan(levels=[1, 0], limit=1)
        self.assertEqual([r["status"] for r in data["results"]], ["PASS"]*3+["FAIL"])
        row = data["results"][-1]
        self.assertEqual(row["foreign_pixels"], 8)
        self.assertEqual(row["max_foreign_weight"], .25)
        self.assertEqual(row["max_error"], 64)
        self.assertEqual(len(data["items"]), 1)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["items"][0]["actual"], [191, 64, 0])
        self.assertEqual(data["items"][0]["owner_only"], [255, 0, 0])
        self.assertEqual(self.scan(levels=[1], tolerance=64)["status"], "RISK")
        self.assertEqual(self.scan(levels=[1], filters=["NEAREST"])["status"], "PASS")

    def test_uniform_color_does_not_hide_exposure(self):
        self.make(4, 1, bytes([1, 2, 1, 0]), bytes([125])*12)
        data = self.scan(levels=[2])
        for row in data["results"]:
            self.assertEqual((row["foreign_pixels"], row["background_pixels"], row["risk_pixels"]), (3, 3, 3))
            self.assertEqual((row["max_error"], row["status"]), (0, "RISK"))

    def test_against_independent_weighted_average(self):
        rng = random.Random(451)
        for w, h in [(8, 4), (2, 8), (8, 1), (1, 8), (8, 8)]:
            for _ in range(6):
                core = bytes([1, 2, 3]+[rng.randrange(4) for _ in range(w*h-3)])
                colors = bytes(rng.randrange(256) for _ in range(3*w*h))
                self.make(w, h, core, colors)
                data = self.scan(levels=[0, 1, 2, 3], tolerance=12)
                for row in data["results"]:
                    expected = reference(w, h, colors, core, row["level"], row["filter"] == "BILINEAR", 12)
                    self.assertEqual(tuple(row[k] for k in ("foreign_pixels", "background_pixels", "risk_pixels",
                                                           "contaminated_pixels", "max_error")), expected)

    def test_positive_margin_and_provenance(self):
        core = bytearray(64)
        core[18] = 1
        core[45] = 2
        colors = bytearray(192)
        for delta in [-9, -8, -7, -1, 0, 1, 7, 8, 9]:
            colors[3*(18+delta)] = colors[3*(45+delta)+1] = 255
        self.path.write_bytes(png(8, 8, colors))
        self.args["profile"] = inspect_stage(self.path, core, 8, 8, 1)["profile"]
        data = self.scan(levels=[1], filters=["NEAREST"])
        self.assertEqual(data["status"], "PASS")
        colors[3*17] = 249
        self.path.write_bytes(png(8, 8, colors))
        dirty = self.scan(levels=[0], tolerance=255)
        self.assertEqual((dirty["status"], dirty["edge_errors"], dirty["core_changed"]), ("FAIL", 1, False))
        colors[3*18] = 249
        self.path.write_bytes(png(8, 8, colors))
        self.assertTrue(self.scan()["core_changed"])

    def test_invalid_input_timeout_and_batch(self):
        for change in (dict(levels=[4]), dict(levels=[0, 0]), dict(levels=[True]), dict(levels=[]),
                       dict(filters="NEAREST"), dict(filters=["CUBIC"]), dict(filters=["NEAREST"]*2),
                       dict(limit=True), dict(tolerance=256), dict(path="relative"), dict(profile={})):
            reply = bt.atlas_mipmaps(**{**self.args, **change})
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        self.assertTrue(bt.help("atlas_mipmaps")["offline"])
        self.assertEqual(bt.batch([dict(tool="atlas_mipmaps", args=self.args)])["results"][0]["data"], self.scan())
        self.assertEqual(bt.atlas_mipmaps(**self.args, timeout=1e-30)["error"]["code"], "TIMEOUT")
        self.make(6, 2, bytes([1, 2])*6, bytes(36))
        self.assertEqual(len(self.scan(levels=[1])["results"]), 2)
        self.assertFalse(bt.atlas_mipmaps(**self.args, levels=[2])["ok"])
