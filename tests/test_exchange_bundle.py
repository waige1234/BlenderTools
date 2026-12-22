"""分片文件事务，仅使用本次测试自己创建的临时目录。"""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from BlenderTools import _exchange_bundle as bundle
from test_dependency_files import fbx, glb, textured, usd
from tools.run_dependency_test import identity, png


class ExchangeBundle(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve()
        self.root = self.parent/"Clips"
        self.start_patch = patch.dict(bundle._pending)
        self.start_patch.start()
        self.addCleanup(self.start_patch.stop)

    def reject(self, code, fn, *args):
        with self.assertRaises(bundle.BundleError) as caught:
            fn(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))

    def write(self, txn, name, fmt="GLB"):
        folder = txn.new_clip(name)
        if fmt in ("GLTF", "GLB"):
            doc, data = textured(fmt == "GLB")
            if fmt == "GLB":
                (folder/"sample.glb").write_bytes(glb(doc, data))
                return folder
            (folder/"sample.gltf").write_text(json.dumps(doc), encoding="utf8")
            (folder/"sample.bin").write_bytes(data)
            sub = folder
        else:
            if fmt == "FBX":
                (folder/"sample.fbx").write_bytes(fbx(folder))
                sub = folder/"sample.fbm"
            else:
                (folder/"sample.usda").write_text(usd(), encoding="utf8")
                sub = folder/"textures"
            sub.mkdir()
        (sub/"BT_Color.png").write_bytes(png())
        return folder

    def pair(self):
        txn = bundle.Bundle(self.root)
        first = self.write(txn, "First", "FBX")
        txn.seal_clip("First", "FBX")
        last = self.write(txn, "Last", "USD")
        txn.seal_clip("Last", "USD")
        return txn, first/"sample.fbx", last/"textures"/"BT_Color.png"

    def test_only_new_plain_local_roots(self):
        for root in ("relative", self.parent/"x"/".."/"pack", self.parent/"con.txt",
                     self.parent/"alias.", self.parent/"aux", self.parent/"bad:name", 9, None):
            self.reject("INVALID_ARGUMENT", bundle.Bundle, root)
        self.reject("BUNDLE_CONFLICT", bundle.Bundle, self.parent/"missing"/"out")
        self.reject("OUTPUT_EXISTS", bundle.Bundle, self.parent)
        self.root.write_bytes(b"outside")
        self.reject("OUTPUT_EXISTS", bundle.Bundle, self.root)
        self.assertEqual(self.root.read_bytes(), b"outside")

    def test_clip_names_reject_path_syntax_aliases_and_reserved_devices(self):
        txn = bundle.Bundle(self.root)
        for value in (None, [], 1, "a"*65, "con", "PRN", "aux", "nul", "COM1", "lPt2", "x ",
                      "a/..", "x.", "../abc", "a.b", "a:b", "a\\b", "_clip", "-clip", "2nd", "动作"):
            self.assertFalse(bundle.valid_name(value))
            self.reject("INVALID_ARGUMENT", txn.new_clip, value)
        self.assertTrue(bundle.valid_name("A"+"z"*63))
        txn.new_clip("Run_2-back")
        self.reject("OUTPUT_EXISTS", txn.new_clip, "rUN_2-BACK")
        self.reject("INVALID_ARGUMENT", txn.seal_clip, "Run_2-back", "OBJ")
        self.reject("BUNDLE_CONFLICT", txn.seal_clip, "Other", "FBX")
        self.reject("UNSEALED_OUTPUT", txn.finish)
        self.assertEqual(txn.abort(), dict(restored=True, removed=[]))
        self.assertFalse(self.root.exists())

    def test_all_formats_are_verified_and_restore_from_json(self):
        txn = bundle.Bundle(self.root)
        for fmt in ("GLB", "GLTF", "FBX", "USD"):
            self.write(txn, fmt, fmt)
            clip = txn.seal_clip(fmt, fmt)
            self.assertTrue((self.root/clip["file"]).is_file())
            clip["files"].clear()
            self.reject("BUNDLE_CONFLICT", txn.seal_clip, fmt, fmt)
        receipt = json.loads(json.dumps(txn.finish()))
        self.assertEqual([clip["name"] for clip in receipt["clips"]], ["GLB", "GLTF", "FBX", "USD"])
        self.assertEqual(len(receipt["files"]), 8)
        for key, info in receipt["files"].items():
            self.assertEqual(info, identity(self.root/key))
        self.reject("BUNDLE_CONFLICT", txn.abort)
        self.reject("BUNDLE_CONFLICT", txn.finish)
        self.reject("BUNDLE_CONFLICT", txn.new_clip, "New")
        result = bundle.restore_bundle(receipt)
        self.assertTrue(result["restored"])
        self.assertEqual(result["removed"], sorted(receipt["files"]))
        self.assertFalse(self.root.exists())
        self.reject("INVALID_RECEIPT", bundle.restore_bundle, receipt)

    def test_receipt_uses_private_process_snapshot_and_exact_fields(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        tampered = json.loads(json.dumps(receipt))
        tampered["clips"][0]["files"].clear()
        for invalid in (None, {}, dict(token=[]), dict(receipt, token="different"),
                        dict(receipt, root=str(self.parent)), dict(receipt, files={}), tampered,
                        dict(receipt, extra=True)):
            self.reject("INVALID_RECEIPT", bundle.restore_bundle, invalid)
        with patch.object(bundle.os, "getpid", return_value=0):
            self.reject("INVALID_RECEIPT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists() and last.exists())
        bundle.restore_bundle(receipt)

    def test_unsealed_partial_write_preserves_entire_package(self):
        txn, first, last = self.pair()
        partial = txn.new_clip("Interrupted")/"sample.glb"
        partial.write_bytes(b"unfinished")
        self.reject("BUNDLE_CONFLICT", txn.seal_clip, "Interrupted", "GLB")
        self.reject("UNSEALED_OUTPUT", txn.abort)
        self.assertTrue(first.exists() and last.exists())
        self.assertEqual(partial.read_bytes(), b"unfinished")
        partial.unlink()
        self.assertEqual(len(txn.abort()["removed"]), 4)
        self.assertFalse(self.root.exists())

    def test_modified_last_sidecar_same_size_and_time_blocks_deletion_of_first(self):
        txn, first, last = self.pair()
        original, info = last.read_bytes(), last.stat()
        def put(data):
            last.write_bytes(data)
            os.utime(last, ns=(info.st_atime_ns, info.st_mtime_ns))
        put(original[:-1]+b"x")
        self.reject("BUNDLE_CONFLICT", txn.finish)
        self.reject("BUNDLE_CONFLICT", txn.abort)
        self.assertTrue(first.exists())
        put(original)
        receipt = txn.finish()
        put(original[:-1]+b"x")
        self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists())
        put(original)
        bundle.restore_bundle(receipt)

    def test_replaced_file_even_with_identical_contents_preserved(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        other = self.parent/"other.png"
        other.write_bytes(last.read_bytes())
        os.utime(other, ns=(last.stat().st_atime_ns, last.stat().st_mtime_ns))
        other.replace(last)
        self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists() and last.exists())

    def test_directory_replacement_with_same_files_blocks_rollback(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        moved = self.parent/"renamed"
        last.parent.rename(moved)
        last.parent.mkdir()
        (moved/last.name).rename(last)
        self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists() and last.exists())

    def test_changed_inventory_never_recursively_deleted(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        for folder in (self.root, last.parent.parent, last.parent):
            extra = folder/"external.png"
            extra.write_bytes(png())
            self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
            self.assertTrue(first.exists() and last.exists() and extra.exists())
            extra.unlink()
        moved = last.rename(self.parent/"saved.png")
        self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists())
        moved.rename(last)
        bundle.restore_bundle(receipt)

    def test_reparse_and_hard_link_refused(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        alias = self.parent/"shared.png"
        alias.hardlink_to(last)
        self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        alias.unlink()
        with patch.object(bundle, "_reparse", return_value=True):
            self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
        self.assertTrue(first.exists() and last.exists())
        bundle.restore_bundle(receipt)

    def test_read_only_sidecar_blocks_before_first_deletion(self):
        txn, first, last = self.pair()
        receipt = txn.finish()
        if os.name == "nt":
            mode = last.stat().st_mode
            try:
                last.chmod(0o444)
                self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
            finally:
                last.chmod(mode)
        else:
            # POSIX 没有 Windows 的只读属性，改用同一清单上的硬链接冲突。
            extra = self.parent/"alias.png"
            extra.hardlink_to(last)
            self.reject("BUNDLE_CONFLICT", bundle.restore_bundle, receipt)
            extra.unlink()
        self.assertTrue(first.exists() and last.exists())
        bundle.restore_bundle(receipt)

    def test_without_images(self):
        txn = bundle.Bundle(self.root)
        folder = txn.new_clip("Walk")
        (folder/"sample.usda").write_bytes(b"#usda 1.0\n")
        txn.seal_clip("Walk", "USD")
        folder = txn.new_clip("Jump")
        doc, data = textured(False)
        del doc["images"]
        (folder/"sample.gltf").write_text(json.dumps(doc), encoding="utf8")
        (folder/"sample.bin").write_bytes(data)
        txn.seal_clip("Jump", "GLTF")
        self.assertEqual(txn.abort()["removed"], ["Jump/sample.bin", "Jump/sample.gltf", "Walk/sample.usda"])

    def test_relative_symlink_in_parent_forbidden(self):
        target = self.parent/"outside"
        target.mkdir()
        link = self.parent/"shortcut"
        try:
            link.symlink_to(target.name, target_is_directory=True)
        except OSError:
            # 部分 Windows 配置禁止创建符号链接。用相同的重解析点拒绝路径测试。
            with patch.object(bundle, "_reparse", return_value=True):
                self.reject("BUNDLE_CONFLICT", bundle.Bundle, target/"clips")
        else:
            try:
                self.reject("BUNDLE_CONFLICT", bundle.Bundle, link/"clips")
            finally:
                # Windows 在目录目标消失后可能无法再读取链接，先移除自己的测试链接。
                if os.name == "nt":
                    link.rmdir()
                else:
                    link.unlink()
        self.assertFalse(any(target.iterdir()))

    def test_unreferenced_or_ambiguous_sidecar_is_not_owned(self):
        txn = bundle.Bundle(self.root)
        for fmt in ("USD", "FBX", "GLTF", "GLB"):
            path = self.write(txn, fmt, fmt)
            sub = {"USD": path/"textures", "FBX": path/"sample.fbm"}.get(fmt, path)
            extra = sub/"extra.png"
            extra.write_bytes(png())
            self.reject("BUNDLE_CONFLICT", txn.seal_clip, fmt, fmt)
            self.assertTrue(extra.exists())
            extra.unlink()
            txn.seal_clip(fmt, fmt)
        txn.abort()

    def test_usd_and_fbx_reject_outside_references_before_sealing(self):
        txn = bundle.Bundle(self.root)
        folder = self.write(txn, "FBX", "FBX")
        main = folder/"sample.fbx"
        data = fbx(folder)
        for raw in (fbx(self.parent), data+b"\x10RelativeFilenameS",
                    data.replace(b"sample.fbm", b"../outside")):
            main.write_bytes(raw)
            self.reject("BUNDLE_CONFLICT", txn.seal_clip, "FBX", "FBX")
        main.write_bytes(data)
        txn.seal_clip("FBX", "FBX")
        usd_main = self.write(txn, "USD", "USD")/"sample.usda"
        for tail in ("@", "@../outside.png@", "@textures/../outside.png@", "@textures/nul.png@"):
            usd_main.write_text(usd()+tail, encoding="utf8")
            self.reject("BUNDLE_CONFLICT", txn.seal_clip, "USD", "USD")
        usd_main.write_text(usd(), encoding="utf8")
        txn.seal_clip("USD", "USD")
        txn.abort()

    def test_gltf_and_glb_forbid_external_or_inconsistent_resources(self):
        txn = bundle.Bundle(self.root)
        path = self.write(txn, "GLTF", "GLTF")/"sample.gltf"
        original = path.read_text(encoding="utf8")
        for old, new in (("sample.bin", "../../sample.bin"), ("BT_Color.png", "file:///BT_Color.png"),
                         ("BT_Color.png", r"..\\BT_Color.png"), ("BT_Color.png", "BT_Color.png:stream"),
                         ('"version"', '"uri": "outside.png", "version"')):
            path.write_text(original.replace(old, new), encoding="utf8")
            self.reject("BUNDLE_CONFLICT", txn.seal_clip, "GLTF", "GLTF")
        path.write_text(original, encoding="utf8")
        data = path.with_suffix(".bin").read_bytes()
        path.with_suffix(".bin").write_bytes(data[:-1])
        self.reject("BUNDLE_CONFLICT", txn.seal_clip, "GLTF", "GLTF")
        path.with_suffix(".bin").write_bytes(data)
        txn.seal_clip("GLTF", "GLTF")
        binary = self.write(txn, "GLB", "GLB")/"sample.glb"
        doc, data = textured(True)
        doc["images"][0]["uri"] = "external.png"
        binary.write_bytes(glb(doc, data))
        self.reject("BUNDLE_CONFLICT", txn.seal_clip, "GLB", "GLB")
        binary.write_bytes(glb(*textured(True)))
        txn.seal_clip("GLB", "GLB")
        txn.abort()


if __name__ == "__main__":
    unittest.main()
