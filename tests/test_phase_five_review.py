"""收尾复核的离线保护条件。"""
import copy
import importlib.machinery
import importlib.util
from pathlib import Path
import sys
import tempfile
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.review_phase_five import compare_sources, raster
from tools.run_cascadeur_exchange_test import copy_fixture, identity
from tools.run_image_exchange_test import png


def receiver():
    spec = importlib.util.spec_from_file_location("receiver", Path(__file__).with_name("cascadeur_receiver.py"))
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, csc=SimpleNamespace(), CascadeurTools=SimpleNamespace()):
        spec.loader.exec_module(module)
    return module


class Review(unittest.TestCase):
    def test_timing_helper_with_another_tools_namespace(self):
        from tools import run_dependency_test
        from tools.run_exchange_test import _helper
        # 直接运行脚本时，外部工具库也可能带有名为 tools 的目录。
        empty = importlib.util.module_from_spec(importlib.machinery.ModuleSpec('tools', None, is_package=True))
        with patch.dict(sys.modules, tools=empty, run_dependency_test=run_dependency_test):
            sys.modules.pop("tools.run_dependency_test", None)
            self.assertIs(_helper("exchange_clip_timing").files, run_dependency_test)

    def test_insertion_position(self):
        locate = receiver().locate
        for index in range(3):
            pages = ["a", "b"]
            pages.insert(index, "c")
            self.assertEqual(locate(["a", "b"], pages), index)

    def test_changed_tabs(self):
        locate = receiver().locate
        for pages in ("", "ab", "bc", "aba", "abcx", "acx", "bac"):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                locate(list("ab"), list(pages))
        with self.assertRaises(ValueError):
            locate(list("aa"), list("aac"))

    def test_tab_snapshot(self):
        m = receiver()
        tabs = ["a", "b"]
        def describe(view):
            return dict(name="private-"+view)
        m.ct.Scene = SimpleNamespace(info=describe, selection=describe)
        m.ct.Timeline = SimpleNamespace(info=describe, layers=describe)
        now = dict(pid=3, play={"fps": 30})
        a = m.workspace(tabs, "b", now)
        self.assertNotIn("private", str(a))
        self.assertEqual(a["active"], 1)
        self.assertNotEqual(a, m.workspace(tabs, "a", now))
        with self.assertRaises(ValueError):
            m.workspace(["a", "a"], "a", now)

    def test_render_comparison(self):
        self.assertNotEqual(raster(png((0, 0, 255))), raster(png((255, 0, 0))))
        with self.assertRaises(RuntimeError):
            raster(png((255, 0, 0))[:-1])

    def test_copy_and_refuse_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root/"assets").mkdir()
            cases = {}
            for n in ("gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30"):
                p = root/"assets"/(n+".fbx")
                p.write_bytes(n.encode())
                cases[n] = dict(file=identity(p))
            data = dict(ok=True, format="FBX", cases=cases, source_preserved=True)
            (root/"export.json").write_text(json.dumps(data), encoding="utf8")
            out = copy_fixture(root, root/"copy")
            compare_sources(data, json.loads((out/"export.json").read_bytes()))
            with self.assertRaises(FileExistsError):
                copy_fixture(root, out)
            p.write_bytes(b"changed")
            with self.assertRaises(RuntimeError):
                copy_fixture(root, root/"other")

    def test_source_identity(self):
        cases = {n: dict(file=dict(sha256=n, inode=1), reference=[1, 2])
                 for n in ("gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30")}
        left = dict(ok=True, source_preserved=True, cases=cases)
        right = copy.deepcopy(left)
        right["cases"]["gauge"]["file"]["inode"] = 5
        compare_sources(left, right)
        for field in ("missing", "changed", "reference", "dirty"):
            bad = copy.deepcopy(right)
            if field == "missing":
                bad["cases"].pop("dense30")
            elif field == "changed":
                bad["cases"]["half24"]["file"]["sha256"] = "different"
            elif field == "reference":
                bad["cases"]["zero24"]["reference"][0] = 8
            else:
                bad["source_preserved"] = False
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                compare_sources(left, bad)
