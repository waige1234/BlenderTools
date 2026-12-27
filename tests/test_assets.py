"""规则边界、离线预检、全范围分页与共享引用，无需 Blender。"""

from contextlib import nullcontext
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _assets as assets


def block(name, uid, **args):
    return NS(name=name, session_uid=uid, library=None, is_editable=True, override_library=None, **args)


class AssetTests(unittest.TestCase):
    def invalid(self, **args):
        self.assertEqual(bt.asset_check(**args)["error"]["code"], "INVALID_ARGUMENT", args)

    def test_help(self):
        info = bt.help("asset_check")
        self.assertTrue(info["read_only"] and info["batch"] and not info["writes_files"])
        self.assertIn("asset_check", bt.help("start_task")["allowed_steps"])
        self.assertEqual(len(assets._policy(None)), 18)
        info["rule_groups"]["geometry"].clear()
        self.assertEqual(assets._policy(None)["min_faces"], 1)

    def test_invalid_threshold(self):
        for value in (-1, 0.0, True, "12", [], {}, 2**53, float("nan"), float("inf")):
            self.invalid(rules={"max_slots": value})

    def test_invalid_policy(self):
        for rules in (False, [], "policy", {"bogus": 2}, {1: 1}, {"geometry": {}}):
            self.invalid(rules=rules)
        off = dict.fromkeys(assets._policy(None))
        self.invalid(rules=off)
        self.invalid(rules=dict(off, max_outside_loops=0))

    def test_invalid_scope(self):
        for key, value in (("uid", 0), ("uid", True), ("uv_layer", ""), ("uv_layer", 3),
                           ("uv_layer", "u\0v"), ("uv_layer", "\ud800"), ("limit", True),
                           ("offset", False), ("limit", 101), ("epsilon", -1), ("epsilon", float("nan"))):
            self.invalid(**{key: value})

    def test_preflight(self):
        steps = [dict(tool="scene"), dict(tool="asset_check", args=dict(rules=dict(max_vertices=-2)))]
        self.assertEqual(bt.start_task(run_id="bad", steps=steps)["error"]["code"], "INVALID_ARGUMENT")
        result = bt.batch(steps)
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["results"][1]["error"]["code"], "INVALID_ARGUMENT")

    def test_inclusive_thresholds(self):
        policy = dict.fromkeys(assets._policy(None), 1)
        metrics = {k[4:]: 1 for k in policy}
        self.assertEqual(assets._judge(metrics, policy), ([], []))
        for key in policy:
            changed = dict(metrics)
            changed[key[4:]] = 0 if key.startswith("min_") else 2
            failures, skipped = assets._judge(changed, policy)
            self.assertEqual([v["rule"] for v in failures], [key])
            self.assertFalse(skipped)
            self.assertEqual(assets._judge(changed, dict(policy, **{key: None})), ([], []))

    def test_missing_uv(self):
        policy = assets._policy(None)
        metrics = {k[4:]: 0 for k in policy}
        metrics.update(missing_uv=1, faces=1, nonfinite_loops=None, zero_area_faces=None, outside_loops=None)
        failed, skipped = assets._judge(metrics, policy)
        self.assertEqual(failed, [dict(group="uv", rule="max_missing_uv", actual=1, limit=0)])
        self.assertEqual(skipped, ["max_nonfinite_loops", "max_zero_area_faces"])

    def test_empty(self):
        with patch.object(assets, "_host", return_value=(None, block("Scene", 10, objects=[]), None)):
            r = bt.asset_check()["data"]
            self.assertEqual((r["status"], r["passed"], r["items"]), ("EMPTY", None, []))
            self.assertEqual(bt.asset_check(uid=1)["error"]["code"], "NOT_FOUND")

    def test_shared_page(self):
        mat = block("material", 3)
        slot = NS(material=mat, link="DATA")
        mesh = block("shared", 2)
        first = block("A", 4, type="MESH", data=mesh, material_slots=[slot, slot])
        second = block("B", 5, type="MESH", data=mesh, material_slots=[NS(material=None, link="OBJECT")])
        external = block("A", 6, type="CURVE", material_slots=[slot])
        scene = block("Scene", 1, objects=[second, first])
        host = NS(data=NS(objects=[first, second, external]))
        metrics = {k[4:]: 0 for k in assets._policy(None)}
        metrics["faces"] = 1
        rules = dict(max_material_objects=2)
        read = assets.asset_check(rules=rules, limit=1)
        rules["max_material_objects"] = 0
        with patch.object(assets, "_host", return_value=(host, scene, None)), \
                patch.object(assets, "mesh_view", side_effect=lambda *args: nullcontext()), \
                patch.object(assets, "_measure", return_value=(metrics, {0: 1}, "uv")) as measure:
            a = read()
            measure.assert_called_once()
            b = bt.asset_check(offset=1, rules=dict(max_material_objects=2))["data"]
            self.assertEqual(a["report_digest"], b["report_digest"])
            self.assertEqual(a["failed_objects"], 1)
            self.assertEqual(a["status"], "FAIL")
            self.assertTrue(a["items"][0]["passed"])
            self.assertEqual(a["items"][0]["metrics"]["material_objects"], 2)
            self.assertEqual(b["items"][0]["metrics"]["unassigned_faces"], 1)
            self.assertEqual(b["items"][0]["metrics"]["mesh_objects"], 2)
            second.material_slots = []
            c = read()
            self.assertEqual(a["items"], c["items"])
            self.assertNotEqual(a["report_digest"], c["report_digest"])
            self.assertEqual(bt.asset_check(uid=5)["data"]["items"][0]["metrics"]["unassigned_faces"], 1)
