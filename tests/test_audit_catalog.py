"""使用合成清单验证离线比较和命令行退出码。"""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tools import audit_catalog


def entry(name, signature="{}"):
    return {"name": name, "input": signature}


class CatalogTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.old = Path(directory.name) / "before.json"
        self.new = Path(directory.name) / "after.json"
        self.write(self.old, [entry("read"), entry("check")])

    @staticmethod
    def write(path, entries):
        path.write_text(json.dumps({"entries": entries}), encoding="utf-8")

    def run_cli(self, expected):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", audit_catalog.__file__, self.old, self.new],
            capture_output=True, encoding="utf-8", timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected == 2:
            self.assertFalse(result.stdout)
            self.assertTrue(result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            return
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def test_order_metadata_and_bom(self):
        data = {"entries": [dict(entry("check"), cli=False), entry("read")], "version": 2}
        self.new.write_text(json.dumps(data), encoding="utf-8-sig")
        report = self.run_cli(0)
        self.assertEqual(report["counts"]["unchanged"], 2)
        for key in ("added", "removed", "input_changed"):
            self.assertEqual(report[key], [])
            self.assertEqual(report["counts"][key], 0)

    def test_differences_and_counts(self):
        self.write(self.new, [entry("z"), entry("read", "{ id: string; }"), entry("a")])
        self.assertEqual(self.run_cli(1), {
            "added": ["a", "z"], "removed": ["check"], "input_changed": ["read"],
            "counts": {"before": 2, "after": 3, "added": 2, "removed": 1,
                       "input_changed": 1, "unchanged": 0},
        })

    def test_signature_only_change(self):
        self.write(self.new, [entry("check"), entry("read", "{ }")])
        report = self.run_cli(1)
        self.assertEqual(report["input_changed"], ["read"])
        self.assertEqual(report["counts"]["unchanged"], 1)

    def test_invalid_structure_or_fields(self):
        invalid = [None, [], {}, {"entries": []}, {"entries": "read"}, {"entries": {}}]
        for item in (None, 4, [], {}, {"name": "read"}, {"input": "{}"},
                     entry(False), entry(""), entry("  "), entry(" read"),
                     entry("read", None), entry("read", {}), entry("read", " ")):
            invalid.append({"entries": [item]})
        invalid.append({"entries": [entry("same"), entry("same", "other")]})
        for data in invalid:
            with self.subTest(data=data):
                self.new.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    audit_catalog.read_catalog(self.new)

    def test_malformed_json_and_duplicates(self):
        for data in ('{', '{"entries": [], "entries": [{"name": "x", "input": "{}"}]}',
                     '{"entries": [{"name": "x", "name": "y", "input": "{}"}]}',
                     '{"entries": [{"name": "x", "input": "{}", "extra": NaN}]}'):
            with self.subTest(data=data):
                self.new.write_text(data, encoding="utf-8")
                with self.assertRaises(ValueError):
                    audit_catalog.read_catalog(self.new)

    def test_missing_or_invalid_file(self):
        self.run_cli(2)
        self.new.write_bytes(b"\xff")
        self.run_cli(2)
        self.write(self.new, [entry("read")])
        self.write(self.old, [])
        self.run_cli(2)


if __name__ == "__main__":
    unittest.main()
