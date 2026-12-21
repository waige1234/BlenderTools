"""只用临时文件检查交换样本的清单、纹理引用、动画时间和隔离清理。"""

import json
import os
from pathlib import Path
from struct import pack, unpack_from
from tempfile import TemporaryDirectory
import unittest
import zlib

from test_exchange_gltf import glb
from tools import run_dependency_test as runner


def textured(binary):
    # 两个独立的时间访问器，分别给骨架位移和形态键系数。
    times = pack("<19f", *(i/24 for i in range(1, 20)))
    data = times*2 + bytes(19*16)
    views = [dict(buffer=0, byteOffset=i*76, byteLength=n*76) for i, n in ((0, 1), (1, 1), (2, 3), (5, 1))]
    accessors = [dict(bufferView=i, count=19, type=t, componentType=5126)
                 for i, t in enumerate(("SCALAR", "SCALAR", "VEC3", "SCALAR"))]
    image = dict(mimeType="image/png")
    buf = {}
    if binary:
        image["bufferView"] = len(views)
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(runner.png())))
        data += runner.png()
    else:
        image["uri"] = "BT_Color.png"
        buf["uri"] = "sample.bin"
    buf["byteLength"] = len(data)
    actions = [dict(name=name, samplers=[dict(input=i, output=i+2)],
                    channels=[dict(sampler=0, target=dict(node=i, path=path))])
               for i, (name, path) in enumerate((("Walk", "translation"), ("Face", "weights")))]
    mat = dict(pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))
    doc = dict(asset=dict(version="2.0"), buffers=[buf], bufferViews=views, accessors=accessors,
               nodes=[dict(name="Root"), dict(name="Mesh", mesh=0)], skins=[dict(joints=[0])],
               meshes=[dict(primitives=[dict(material=0, targets=[dict(POSITION=2)])])],
               images=[image], materials=[mat], textures=[dict(source=0)], animations=actions)
    return doc, data


def fbx(folder):
    # 只生成检查器要看的局部二进制字段，绝不传给实际导入器。
    def string(s):
        value = str(s).encode()
        return b"S" + pack("<I", len(value)) + value

    raw = b"Kaydara FBX Binary  \x00\x1a\x00" + pack("<I", 7400)
    for key, value in (("UpAxis", 2), ("UpAxisSign", 1), ("FrontAxis", 1), ("FrontAxisSign", -1)):
        raw += string(key)+string("int")+string("Integer")+string("")+b"I"+pack("<i", value)
    raw += string("UnitScaleFactor")+string("double")+string("Number")+string("")+b"D"+pack("<d", 1.)
    path = Path("sample.fbm") / "BT_Color.png"
    raw += b"\x08FileName"+string("Scene.tak")
    raw += (b"\x08Filename"+string(folder/path)+b"\x10RelativeFilename"+string(path))*2
    return raw + b"BlendShapeChannel\0\x01AnimStack"


def usd():
    times = "".join(f"{t}: []\n" for t in range(1, 20))
    return ('#usda 1.0\nupAxis = "Y"\nmetersPerUnit = 1\ntimeCodesPerSecond = 24\n'
            'asset file = @./textures/BT_Color.png@\ndef SkelAnimation "Motion"\ndef BlendShape "Shape"\n'
            f"translations.timeSamples = {{\n{times}}}\nblendShapeWeights.timeSamples = {{\n{times}}}")


class DependencyFiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.assets = self.root/"assets"
        self.assets.mkdir()
        self.source = self.root/"BT_Color.png"
        self.source.write_bytes(runner.png())

    def write(self, fmt):
        if fmt in ("FBX", "USD"):
            sub = self.assets/("sample.fbm" if fmt == "FBX" else "textures")
            sub.mkdir()
            (sub/"BT_Color.png").write_bytes(runner.png())
            if fmt == "FBX":
                (self.assets/"sample.fbx").write_bytes(fbx(self.assets))
            else:
                (self.assets/"sample.usda").write_text(usd(), encoding="utf8")
        else:
            doc, data = textured(fmt == "GLB")
            if fmt == "GLB":
                (self.assets/"sample.glb").write_bytes(glb(doc, data))
            else:
                (self.assets/"sample.gltf").write_text(json.dumps(doc), encoding="utf8")
                (self.assets/"sample.bin").write_bytes(data)
                (self.assets/"BT_Color.png").write_bytes(runner.png())
        return dict(format=fmt, files=runner.manifest(self.assets, fmt), source=runner.identity(self.source))

    def test_parameters_distinguish_scale_and_axes(self):
        for fmt in ("FBX", "USD", "GLTF", "GLB"):
            ref, scaled, axes = [runner.parameters(fmt, key) for key in ("REFERENCE", "SCALE", "AXES")]
            self.assertEqual(ref["scale"], 1.)
            self.assertEqual(scaled, dict(ref, scale=.01))
            self.assertEqual(axes["scale"], .01)
            if fmt in ("GLTF", "GLB"):
                self.assertEqual(axes["plan"], dict(scaled["plan"], gltf_native_axes=True))
                self.assertEqual(runner.parameters(fmt, "SPLIT")["plan"], dict(axes["plan"], gltf_split_objects=True))
            else:
                with self.assertRaises(ValueError):
                    runner.parameters(fmt, "SPLIT")
                forward, up = ("-Y", "Z") if fmt == "FBX" else ("-Z", "Y")
                self.assertEqual(axes["plan"], dict(scaled["plan"], axis_forward=forward, axis_up=up))
        for args in (("USD", "UNKNOWN"), ("OBJ", "SCALE")):
            with self.assertRaises(ValueError):
                runner.parameters(*args)

    def test_source_png_content_and_checksums(self):
        raw = runner.png()
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
        offset = 8
        for name in (b"IHDR", b"IDAT", b"IEND"):
            size, key = unpack_from(">I4s", raw, offset)
            self.assertEqual(key, name)
            content = raw[offset+8:offset+8+size]
            crc, = unpack_from(">I", raw, offset+8+size)
            self.assertEqual(zlib.crc32(key+content), crc)
            if name == b"IHDR":
                self.assertEqual(unpack_from(">IIBBBBB", content), (2, 2, 8, 2, 0, 0, 0))
            elif name == b"IDAT":
                self.assertEqual(zlib.decompress(content), bytes.fromhex("00 ff0000 00ff00 00 0000ff ffffff"))
            offset += size+12
        self.assertEqual(offset, len(raw))

    def test_all_formats_isolate_then_cleanup(self):
        for fmt, count in (("FBX", 2), ("USD", 2), ("GLTF", 3), ("GLB", 1)):
            with self.subTest(fmt=fmt):
                self.source.write_bytes(runner.png())
                src = self.write(fmt)
                info = runner.isolate(self.root, src)
                self.assertFalse(self.source.exists())
                self.assertEqual(len(src["files"]), count)
                self.assertEqual(runner.manifest(self.assets, fmt), src["files"])
                self.assertEqual(info["container"], fmt)
                self.assertEqual(info["morph"], 1)
                if fmt in ("GLTF", "GLB"):
                    self.assertEqual(info["clips"], [dict(name="Walk", paths=["translation"]),
                                                    dict(name="Face", paths=["weights"])])
                elif fmt == "USD":
                    self.assertEqual(info["translations"], list(range(1, 20)))
                    self.assertEqual(info["shapes"], info["translations"])
                    self.assertEqual(info["up"], "Y")
                else:
                    self.assertEqual((info["up"], info["sign"], info["front"], info["front_sign"]), (2, 1, 1, -1))
                runner.cleanup(self.root, src)
                self.assertFalse(list(self.assets.iterdir()))

    def test_unexpected_sidecar_blocks_isolation_and_cleanup(self):
        src = self.write("USD")
        for parent in (self.assets, self.assets/"textures"):
            extra = parent/"unexpected.exr"
            extra.write_bytes(b"extra")
            for operation in (runner.isolate, runner.cleanup):
                with self.assertRaises(RuntimeError):
                    operation(self.root, src)
                self.assertTrue(self.source.is_file())
                self.assertTrue(all((self.assets/name).is_file() for name in src["files"]))
                self.assertEqual(extra.read_bytes(), b"extra")
            extra.unlink()

    def test_missing_or_wrong_type(self):
        self.write("FBX")
        path = self.assets/"sample.fbm"/"BT_Color.png"
        path.unlink()
        with self.assertRaises(RuntimeError):
            runner.manifest(self.assets, "FBX")
        path.write_bytes(b"")
        with self.assertRaises(RuntimeError):
            runner.manifest(self.assets, "FBX")
        path.unlink()
        path.mkdir()
        with self.assertRaises(RuntimeError):
            runner.manifest(self.assets, "FBX")

    def test_hard_link_disallowed(self):
        src = self.write("GLTF")
        try:
            os.link(self.assets/"BT_Color.png", self.root/"peer")
        except OSError as e:
            self.skipTest(str(e))
        with self.assertRaises(RuntimeError):
            runner.isolate(self.root, src)
        self.assertTrue(self.source.exists())

    def test_replaced_file_with_same_content_cannot_be_cleaned(self):
        src = self.write("USD")
        runner.isolate(self.root, src)
        image = self.assets/"textures"/"BT_Color.png"
        old = image.rename(self.root/"old.png")
        image.write_bytes(old.read_bytes())
        with self.assertRaises(RuntimeError):
            runner.cleanup(self.root, src)
        self.assertTrue((self.assets/"sample.usda").exists())
        self.assertEqual(image.read_bytes(), runner.png())

    def test_new_source_or_edited_output_preserved(self):
        src = self.write("GLTF")
        self.source.write_bytes(b"new source")
        with self.assertRaises(RuntimeError):
            runner.isolate(self.root, src)
        self.assertEqual(self.source.read_bytes(), b"new source")
        (self.assets/"sample.bin").write_bytes(b"edit")
        with self.assertRaises(RuntimeError):
            runner.cleanup(self.root, src)
        self.assertEqual((self.assets/"sample.bin").read_bytes(), b"edit")
        self.assertTrue((self.assets/"BT_Color.png").exists())

    def test_wrong_sidecar_is_not_accepted_even_with_fresh_manifest(self):
        src = self.write("GLTF")
        (self.assets/"BT_Color.png").write_bytes(b"foreign")
        src["files"] = runner.manifest(self.assets, "GLTF")
        with self.assertRaises(RuntimeError):
            runner.isolate(self.root, src)
        self.assertEqual(self.source.read_bytes(), runner.png())

    def test_manifest_cannot_add_path_outside_assets(self):
        src = self.write("GLB")
        src["files"]["../BT_Color.png"] = src["source"]
        for operation in (runner.isolate, runner.cleanup):
            with self.assertRaises(RuntimeError):
                operation(self.root, src)
            self.assertEqual(runner.identity(self.source), src["source"])
            self.assertTrue((self.assets/"sample.glb").is_file())

    def test_fbx_only_expected_pairs_and_metadata(self):
        raw = fbx(self.assets)
        path = self.assets/"sample.fbx"
        for changed in (raw[1:], raw.replace(b"BT_Color.png", b"BT_Other.png", 1),
                        raw+b"\x10RelativeFileNameS", raw+b"\x08FileNameS"+pack("<I", 20)+b"Scene.tak",
                        raw.replace(b"FrontAxisSign", b"OtherAxisSign"), raw+raw):
            path.write_bytes(changed)
            with self.assertRaises(RuntimeError):
                runner._fbx(path)

    def test_usd_rejects_extra_or_altered_reference(self):
        path = self.assets/"sample.usda"
        for changed in (usd()+"\n@extra.exr@", usd().replace("./textures/", "../"),
                        usd().replace("BT_Color.png", "other.png")):
            path.write_text(changed, encoding="utf8")
            with self.assertRaises(RuntimeError):
                runner._usd(path)

    def test_gltf_disallows_redirect_or_dual_location(self):
        self.write("GLTF")
        path = self.assets/"sample.gltf"
        for update in (dict(uri="../BT_Color.png"), dict(uri="other.png"), dict(bufferView=0),
                       dict(mimeType="image/jpeg")):
            doc, _ = textured(False)
            doc["images"][0].update(update)
            path.write_text(json.dumps(doc), encoding="utf8")
            with self.assertRaises(RuntimeError):
                runner._gltf(path, "GLTF")

    def test_glb_pixel_bytes_reference_and_bounds(self):
        path = self.assets/"sample.glb"
        for change in (lambda d: d["images"][0].update(uri="BT_Color.png"),
                       lambda d: d["bufferViews"][-1].update(byteLength=9000),
                       lambda d: d["images"][0].update(bufferView=-1),
                       lambda d: d["textures"][0].update(source=1),
                       lambda d: d["meshes"][0]["primitives"][0].update(material=1),
                       lambda d: d["animations"][1]["channels"][0].update(sampler=1)):
            doc, data = textured(True)
            change(doc)
            path.write_bytes(glb(doc, data))
            with self.assertRaises((ValueError, RuntimeError)):
                runner._gltf(path, "GLB")
        doc, data = textured(True)
        path.write_bytes(glb(doc, data[:-1]+b"x"))
        with self.assertRaises(RuntimeError):
            runner._gltf(path, "GLB")

    def test_second_animation_has_its_own_time_series(self):
        doc, data = textured(True)
        path = self.assets/"sample.glb"
        # 时间仍严格递增，但第二个片段的首个时刻晚了半帧。
        path.write_bytes(glb(doc, data[:76] + pack("<f", 1.5/24) + data[80:]))
        with self.assertRaises(RuntimeError):
            runner._gltf(path, "GLB")

    def test_indices_and_unused_samplers(self):
        path = self.assets/"sample.glb"
        for change in (lambda d: d["bufferViews"][1].update(buffer=False),
                       lambda d: d["textures"][0].update(source=0.),
                       lambda d: d["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"].update(index=False),
                       lambda d: d["meshes"][0]["primitives"][0].update(material=0.),
                       lambda d: d["animations"][0].update(channels=[]),
                       lambda d: d["animations"][1]["samplers"].append(dict(input=7, output=0))):
            doc, data = textured(True)
            change(doc)
            path.write_bytes(glb(doc, data))
            with self.assertRaises(ValueError):
                runner._gltf(path, "GLB")
