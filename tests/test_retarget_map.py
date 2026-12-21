"""静止骨架映射。检查精确骨名、祖先闭合、参考旋转和骨长比例。"""

from copy import deepcopy
import json
from math import cos, radians, sin
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._retarget_map import analyze


def bone(parent=None, head=(0, 0, 0), length=1, angle=0, roll=0, deform=True):
    # 绕 Z 调方向，再绕骨骼局部 Y 轴改变滚转角。
    c, s = cos(radians(angle)), sin(radians(angle))
    u, v = cos(radians(roll)), sin(radians(roll))
    x, y, z = head
    matrix = [[c*u, -s, c*v, x], [s*u, c, s*v, y], [-v, 0, u, z], [0, 0, 0, 1]]
    return dict(parent=parent, connected=parent is not None, deform=deform, head=list(head),
                tail=[x-s*length, y+c*length, z], matrix=matrix)


def pair(a, b):
    return dict(source=a, target=b)


class RetargetMapTests(unittest.TestCase):
    def setUp(self):
        self.source = {"Root": bone(length=2), "手.L": bone("Root", (0, 2, 0))}
        self.target = {"Base": bone(length=4), "Arm": bone("Base", (0, 4, 0), length=2)}
        self.mapping = [pair("手.L", "Arm"), pair("Root", "Base")]
        self.supports = [dict(bone="手.L", point="TAIL")]

    def read(self, root="Root", scale_bone=None):
        result = analyze(self.source, self.target, self.mapping, root, self.supports, scale_bone)
        self.assertEqual(len(result["items"]), len(self.mapping))
        self.assertEqual([row["source"] for row in result["items"]], [p["source"] for p in self.mapping])
        for row in result["items"]:
            self.assertTrue(set(row["blockers"]) <= set(result["blockers"]))
            self.assertTrue(set(row["warnings"]) <= set(result["warnings"]))
        json.dumps(result, allow_nan=False)
        return result

    def test_uniform_proportions_and_reversed_input_order(self):
        saved = deepcopy((self.source, self.target, self.mapping, self.supports))
        result = self.read()
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["warnings"], ["LENGTH_DIFFERENCE"])
        self.assertEqual((result["mapped_total"], result["valid_total"], result["scale"]), (2, 2, 2))
        self.assertEqual((result["scale_method"], result["root"], result["target_root"]), ("MEDIAN", "Root", "Base"))
        self.assertEqual((result["source_coverage"], result["target_coverage"]), (1, 1))
        self.assertEqual(result["supports"], [dict(bone="手.L", point="TAIL", target="Arm", blockers=[])])
        arm, root = result["items"]
        self.assertEqual((arm["source_depth"], root["target_depth"], arm["ratio"]), (1, 0, 2))
        self.assertEqual((arm["head_distance"], arm["tail_distance"]), (2, 3))
        self.assertEqual((arm["source_parent"], arm["target_parent"]), ("Root", "Base"))
        arm["source_head"][1] = -1
        self.assertEqual((self.source, self.target, self.mapping, self.supports), saved)

    def test_scale_selection_and_nonuniform_lengths(self):
        self.target["Arm"] = bone("Base", (0, 4, 0), length=3, deform=False)
        result = self.read()
        self.assertEqual((result["ratio_min"], result["ratio_max"], result["scale"]), (2, 3, 2.5))
        self.assertIn("NON_UNIFORM_SCALE", result["warnings"])
        self.assertIn("DEFORM_MISMATCH", result["items"][0]["warnings"])
        chosen = self.read(scale_bone="手.L")
        self.assertEqual((chosen["scale_method"], chosen["scale"], chosen["blockers"]), ("BONE", 3, []))
        self.assertIn("NON_UNIFORM_SCALE", chosen["items"][1]["warnings"])
        invalid = self.read(scale_bone="Arm")
        self.assertIn("INVALID_SCALE_BONE", invalid["blockers"])
        self.assertIsNone(invalid["scale"])

    def test_rotation_relative_to_parent_and_roll(self):
        self.target["Base"] = bone(length=4, angle=90)
        self.target["Arm"] = bone("Base", self.target["Base"]["tail"], length=2, angle=90)
        arm, root = self.read()["items"]
        self.assertAlmostEqual(root["rest_angle_deg"], 90)
        self.assertAlmostEqual(arm["armature_angle_deg"], 90)
        self.assertAlmostEqual(arm["direction_angle_deg"], 90)
        self.assertAlmostEqual(arm["rest_angle_deg"], 0)
        self.assertNotIn("REST_ORIENTATION", arm["warnings"])
        self.target["Arm"] = bone("Base", self.target["Base"]["tail"], length=2, angle=90, roll=180)
        arm = self.read()["items"][0]
        self.assertAlmostEqual(arm["rest_angle_deg"], 180)
        self.assertIn("REST_ORIENTATION", arm["warnings"])
        self.assertIn("DIRECTION_DIFFERENCE", arm["warnings"])

    def test_roll_only_and_float_noise(self):
        self.target["Arm"] = bone("Base", (0, 4, 0), length=2, roll=-33)
        result = self.read()
        arm = result["items"][0]
        self.assertAlmostEqual(arm["direction_angle_deg"], 0)
        self.assertAlmostEqual(arm["rest_angle_deg"], 33)
        self.assertFalse(result["blockers"])
        self.target["Arm"] = bone("Base", (0, 4, 0), length=2.0000005, angle=0.00001)
        self.target["Arm"]["matrix"][0][0] += 1e-7
        result = self.read()
        self.assertEqual(result["warnings"], ["LENGTH_DIFFERENCE"])
        self.assertFalse(result["blockers"])

    def test_root_and_disconnected_offsets_in_parent_axes(self):
        self.source["手.L"] = bone("Root", (1, 2, 0))
        self.target["Base"] = bone(head=(3, 0, 0), length=4, angle=90)
        self.target["Arm"] = bone("Base", (-1, 2, 0), length=2, angle=90)
        self.source["手.L"]["connected"] = self.target["Arm"]["connected"] = False
        arm, root = self.read()["items"]
        self.assertEqual((root["offset_space"], root["rest_offset"]), ("ARMATURE", 3))
        self.assertIn("REST_OFFSET", root["warnings"])
        self.assertEqual(arm["offset_space"], "PARENT")
        self.assertAlmostEqual(arm["rest_offset"], 0)
        self.assertNotIn("REST_OFFSET", arm["warnings"])
        self.target["Arm"]["head"][1] += 0.5
        self.target["Arm"]["tail"][1] += 0.5
        arm = self.read()["items"][0]
        self.assertAlmostEqual(arm["rest_offset"], 0.5)
        self.assertIn("REST_OFFSET", arm["warnings"])
        self.assertFalse(arm["blockers"])

    def test_partial_mapping_is_allowed_without_required_branches(self):
        self.source["Extra"] = bone()
        self.target["Foot"] = bone("Base", (0, 4, 0))
        self.target["Finger"] = bone("Arm", (0, 6, 0))
        result = self.read()
        self.assertEqual(result["unmapped_source"], ["Extra"])
        self.assertEqual(result["unmapped_target"], ["Foot", "Finger"])
        self.assertEqual((result["source_coverage"], result["target_coverage"]), (2/3, 0.5))
        self.assertIn("PARTIAL_MAPPING", result["warnings"])
        self.assertFalse(result["blockers"])
        self.supports.append(dict(bone="Extra", point="HEAD"))
        self.assertIn("INVALID_SUPPORT", self.read()["blockers"])

    def test_duplicates_and_exact_names(self):
        self.mapping.extend([pair("手.L", "Arm"), pair("root", "base")])
        result = self.read()
        self.assertTrue({"DUPLICATE_SOURCE", "DUPLICATE_TARGET", "MISSING_SOURCE", "MISSING_TARGET",
                         "INVALID_SUPPORT"} <= set(result["blockers"]))
        self.assertEqual((result["mapped_total"], result["scale"]), (1, 2))
        for index in (0, 2):
            self.assertIn("DUPLICATE_SOURCE", result["items"][index]["blockers"])
            self.assertIn("DUPLICATE_TARGET", result["items"][index]["blockers"])
        self.target = deepcopy(self.source)
        self.mapping = [pair(name, name) for name in self.source]
        result = self.read()
        self.assertFalse(result["blockers"] or result["warnings"])
        self.assertTrue(all(row["same_name"] for row in result["items"]))

    def test_ancestor_closure_and_support_chain(self):
        self.source["Tip"] = bone("手.L", (0, 3, 0))
        self.target["End"] = bone("Arm", (0, 6, 0))
        self.mapping[0] = pair("Tip", "End")
        self.supports[0]["bone"] = "Tip"
        result = self.read()
        self.assertIn("UNMAPPED_ANCESTOR", result["items"][0]["blockers"])
        self.assertIn("INVALID_SUPPORT", result["blockers"])
        self.mapping.append(pair("手.L", "Arm"))
        self.target["Arm"]["connected"] = False
        result = self.read()
        self.assertIn("CONNECTION_MISMATCH", result["blockers"])
        self.assertIn("INVALID_ANCESTOR", result["items"][0]["blockers"])
        self.assertIn("INVALID_SUPPORT", result["supports"][0]["blockers"])
        self.assertEqual(result["valid_total"], 1)

    def test_wrong_parent_or_root(self):
        self.target["Extra"] = bone("Base", (0, 4, 0))
        self.target["Arm"] = bone("Extra", (0, 5, 0), length=2)
        result = self.read()
        self.assertIn("PARENT_MISMATCH", result["blockers"])
        self.assertIn("UNMAPPED_ANCESTOR", result["blockers"])
        self.assertIn("INVALID_ROOT", self.read(root="手.L")["blockers"])
        self.assertIn("INVALID_ROOT", self.read(root="Missing")["blockers"])
        self.target["Arm"] = bone()
        self.assertIn("OUTSIDE_ROOT", self.read()["blockers"])

    def test_malformed_rest_and_length(self):
        self.source["手.L"]["tail"] = [0, 2, 0]
        result = self.read()
        self.assertIn("INVALID_LENGTH", result["blockers"])
        self.assertIsNone(result["items"][0]["ratio"])
        self.assertEqual(result["scale"], 2)
        self.target["Base"]["matrix"][0][0] = -1
        self.target["Arm"]["head"] = [float("nan"), 1, 0]
        result = self.read()
        self.assertIn("INVALID_REST", result["blockers"])
        self.assertIsNone(result["scale"])
        self.assertIsNone(result["items"][0]["target_head"])

    def test_cycle_and_broken_connection(self):
        self.target["Arm"]["head"][1] = 4.25
        self.assertIn("BROKEN_CONNECTION", self.read()["blockers"])
        self.source["Root"]["parent"] = "手.L"
        self.assertIn("INVALID_HIERARCHY", self.read()["blockers"])
        self.source["Root"]["parent"] = "Lost"
        self.assertIn("INVALID_HIERARCHY", self.read()["blockers"])

    def test_deep_chain_and_timeout(self):
        names = [str(i) for i in range(1050)]
        self.source = {name: bone(names[i-1] if i else None, (0, i, 0)) for i, name in enumerate(names)}
        self.target = dict(reversed(self.source.items()))
        self.mapping = [pair(name, name) for name in reversed(names)]
        self.supports = [dict(bone=names[-1], point="TAIL")]
        result = self.read(root=names[0])
        self.assertFalse(result["blockers"])
        self.assertEqual(result["items"][0]["target_depth"], len(names)-1)
        with self.assertRaises(QueryError) as exc, time_budget(1e-20):
            self.read(root=names[0])
        self.assertEqual(exc.exception.code, "TIMEOUT")
