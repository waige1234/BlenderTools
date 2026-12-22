"""独立验证八倍源采样的重建误差。"""

from copy import deepcopy
import json
from math import acos, cos, pi, sin, sqrt
import unittest

from exchange_precision_source import compare_rotations, source_metrics
from exchange_rotation_metrics import rotation_metrics
from test_exchange_clip_measure import clip
from test_interval_axes import axes, sample


def _control():
    data = clip()
    snap = sample("TILTED", ticks=256)
    grid = [row for row in snap["samples"] if 6 <= row["frame"] <= 7]
    snap.update(samples=grid, uv=data["snapshot"]["uv"], faces=data["snapshot"]["faces"])
    data["snapshot"] = snap
    for key in ("rig_clips", "mesh_clips"):
        data[key]["items"][0]["key_range"] = [6., 7.]
    normals = {"Root": (0., 0., 1.), "Tip": (0., -5/13, 12/13), "Side": (0., .8, .6)}
    for row in grid:
        pose = row["pose"]
        row.update(root=pose["Root"]["head"], head=pose["Tip"]["head"], tail=pose["Tip"]["tail"])
        for name, angle in axes._motion(row["frame"])[2].items():
            pose[name]["rotation"] = [cos(angle/2), *(x*sin(angle/2) for x in normals[name])]
    return data


class PrecisionSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.control = _control()

    def test_uniform_short_arc_skin_and_existing_metrics(self):
        before = deepcopy(self.control)
        virtual, result = source_metrics(self.control, 6, 7)
        for name, size in (("all", 257), ("on_grid", 9), ("between", 248)):
            row = result[name]
            self.assertEqual(row["frames"], size)
            self.assertEqual(row["peaks"]["skin"]["count"], size*6)
            self.assertEqual(row["peaks"]["rotation"]["count"], size)
            for key in ("tail", "direction", "rotation", "root", "travel", "shape", "skin"):
                self.assertLess(row[key+"_max"], 1e-12)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        receiver = deepcopy(self.control)
        for row in receiver["snapshot"]["samples"]:
            row["received_frame"] = row["frame"]
        self.assertFalse(rotation_metrics(virtual, receiver, 6, 7)["issues"])
        self.assertEqual(self.control, before)

    def test_missing_speed_change_cannot_leak_into_reconstruction(self):
        source = deepcopy(self.control)
        rows = source["snapshot"]["samples"]
        # 瞬时减速，1/32 帧时刻只到 1/64 帧的姿势，保持原八倍网格不动。
        rows[8] = dict(rows[4], frame=rows[8]["frame"])
        virtual, result = source_metrics(source, 6, 7)
        self.assertEqual(virtual, source_metrics(self.control, 6, 7)[0])
        group = result["between"]
        self.assertAlmostEqual(group["shape_max"], .8125/8)
        self.assertAlmostEqual(group["rotation_max"], pi/24)
        self.assertAlmostEqual(group["direction_max"], pi/24)
        self.assertAlmostEqual(group["root_max"], .01*.875*(1+.25+.0625)**.5/8)
        for key in ("rotation", "direction", "tail", "root", "travel", "shape", "skin"):
            self.assertLess(result["on_grid"][key+"_max"], 1e-12)
            self.assertEqual(group["peaks"][key]["frame"], 6+1/32)

    def test_linear_euler_components_do_not_give_a_single_spherical_arc(self):
        source = deepcopy(self.control)
        rows = source["snapshot"]["samples"]
        # 在首个八倍区间内，另给 Tip 指定先绕世界 X 再绕 Z 各转 90° 的完整旋转。
        # 单看旋转通道，检查重建是否把原来的分量匀速路径错当成球面短弧。
        for i, row in enumerate(rows):
            t = min(i/32, 1.)
            c, s = cos(t*pi/4), sin(t*pi/4)
            row["pose"]["Tip"]["rotation"] = [c*c, c*s, s*s, c*s]
        virtual, result = source_metrics(source, 6, 7)
        mid = virtual["snapshot"]["samples"][16]["pose"]["Tip"]["rotation"]
        expected = [sqrt(3)/2]+[sqrt(3)/6]*3
        for x, y in zip(mid, expected):
            self.assertAlmostEqual(x, y)
        actual = rows[16]["pose"]["Tip"]["rotation"]
        self.assertAlmostEqual(result["between"]["rotation_max"], 2*acos(sum(a*b for a, b in zip(actual, expected))))
        self.assertLess(result["on_grid"]["rotation_max"], 1e-12)

    def test_sign_and_roll(self):
        receiver = deepcopy(self.control)
        rows = receiver["snapshot"]["samples"]
        for i, row in enumerate(rows):
            row["received_frame"] = row["frame"]*2
            if i % 64 == 0:
                tip = row["pose"]["Tip"]
                tip["rotation"] = [-v for v in tip["rotation"]]
        _, stats = source_metrics(receiver, 6, 7)
        self.assertLess(stats["all"]["rotation_max"], 1e-12)
        # 纯扭转，先绕倾斜静止骨的局部 Y 旋转，再应用既有姿势。骨尾读数相同。
        tip = rows[1]["pose"]["Tip"]
        w, _, y, z = tip["rotation"]
        u, v = sin(.2)*12/13, sin(.2)*5/13
        tip["rotation"] = [w*cos(.2), y*v-z*u, y*cos(.2)+w*u, z*cos(.2)+w*v]
        errors = compare_rotations(self.control, receiver)
        self.assertLess(errors["on_grid"]["max"], 1e-12)
        self.assertAlmostEqual(errors["between"]["max"], .4)
        self.assertEqual(errors["all"]["frame"], 6+1/256)
        self.assertEqual(errors["all"]["received_frame"], 12+1/128)
        self.assertLess(rotation_metrics(self.control, receiver, 6, 7)["all"]["direction_max"], 1e-12)

    def test_bad_inputs(self):
        for mutate in (lambda s: s["samples"].pop(),
                       lambda s: s["samples"][2].update(frame=6.),
                       lambda s: s["samples"][32]["pose"]["Tip"].update(rotation=[0., 1., 0., 0.]),
                       lambda s: s["samples"][7]["pose"]["Tip"].update(rotation=[1., 0., float("nan"), 0.]),
                       lambda s: s["samples"][0]["pose"]["Side"].pop("rotation"),
                       lambda s: s["weights"][2].update(Root=.1),
                       lambda s: s["samples"][2]["vertices"][0].append(0)):
            bad = deepcopy(self.control)
            mutate(bad["snapshot"])
            with self.assertRaises(ValueError):
                source_metrics(bad, 6, 7)
        for start, end in ((6, 6), (True, 7), (6., 7)):
            with self.assertRaises(ValueError):
                source_metrics(self.control, start, end)
        bad = deepcopy(self.control)
        for row in bad["snapshot"]["samples"]:
            row["received_frame"] = 6.
        with self.assertRaisesRegex(ValueError, "未递增"):
            compare_rotations(self.control, bad)
