"""用独立枚举核对保守半径、固定布局最小扩边及解码约定。"""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
import zlib

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._atlas_islands import _encode
from test_atlas_edges import png
from test_atlas_trilinear import weights


def profile(w, h, data, margin=0):
    raw = bytes(data)
    return dict(version=1, size=[w, h], margin_px=margin, coverage=b64encode(zlib.compress(raw)).decode(),
                coverage_sha256=sha256(raw).hexdigest(), png_sha256="a"*64, core_sha256="b"*64)


def exact(w, h, labels, lod):
    # 仅供小矩形测试。枚举核心纹素、其全部正权重来源和每个合法的候选边距。
    occupied = [(i % w, i//w, v) for i, v in enumerate(labels) if v]
    reach = [(k % w, k//w, v) for x, y, v in occupied
             for k, a in weights(x, y, w, h, lod).items() if a > 0]
    for p in range(65):
        if any(min(x, y, w-x-1, h-y-1) < p for x, y, _ in occupied):
            return None
        if any(a != b and max(abs(x-u), abs(y-v)) <= 2*p
               for x, y, a in occupied for u, v, b in occupied):
            return None
        if all(any(a == b and max(abs(x-u), abs(y-v)) <= p for u, v, b in occupied)
               for x, y, a in reach):
            return p


class Spacing(unittest.TestCase):
    def plan(self, size, levels, **kwargs):
        r = bt.atlas_spacing(image_size=size, levels=levels, **kwargs)
        self.assertTrue(r["ok"], r)
        return r["data"]

    def test_bound_using_exhaustive_weights(self):
        for w, h in [(1, 8), (2, 16), (8, 8), (16, 8), (24, 8)]:
            for lod in [0, .25, 1, 1.5, 2, 2.75, 3]:
                r = self.plan((w, h), [lod])
                offsets = [(abs(x-k % w), abs(y-k//w)) for y in range(h) for x in range(w)
                           for k, a in weights(x, y, w, h, lod).items() if a > 0]
                reach = list(map(max, zip(*offsets)))
                self.assertEqual(r["results"][0]["reach_px"], reach)
                self.assertEqual(r["margin_px"], max(reach))
                self.assertEqual(r["gap_px"], 2*max(reach))

    def test_limits_and_args(self):
        p = self.plan([128, 64], [2.5, 0, 2])
        self.assertEqual(p["pack_args"], dict(image_size=[128, 64], margin_px=11))
        self.assertEqual(p["bake_args"], dict(margin_px=11))
        self.assertEqual(p["gap_uv"], [22/128, 22/64])
        a = self.plan([512, 512], [6], filters=["NEAREST"])
        self.assertTrue(a["feasible"])
        self.assertEqual(a["margin_px"], 63)
        b = self.plan([512, 512], [6], filters=["BILINEAR", "NEAREST"])
        self.assertEqual(b["margin_px"], 95)
        self.assertEqual(b["blockers"], ["MARGIN_LIMIT"])
        self.assertIsNone(b["bake_args"])
        c = self.plan([32, 128], [3.25])
        self.assertEqual(c["blockers"], ["INSUFFICIENT_SPACE"])
        self.assertIsNone(c["pack_args"])
        self.assertTrue(bt.help("atlas_spacing")["offline"])
        entry = bt.help("atlas_spacing")["example"]
        self.assertEqual(bt.batch([entry])["results"][0]["data"], bt.atlas_spacing(**entry["args"])["data"])

    def test_rejections(self):
        for overrides in (dict(image_size=[True, 8]), dict(image_size=[2049, 2048]), dict(levels=[4]),
                          dict(profile={}), dict(profile=profile(2, 1, [1, 2])), dict(levels=[float("nan")]),
                          dict(levels=[0, 0]), dict(levels=[False]), dict(filters=["LINEAR"]),
                          dict(levels=[.5], filters=["NEAREST"]), dict(image_size=[8, 7])):
            args = dict(image_size=[8, 8], levels=[1])
            self.assertEqual(bt.atlas_spacing(**{**args, **overrides})["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.atlas_spacing(image_size=[4, 4], levels=[1], timeout=1e-30)["error"]["code"], "TIMEOUT")

    def test_fixed_vs_brute_force(self):
        rng = random.Random(814)
        for i in range(96):
            w, h = 16, 8
            raw = bytearray(w*h)
            for tag, k in enumerate(rng.sample([y*w+x for y in range(1, 7) for x in range(1, 15)], 3), 1):
                raw[k] = tag
            lod = (0, .75, 1, 1.5)[i % 4]
            expected = exact(w, h, raw, lod)
            report = self.plan([w, h], [lod], profile=profile(w, h, raw))["fixed"]
            self.assertEqual(report["minimum_margin_px"], expected)
            self.assertEqual(report["status"], "REPACK" if expected is None else "EXPAND" if expected else "COVERED")

    def test_distinguish_islands(self):
        w, h = 32, 16
        raw = bytearray(w*h)
        raw[8*w+6:8*w+8] = b"\x01\x01"
        raw[8*w+23] = 2
        base = profile(w, h, raw, 2)
        labels = raw.copy()
        labels[8*w+7], labels[8*w+23] = 2, 3
        extra = _encode(base, labels, [[1, 0], [1, 4], [2, 0]])
        self.assertEqual(self.plan([w, h], [1], profile=base)["fixed"]["status"], "COVERED")
        out = self.plan([w, h], [1], profile=extra)["fixed"]
        self.assertEqual(out["reason"], "SHARED_FOOTPRINT")
        self.assertEqual({v["island"] for v in out["owners"]}, {0, 4})
        self.assertEqual(self.plan([w, h], [0], profile=extra)["fixed"]["status"], "COVERED")


class GreenChannel(unittest.TestCase):
    def test_polarity_is_separate_from_bleed(self):
        with TemporaryDirectory() as folder:
            p = Path(folder).resolve()/"y.png"
            p.write_bytes(png(4, 1, bytes([128, 218, 218, 128, 37, 218, 128, 128, 255, 128, 128, 128])))
            options = dict(path=str(p), profile=inspect_stage(p, bytes([1, 1, 2, 2]), 4, 1, 0)["profile"],
                           levels=[0], filters=["TRILINEAR"], color_space="NORMAL", normal_y="POS_Y",
                           points=[[0, 0], [1, 0], [3, 0]])
            for receiver in ["POS_Y", "NEG_Y"]:
                r = bt.atlas_mipmaps(**options, receiver_y=receiver)["data"]
                json.dumps(r, allow_nan=False)
                row = r["results"][0]
                self.assertEqual(row["invalid_conventions"], 1)
                self.assertIsNone(row["samples"][2]["convention_degrees"])
                self.assertEqual(row["risk_pixels"], 0)
                self.assertEqual(row["max_angle_degrees"], 0)
                self.assertAlmostEqual(row["max_convention_degrees"], 90 if receiver == "NEG_Y" else 0, places=2)
                self.assertEqual(r["convention_error_pixels"], 3 if receiver == "NEG_Y" else 1)
            for arg in [{}, {"receiver_y": "Y"}, {"receiver_y": "NEG_Y", "color_space": "RAW"}]:
                self.assertFalse(bt.atlas_mipmaps(**{**options, **arg})["ok"])
