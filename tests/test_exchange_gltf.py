"""独立构造 glTF 与 GLB 字节，核对时间访问器、路径限制和容器异常。"""

from copy import deepcopy
import json
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest

from exchange_gltf import inspect_gltf


def fixture():
    # 第一组时间有视图及访问器两层偏移，第二组有独立起点。
    data = pack("<2I5f", 11, 12, 0., .25, .75, .125, .75) + bytes(60) + b"x"
    doc = dict(asset=dict(version="2.0"), buffers=[dict(byteLength=len(data))],
               nodes=[dict(name="Mesh"), dict(name="根骨")], meshes=[{}], skins=[dict(joints=[1])],
               bufferViews=[dict(buffer=0, byteOffset=4, byteLength=16),
                            dict(buffer=0, byteOffset=20, byteLength=8),
                            dict(buffer=0, byteOffset=28, byteLength=60)],
               accessors=[dict(bufferView=0, byteOffset=4, count=3, type="SCALAR", componentType=5126,
                               min=[0], max=[.75]),
                          dict(bufferView=1, count=2, type="SCALAR", componentType=5126),
                          dict(bufferView=2, count=3, type="VEC3", componentType=5126),
                          dict(bufferView=2, byteOffset=36, count=2, type="VEC3", componentType=5126)],
               animations=[dict(samplers=[dict(input=0, output=2), dict(input=1, output=3)],
                                channels=[dict(sampler=0, target=dict(node=1, path="translation")),
                                          dict(sampler=1, target=dict(node=1, path="scale"))])])
    return doc, data


def glb(doc, data):
    def chunk(tag, content, fill):
        padded = content + fill*(-len(content) % 4)
        return pack("<I4s", len(padded), tag) + padded

    body = chunk(b"JSON", json.dumps(doc).encode(), b" ") + chunk(b"BIN\0", data, b"\0")
    return pack("<4sII", b"glTF", 2, 12+len(body)) + body


class ExchangeGLTF(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.gltf, self.bin, self.glb = (Path(temp.name) / ("sample"+ext) for ext in (".gltf", ".bin", ".glb"))
        self.doc, self.data = fixture()
        self.bin.write_bytes(self.data)

    def separate(self, uri="sample.bin"):
        doc = deepcopy(self.doc)
        doc["buffers"][0]["uri"] = uri
        self.gltf.write_text(json.dumps(doc), encoding="utf-8")
        return inspect_gltf(self.gltf)

    def test_container_equivalence_and_time_union(self):
        self.glb.write_bytes(glb(self.doc, self.data))
        expected = dict(version="2.0", buffers=1, buffer_bytes=len(self.data), meshes=1, skins=1,
                        animations=1, nodes=["Mesh", "根骨"], times=[0, .125, .25, .75],
                        time_sets=[[0, .25, .75], [.125, .75]])
        self.assertEqual(self.separate(), dict(expected, container="GLTF", sidecars=["sample.bin"]))
        self.assertEqual(inspect_gltf(self.glb), dict(expected, container="GLB", sidecars=[]))
        self.assertEqual(self.bin.read_bytes(), self.data)
        self.assertEqual(self.glb.read_bytes(), glb(self.doc, self.data))

    def test_strided_times_and_shared_accessors(self):
        self.doc["bufferViews"][1].update(byteOffset=8, byteLength=12, byteStride=8)
        self.doc["animations"].append(deepcopy(self.doc["animations"][0]))
        result = self.separate()
        self.assertEqual(result["animations"], 2)
        self.assertEqual(result["time_sets"], [[0, .25, .75], [0, .75]])

    def test_unsafe_paths_rejected_even_if_resolvable(self):
        for name in ("./sample.bin", ".\\sample.bin", "../sample.bin", "sub/other.bin", "other.bin:x.bin",
                     "C:/sample.bin", "https://server/a.bin", "data:base64,a", "a%20b.bin", "CON.bin",
                     "lpt1.bin", "x.bin?x", "a#b.bin", "sample.gltf", str(self.bin), None, []):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "文件名"):
                self.separate(name)

    def test_sidecar_required_and_exact(self):
        with self.assertRaises(ValueError):
            self.separate("missing.bin")
        for payload in (self.data[:-1], self.data+b"\0"):
            self.bin.write_bytes(payload)
            with self.assertRaises(ValueError):
                self.separate()

    def test_bad_glb_header_chunks_and_padding(self):
        raw = glb(self.doc, self.data)
        for data in (raw[:11], raw[1:], raw[:-4], raw+b"junk", b"BAD!"+raw[4:],
                     raw[:4]+pack("<I", 1)+raw[8:], raw[:12]+pack("<I", 3)+raw[16:],
                     raw.replace(b"JSON", b"BIN\0", 1), raw.replace(b"BIN\0", b"JSON", 1),
                     raw[:-1]+b"x", glb(self.doc, self.data+b"\0"*4)):
            self.glb.write_bytes(data)
            with self.assertRaises(ValueError):
                inspect_gltf(self.glb)
        self.doc["buffers"][0]["uri"] = "sample.bin"
        self.glb.write_bytes(glb(self.doc, self.data))
        with self.assertRaises(ValueError):
            inspect_gltf(self.glb)

    def test_json_shape_and_forbidden_resources(self):
        for changes in (dict(asset={"version": "1.0"}), dict(asset=dict(version="2.0", minVersion="3.0")),
                        dict(buffers=[{}, {}]), dict(nodes=[1]), dict(extras=float("nan")),
                        dict(images=[dict(uri="external.png")]), dict(animations=[]), dict(skins=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.glb.write_bytes(glb(dict(self.doc, **changes), self.data))
                inspect_gltf(self.glb)
        self.gltf.write_text('{"asset": {}, "asset": {}}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            inspect_gltf(self.gltf)

    def test_view_and_sampler_references(self):
        for field, changes in (("bufferViews", dict(buffer=1)), ("bufferViews", dict(byteOffset=-1)),
                               ("bufferViews", dict(byteLength=1000)), ("bufferViews", dict(byteStride=5)),
                               ("accessors", dict(bufferView=-1)), ("accessors", dict(byteOffset=5)),
                               ("accessors", dict(count=4)), ("accessors", dict(count=False)),
                               ("accessors", dict(componentType=5123)), ("accessors", dict(type="VEC3")),
                               ("accessors", dict(sparse={})), ("accessors", dict(max=[.8]))):
            doc = deepcopy(self.doc)
            doc[field][0].update(changes)
            with self.subTest(field=field, changes=changes), self.assertRaises(ValueError):
                self.glb.write_bytes(glb(doc, self.data))
                inspect_gltf(self.glb)
        for key in ("input", "output"):
            doc = deepcopy(self.doc)
            doc["animations"][0]["samplers"][0][key] = 9
            self.glb.write_bytes(glb(doc, self.data))
            with self.assertRaises(ValueError):
                inspect_gltf(self.glb)

    def test_bad_binary_times_do_not_pass_on_json_metadata_alone(self):
        for sample in (-1., 0., .75, .875, float("nan"), float("inf")):
            data = bytearray(self.data)
            pack_into("<f", data, 12, sample)
            self.bin.write_bytes(data)
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                self.separate()


if __name__ == "__main__":
    unittest.main()
