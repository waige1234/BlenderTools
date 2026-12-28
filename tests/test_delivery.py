"""独立合成输入，核对交付边界、字节、执行证据和比较条件。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import audit_delivery as audit
from tools import delivery_metrics as spec
from tools import delivery_scope as scope


def package():
    return {"BlenderTools/__init__.py": b"from . import query\n",
            "BlenderTools/__main__.py": b"from .query import run\n",
            "BlenderTools/query.py": b"import json, bpy, bmesh\ndef run(): pass\n",
            "docs/TEST.md": b"ok", "tools/audit.py": b"import unreal\n"}


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.files = package()
        self.manifest = scope.inventory(self.files)

    def test_dependencies_separate(self):
        self.assertEqual(self.manifest["standard"], ["json"])
        self.assertEqual(self.manifest["host"], ["bmesh", "bpy"])
        self.assertEqual(self.manifest["development_imports"]["tools"], ["unreal"])
        self.assertEqual(self.manifest["counts"]["runtime"], 3)

    def test_public_license_is_not_runtime_code(self):
        files = dict(self.files, LICENSE=b"License text")
        manifest = scope.inventory(files)
        self.assertEqual(manifest["files"]["LICENSE"]["role"], "metadata")
        self.assertEqual(manifest["counts"]["runtime"], self.manifest["counts"]["runtime"])
        with self.assertRaises(ValueError):
            scope.classify("BlenderTools/LICENSE")

    def test_bad_names(self):
        for name in (".local/raw.py", "BlenderTools/../secret.py", "docs/BLENDER_MEMORY.md",
                     "BlenderTools/aux.py", "BlenderTools/.env", "a.blend", "tools/a.py:extra",
                     "BlenderTools\\a.py", "/README.md", "tests/out.log", "Extensions/py.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                scope.classify(name)

    def test_case_collision(self):
        with self.assertRaisesRegex(ValueError, "case collision"):
            scope.inventory(dict(self.files, **{"BlenderTools/Query.py": b""}))

    def test_text_screen(self):
        for raw in (b"\0", b"Z:" + b"/users/example/file", b"api_key" + b"='synthetic_example'"):
            self.files["docs/TEST.md"] = raw
            with self.assertRaises(ValueError):
                scope.inventory(self.files)

    def test_dependency_rejection(self):
        for script in (b"import other_dependency", b"from . import missing", b"from ..tests import x",
                       b"from .missing import y", b"__import__('sample')"):
            self.files["BlenderTools/query.py"] = script
            with self.subTest(script=script), self.assertRaises(ValueError):
                scope.inventory(self.files)

    def test_no_overwrite(self):
        with patch.object(audit, "git_sources", return_value=("tree", self.files)):
            with self.assertRaises(FileExistsError):
                audit.run(self.root)
        self.assertFalse(list(self.root.iterdir()))

    def test_repeatable_zip_and_extra_file(self):
        scope.write_runtime(self.root, self.files, self.manifest)
        first = scope.verify_runtime(self.root, self.manifest)
        other = self.root/"other"
        other.mkdir()
        scope.write_runtime(other, self.files, self.manifest)
        self.assertEqual(first, scope.verify_runtime(other, self.manifest))
        self.assertEqual(first["files"], 3)
        (other/"runtime"/"temp").touch()
        with self.assertRaisesRegex(ValueError, "residue"):
            scope.verify_runtime(other, self.manifest)

    def test_unpacked_change(self):
        scope.write_runtime(self.root, self.files, self.manifest)
        (self.root/"runtime"/"BlenderTools"/"query.py").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "content"):
            scope.verify_runtime(self.root, self.manifest)

    def test_zip_only_change(self):
        scope.write_runtime(self.root, self.files, self.manifest)
        with ZipFile(self.root/"runtime.zip", "a") as z:
            z.writestr("tests/extra.py", b"")
        with self.assertRaisesRegex(ValueError, "membership"):
            scope.verify_runtime(self.root, self.manifest)

    def test_tree_mismatch(self):
        audit.save(self.root/audit.REPORT, dict(tree="old"))
        with patch.object(audit, "git_sources", return_value=("new", self.files)):
            with self.assertRaisesRegex(ValueError, "snapshot"):
                audit.review(self.root)


def sample(uid=7):
    page = dict(total=1, offset=0, limit=8, next_offset=None, truncated=False)
    data = [
        dict(scene="Scene", layer="ViewLayer", frame=1, mode="OBJECT", types=dict(MESH=1, CAMERA=1, LIGHT=1)),
        dict(scope="SCENE", **page, items=[dict(name="Cube", type="MESH", data="Cube")]),
        dict(vertices=8, edges=12, polygons=6, users=1, shared=False,
             objects=dict(**page, items=[dict(name="Cube", uid=uid, library_uid=None)])),
    ]
    rows = []
    for i in range(spec.ROUNDS):
        for k in spec.order(i):
            reply = spec.envelopes(data, k)
            rows.append(dict(round=i, route=k, digest=spec.digest(reply), bytes=sum(len(spec.encode(x)) for x in reply),
                             ns=(i+1)*1000, encode_ns=1000))
    return [dict(count=1, before={"frame": 1}, after={"frame": 1}, steps=spec.workload(1), data=data, records=rows)]


@patch.object(spec, "SIZES", (1,))
class MetricTests(unittest.TestCase):
    def test_metrics(self):
        a, b = (spec.review_samples(sample(uid))["1"] for uid in (7, 88))
        self.assertNotEqual(a["digest"], b["digest"])
        self.assertEqual(a["semantic"], b["semantic"])
        rows = a["routes"]
        self.assertEqual(rows["rna"]["median_us"], 12.5)
        self.assertEqual(rows["batch"]["worst_us"], 24)
        self.assertGreater(rows["batch"]["bytes"], rows["call"]["bytes"])

    def test_record_drift(self):
        for key, value in (("round", 2), ("route", "batch"), ("bytes", 1), ("digest", ""), ("ns", 0),
                           ("encode_ns", True)):
            s = sample()
            s[0]["records"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                spec.review_samples(s)

    def test_wrong_page_state_or_owner(self):
        for key, value in (("after", {}), ("steps", spec.workload(65))):
            s = sample()
            s[0][key] = value
            with self.assertRaises(ValueError):
                spec.review_samples(s)
        with self.assertRaisesRegex(ValueError, "owner ids"):
            spec.review_samples(sample(0))

    def test_reject_missing_workload(self):
        with self.assertRaises(ValueError):
            spec.review_samples([])
