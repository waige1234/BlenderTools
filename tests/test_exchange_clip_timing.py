"""合成小型二进制片段，逐通道核验文件时间和速率，不依赖 Blender。"""

import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
import zlib

from exchange_clip_timing import inspect_timing
from test_dependency_files import fbx, textured, usd
from test_exchange_gltf import glb
from tools.run_dependency_test import png


FPS = 30/1.001
TICKS = 46186158000


def fbx_sample(folder, *, count=19, bad_link=False, compressed=True, speed=FPS):
    """只包含核实时读取的 7400 局部字段，不用于导入。"""
    def string(value):
        return b"S"+pack("<I", len(value))+value

    def link(child, parent, prop):
        return b"\x01C"+string(b"OP")+b"L"+pack("<q", child)+b"L"+pack("<q", parent)+string(prop)

    raw = fbx(folder)
    raw += string(b"CustomFrameRate")+string(b"double")+string(b"Number")+string(b"")+b"D"+pack("<d", speed)
    raw += string(b"TimeMode")+string(b"enum")+string(b"")+string(b"")+b"I"+pack("<i", 9)
    for i, name in enumerate((b"Lcl Translation", b"DeformPercent"), 1):
        n = count if i == 2 else 19
        keys = pack("<"+str(n)+"q", *(int(t/FPS*TICKS) for t in range(1, n+1)))
        if compressed:
            keys = zlib.compress(keys)
        curve = (b"\x0eAnimationCurveL"+pack("<q", i)+b"\x07KeyTimel"+
                 pack("<III", n, int(compressed), len(keys))+keys)
        raw += pack("<III", len(raw)+12+len(curve), 1, 9)+curve
        raw += link(i, i+10, b"d|X")
        if not bad_link or i != 2:
            raw += link(i+10, i+20, name)
    return raw


class ClipTimingTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def support(self, name):
        (self.root/name).mkdir()
        (self.root/name/"BT_Color.png").write_bytes(png())

    def gltf(self, fmt, *, speed=FPS, shift=0., bad=False, start=1):
        binary = fmt == "GLB"
        doc, data = textured(binary)
        a, b = doc["animations"]
        a["samplers"].extend(b["samplers"])
        b["channels"][0]["sampler"] = 1
        a["channels"].extend(b["channels"])
        doc["animations"] = [a]
        doc["nodes"].append(dict(name="Side"))
        a["channels"].append(dict(sampler=0, target=dict(node=2, path="rotation")))
        if bad:
            a["channels"][1]["sampler"] = 12
        frames = range(start, start+19)
        data = pack("<38f", *(t/speed for t in frames),
                    *((t+(shift if t == 11 else 0))/speed for t in frames))+data[152:]
        if binary:
            (self.root/"sample.glb").write_bytes(glb(doc, data))
        else:
            (self.root/"sample.gltf").write_text(json.dumps(doc), encoding="utf8")
            (self.root/"sample.bin").write_bytes(data)
            (self.root/"BT_Color.png").write_bytes(png())

    def inspect(self, fmt, fps=FPS):
        info = inspect_timing(self.root, fmt, 1, 19, fps)
        json.dumps(info, allow_nan=False)
        return info

    def test_glb_and_gltf_preserve_fractional_rate_and_shared_samplers(self):
        parent = self.root
        for fmt in ("GLTF", "GLB"):
            with self.subTest(fmt=fmt):
                self.root = parent/fmt
                self.root.mkdir()
                self.gltf(fmt)
                result = self.inspect(fmt)
                self.assertEqual(result["issues"], [])
                self.assertEqual(result["unverified"], ["FPS_NOT_DECLARED"])
                self.assertIsNone(result["fps"])
                self.assertEqual([c["path"] for c in result["channels"]], ["translation", "weights", "rotation"])
                self.assertEqual(result["channels"][-1]["target"], "Side")
                self.assertLess(result["max_error_frames"], 2e-6)
                self.assertAlmostEqual(result["channels"][0]["seconds"][0], 1/FPS, places=7)

    def test_keeps_scene_offset_of_later_clip(self):
        self.gltf("GLB", start=11)
        result = inspect_timing(self.root, "GLB", 11, 29, FPS)
        self.assertEqual(result["issues"], [])
        self.assertAlmostEqual(result["first_frame"], 11, places=5)
        self.assertAlmostEqual(result["last_frame"], 29, places=5)

    def test_internal_shape_delay_cannot_hide_in_union_of_times(self):
        self.gltf("GLB", shift=.25)
        report = self.inspect("GLB")
        self.assertEqual(report["issues"], ["SAMPLE_TIME"])
        self.assertAlmostEqual(report["channels"][1]["max_error_frames"], .25, places=5)
        self.assertLess(report["channels"][0]["max_error_frames"], 2e-6)

    def test_gltf_wrong_speed(self):
        self.gltf("GLTF", speed=30)
        result = self.inspect("GLTF")
        self.assertEqual(result["issues"], ["SAMPLE_RANGE", "SAMPLE_TIME"])
        self.assertAlmostEqual(result["last_frame"], 19/1.001, places=5)

    def test_invalid_channels_raise(self):
        self.gltf("GLB", bad=True)
        with self.assertRaises(ValueError):
            self.inspect("GLB")

    def test_fbx_signed_ktime_compressed_and_raw(self):
        self.support("sample.fbm")
        for compressed in (False, True):
            (self.root/"sample.fbx").write_bytes(fbx_sample(self.root, compressed=compressed))
            report = self.inspect("FBX")
            self.assertEqual(report["issues"], [])
            self.assertLess(report["max_error_frames"], 1e-9)
            self.assertEqual(report["fps"], FPS)
            self.assertEqual(report["time_mode"], 9)
            self.assertEqual([c["path"] for c in report["channels"]], ["Lcl Translation", "DeformPercent"])

    def test_fbx_key_loss_and_metadata_are_independent(self):
        self.support("sample.fbm")
        (self.root/"sample.fbx").write_bytes(fbx_sample(self.root, count=18, speed=30))
        result = self.inspect("FBX")
        self.assertEqual(result["issues"], ["FPS", "SAMPLE_COUNT", "SAMPLE_RANGE", "SAMPLE_TIME"])
        self.assertAlmostEqual(result["max_error_frames"], 1.)
        self.assertEqual(result["channels"][-1]["count"], 18)

    def test_fbx_missing_link_or_corrupt_key_array(self):
        self.support("sample.fbm")
        raw = fbx_sample(self.root)
        offset = raw.index(b"KeyTimel")+8+12
        for data in (fbx_sample(self.root, bad_link=True), raw[:offset]+b"X"+raw[offset+1:]):
            (self.root/"sample.fbx").write_bytes(data)
            with self.assertRaises(ValueError):
                self.inspect("FBX")

    def test_usd_distinguishes_nominal_fps_and_timecodes(self):
        self.support("textures")
        text = usd().replace("= 24", f"= {FPS}\nframesPerSecond = 30")
        text += "\nrotations.timeSamples = {\n1: []\n19: []\n}"
        (self.root/"sample.usda").write_text(text, encoding="utf8")
        result = self.inspect("USD")
        self.assertEqual(result["fps"], 30)
        self.assertEqual(result["timecode_fps"], FPS)
        self.assertEqual(result["issues"], ["FPS", "SAMPLE_COUNT", "SAMPLE_TIME"])
        self.assertAlmostEqual(result["max_error_frames"], 9.)

    def test_usd_wrong_timecodes_and_unknown_nominal_fps(self):
        self.support("textures")
        (self.root/"sample.usda").write_text(usd(), encoding="utf8")
        result = self.inspect("USD")
        self.assertIn("TIMECODE_FPS", result["issues"])
        self.assertIn("FPS_NOT_DECLARED", result["unverified"])
        self.assertAlmostEqual(result["first_frame"], FPS/24)

    def test_file_scope_and_bad_request(self):
        self.gltf("GLB")
        for args in (("GLB", 0, 19, False), ("FBX", 0, 1, 0.), ("GLB", 1, 19, float("inf")),
                     ("GLB", 1, 1, 24), ("UNKNOWN", 1, 2, 24)):
            with self.assertRaises(ValueError):
                inspect_timing(self.root, *args)
        (self.root/"extra.bin").write_bytes(b"x")
        with self.assertRaises(RuntimeError):
            self.inspect("GLB")


if __name__ == "__main__":
    unittest.main()
