"""跨角色入口的参数冻结、只读边界、样本身份与失效检查。"""

from copy import deepcopy
import json
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _retarget as query
from BlenderTools import _retarget_values as values
from BlenderTools._core import QueryError
from test_retarget_motion import side, Z


def args(**overrides):
    pairs = [dict(source="根", target="Base"), dict(source="脚.L", target="Toe")]
    return dict(dict(source_uid=1, target_uid=2, mapping=pairs, root="根",
                     supports=[dict(bone="脚.L", point="TAIL")]), **overrides)


def reference():
    a = side(supports=[[0, 1, 0]])
    b = side(axes=Z, size=2, supports=[[-2, 0, 0]])
    return values.sample("a"*64, 1, 1.5, a, b, 1)


def plan():
    return dict(ready=True, binding_id="a"*64, root="根", target_root="Base",
                warnings=[], frame=2.5, fps=30, fps_base=1.001, scale=1.5,
                supports=[dict(bone="脚.L", point="TAIL", target="Toe", blockers=[])])


class API(unittest.TestCase):
    def test_discovery_and_no_host(self):
        self.assertEqual({r["name"] for r in bt.catalog("retarget")},
                         {"plan_retarget", "retarget_motion", "plan_retarget_transfer", "plan_support_edit"})
        with patch.dict(sys.modules, {"bpy": None}):
            for tool in ("plan_retarget", "retarget_motion"):
                info = bt.help(tool)
                self.assertTrue(info["batch"] and info["read_only"])
                self.assertEqual(info["support_points"], ["HEAD", "TAIL"])
                self.assertEqual(info["motion_space"], "WORLD")
                self.assertEqual(bt.call(tool, **info["example"]["args"])["error"]["code"], "NO_HOST")
        self.assertNotIn("plan_retarget", bt.PLANNERS)
        self.assertEqual(bt.model(plan=dict(args=dict(action="RETARGET")))["error"]["code"], "INVALID_ARGUMENT")

    def test_invalid_preflight_short_circuits_batch(self):
        point = dict(bone="Tip", point="TAIL")
        bad = (dict(source_uid=0), dict(source_uid=True), dict(target_uid=1), dict(target_uid=2.0),
               dict(root=None), dict(root="\0"), dict(root="\ud800"), dict(scale_bone=False),
               dict(mapping=[]), dict(mapping={}), dict(mapping=[dict(source="Root")]),
               dict(mapping=[dict(source=" ", target="Root")]), dict(mapping=["Root"]),
               dict(supports=None), dict(supports=[dict(point="HEAD")]), dict(supports=[point, point]),
               dict(supports=[dict(point, point="TAIL ")]), dict(supports=[dict(point, bone=1)]),
               dict(supports=[dict(point, bone=str(i)) for i in range(33)]))
        for name in ("plan_retarget", "retarget_motion"):
            extra = ((dict(limit=False), dict(limit=0), dict(limit=101), dict(offset=-1), dict(offset=1.1))
                     if name == "plan_retarget" else (dict(tolerance=False), dict(tolerance=-1), dict(reference={}),
                                                      dict(tolerance=float("nan")), dict(tolerance=float("inf"))))
            for overrides in bad + extra:
                with self.subTest(name=name, overrides=overrides), patch.object(bt, "_read") as read:
                    report = bt.batch([dict(tool="scene"), dict(tool=name, args=args(**overrides))])
                    self.assertEqual((report["phase"], report["failed_index"], report["error"]["code"]),
                                     ("preflight", 1, "INVALID_ARGUMENT"))
                    read.assert_not_called()

    def test_frozen_inputs_and_precise_names(self):
        params = args()
        params["mapping"][1]["source"] = '脚"左\\.L '
        run = query.plan_retarget(**params)
        params["mapping"].clear()
        params["supports"][0]["point"] = "HEAD"
        with patch.object(query, "_read", side_effect=QueryError("STOP", "test")) as read:
            with self.assertRaises(QueryError):
                run()
            spec = read.call_args.args[0]
            self.assertEqual(spec["mapping"][1]["source"], '脚"左\\.L ')
            self.assertEqual(spec["supports"], args()["supports"])

    def test_independent_pages_preserve_blockers(self):
        raw = dict(items=[{}, {"blockers": ["MISSING_TARGET"]}], unmapped_source=["left", "right"],
                   unmapped_target=[], ready=False, blockers=["MISSING_TARGET"])
        with patch.object(query, "_read", side_effect=lambda *_: (deepcopy(raw), None)):
            page = bt.plan_retarget(**args(), limit=1)["data"]
            self.assertEqual(page["items"], [{}])
            self.assertFalse(page["ready"])
            self.assertEqual(page["unmapped_source"]["next_offset"], 1)
            tail = bt.plan_retarget(**args(), offset=2)["data"]
            self.assertEqual((tail["total"], tail["items"], tail["next_offset"]), (2, [], None))
            self.assertEqual(bt.retarget_motion(**args())["error"]["code"], "BLOCKED")

    def test_motion_report_and_frozen_reference(self):
        previous = reference()
        run = query.retarget_motion(**args(), reference=previous)
        previous["target"]["root"][0] = 123
        points = (side([1, 0, 0], supports=[[0, 1, 0]]), side([0, 3, 0], axes=Z, size=2, supports=[[-2, 0, 0]]))
        with patch.object(query, "_read", return_value=(plan(), points)):
            current = run()
            self.assertIsNone(bt.retarget_motion(**args())["data"]["comparison"])
        self.assertEqual(current["sample"]["frame"], 2.5)
        comparison = current["comparison"]
        self.assertEqual(comparison["world_scale"], 3)
        self.assertEqual(comparison["root"]["error"], 0)
        support, = comparison["supports"]
        self.assertEqual((support["status"], support["target"], support["bone"]), ("PLANTED", "Toe", "脚.L"))

    def test_stale_reference(self):
        for changed in (dict(binding_id="b"*64), dict(scale=1)):
            with patch.object(query, "_read", return_value=(dict(plan(), **changed), None)):
                report = bt.retarget_motion(**args(), reference=reference())
                self.assertEqual(report["error"]["code"], "REFERENCE_MISMATCH")


