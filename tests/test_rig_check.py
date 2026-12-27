"""角色规则预检及稀疏权重、场景外绑定、样本截断和失败传播。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from test_bindings import Groups, modifier
from test_queries import block, geometry, instance, LayerObjects
from test_weights import vertex


class RigChecks(unittest.TestCase):
    def setUp(self):
        root = NS(name="A", parent=None, use_deform=True, use_connect=False)
        child = NS(name="B", parent=root, use_deform=True, use_connect=True)
        self.rig = instance("Rig", 1, block("Skeleton", 2, bones=[child, root], pose_position="POSE",
                                            is_editmode=False))
        self.rig.type = "ARMATURE"
        self.mesh = instance("Skin", 3, geometry(4, 1))
        self.mesh.use_dynamic_topology_sculpting = False
        self.mesh.vertex_groups = Groups([NS(index=i, name=n, lock_weight=i == 0)
                                          for i, n in enumerate(("A", "B", "Mask"))])
        self.mesh.data.vertices = [vertex(0, [(0, 0), (2, 1)]), vertex(1, [(1, .75)]),
                                   vertex(2, [(0, .25), (1, .75)]), vertex(3, [(0, .5), (1, .75)])]
        self.mod = modifier("Skin", self.rig)
        self.mesh.modifiers = [self.mod]
        self.objects = LayerObjects([self.mesh, self.rig])
        scene = block("Scene", 5, objects=self.objects, unit_settings=NS(system="METRIC", scale_length=.125))
        self.context = NS(scene=scene, mode="OBJECT", view_layer=NS(objects=self.objects))
        host = NS(context=self.context, data=NS(objects=list(self.objects)))
        modules = patch.dict(sys.modules, bpy=host)
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **args):
        reply = bt.rig_check(**args)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, code="INVALID_ARGUMENT", **args):
        self.assertEqual(bt.rig_check(**args)["error"]["code"], code)

    def test_help(self):
        info = bt.help("rig_check")
        self.assertIn("rig_check", bt.help("start_task")["allowed_steps"])
        self.assertTrue(info["read_only"] and info["batch"] and not info["writes_files"])
        info["rule_groups"]["binding"].clear()
        self.assertEqual(self.read()["rules"]["min_bindings"], 1)

    def test_bad_values(self):
        for k, v in [("uid", True), ("offset", -1), ("limit", 0), ("sample_limit", 101),
                     ("scale_tolerance", float("nan")), ("scale_tolerance", True), ("tolerance", 1),
                     ("tolerance", -.1), ("max_influences", True), ("max_influences", 0)]:
            self.error(**{k: v})

    def test_policy(self):
        for rules in [[], {2: 1}, dict(abc=0), dict(unit_system="SI"), dict(root_name=" "),
                      dict(unit_scale=True), dict(unit_scale=0), dict(unit_scale=float("inf")),
                      dict(max_unbound=1.2), dict(min_bindings=2), dict(max_roots=0), dict(max_depth=-1),
                      dict(root_name="\ud800"), dict.fromkeys(self.read()["rules"])]:
            self.error(rules=rules)
        bad = [dict(tool="rig_check"), dict(tool="rig_check", args=dict(tolerance=2))]
        self.assertEqual(bt.batch(bad)["completed"], 0)
        self.assertEqual(bt.start_task(run_id="bad", steps=bad)["error"]["code"], "INVALID_ARGUMENT")

    def test_units_are_scene_scoped(self):
        rules = dict(unit_system="IMPERIAL", unit_scale=.25)
        r = self.read(rules=rules, scale_tolerance=.125)
        self.assertEqual(r["violations"]["units"], 1)
        self.assertEqual(self.read(uid=1, rules=rules)["failed_objects"], 0)
        self.assertFalse(self.read(uid=1, rules=rules)["passed"])

    def test_root_and_depth(self):
        r = self.read(uid=1, rules=dict(root_name="A", max_depth=1))
        self.assertTrue(r["passed"])
        self.assertEqual(r["items"][0]["metrics"]["depth"], 1)
        self.rig.data.bones[0].parent = None
        r = self.read(uid=1, rules=dict(root_name="A"), sample_limit=1)
        self.assertEqual(r["violations"]["hierarchy"], 2)
        self.assertTrue(r["items"][0]["roots_truncated"])

    def test_overlap(self):
        r = self.read(uid=3, max_influences=1, sample_limit=1)
        w = r["items"][1]["bindings"][0]["weights"]
        self.assertEqual(w["issues"]["unbound"]["indices"], [0])
        self.assertEqual(w["issues"]["sum_anomalies"], dict(count=2, indices=[1], truncated=True))
        self.assertEqual(w["metrics"]["over_limit"], 2)
        self.assertEqual(w["metrics"]["affected"], 4)
        self.assertEqual(r["violations"]["weights"], 3)
        self.assertTrue(self.read(tolerance=.25, rules=dict(max_unbound=1))["passed"])

    def test_multiple_targets_and_truncation(self):
        self.mesh.modifiers.append(modifier("Other", self.rig))
        r = self.read(sample_limit=1)
        self.assertTrue(r["items"][1]["bindings_truncated"])
        self.assertEqual(r["violations"]["weights"], 4)
        self.assertEqual(r["violations"]["binding"], 1)
        self.assertEqual(r["total"], 2)

    def test_external_target(self):
        self.objects.remove(self.rig)
        r = self.read(uid=3)
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["items"][0]["metrics"]["external"], 1)
        self.assertEqual(r["items"][0]["inspected_bindings"], 1)

    def test_mask_reference(self):
        self.mod.vertex_group = "Absent"
        self.assertEqual(self.read()["items"][1]["metrics"]["missing_masks"], 1)
        self.mod.vertex_group = "Mask"
        self.assertEqual(self.read()["violations"]["binding"], 0)

    def test_no_target(self):
        self.mod.object = None
        r = self.read(uid=3)
        self.assertEqual(r["violations"]["weights"], 0)
        self.assertEqual(r["items"][0]["metrics"]["unavailable"], 1)
        self.assertIsNone(r["items"][0]["bindings"][0]["weights"])

    def test_full_digest(self):
        a = self.read(limit=1)
        self.assertEqual(a["report_digest"], self.read(offset=2)["report_digest"])
        self.mesh.data.vertices[-1].groups[0].weight = .625
        b = self.read(limit=1)
        self.assertEqual(a["items"], b["items"])
        self.assertNotEqual(a["report_digest"], b["report_digest"])

    def test_unreadable_data(self):
        self.error("NOT_FOUND", uid=9)
        self.mesh.data.vertices[-1].groups[0].weight = float("nan")
        self.error("INVALID_WEIGHT", limit=1)
        self.context.mode = "EDIT_MESH"
        self.error("WRONG_MODE")

    def test_empty(self):
        self.objects.clear()
        self.assertIsNone(self.read()["passed"])
        self.assertEqual(self.read(rules=dict(unit_scale=1))["status"], "FAIL")