class Samples(unittest.TestCase):
    def test_json_integer_roundtrip(self):
        a = reference()
        b = json.loads(json.dumps(a))
        b["source"]["world"][0][0] = 1
        b["target"]["supports"][0][1] = -0.0
        b["frame"] = 1
        self.assertEqual(values.validate_reference(b, 1), a)

    def test_mutated_or_malformed_reference(self):
        original = reference()
        for k, v in (("binding_id", "a"*63), ("source", []), ("frame", False), ("frame", -1),
                     ("sample_id", ""), ("scale", -1), ("frame", 10**5000), ("scale", float("inf"))):
            with self.assertRaises(QueryError):
                values.validate_reference(dict(original, **{k: v}), 1)
        for key, value in (("supports", []), ("root", [0, 0]), ("world", []), ("rotation", []),
                           ("root", [1, 2, 3]), ("supports", [[1, 0, float("nan")]])):
            data = deepcopy(original)
            data["target"][key] = value
            with self.assertRaises(QueryError):
                values.validate_reference(data, 1)

    def test_coordinate_systems(self):
        self.assertEqual(values.axes(side(axes=Z, size=4)["world"]), (4, Z, None))
        for system, issue in (([[1, 0, 0], [0, 1, 0], [0, 0, 0]], "SINGULAR_TRANSFORM"),
                              ([[1, 0, 0], [0, 2, 0], [0, 0, 1]], "NON_UNIFORM_TRANSFORM"),
                              ([[1, 0, 0], [0, 1, 0], [0, 0, -1]], "MIRRORED_TRANSFORM"),
                              ([[1, .6, 0], [0, .8, 0], [0, 0, 1]], "SHEAR")):
            self.assertEqual(values.axes(system)[2], issue)

    def test_bad_affine_row_or_scaled_rotation(self):
        for kind in ("world", "rotation"):
            data = reference()
            data["source"][kind][-1][-1] = 2
            with self.assertRaises(QueryError):
                values.validate_reference(data, 1)
