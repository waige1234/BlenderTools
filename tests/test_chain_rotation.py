"""两层关节、近键重合和包络端部裁剪的离线回归。"""

from math import dist, sqrt
from unittest import TestCase

from BlenderTools import _source_refine as model
from BlenderTools._chain_rotation import hierarchy, multiply, relative
from BlenderTools._core import QueryError
from BlenderTools._corner_clock import inspect
from BlenderTools._envelope_ranges import combine


class JointTests(TestCase):
    def setUp(self):
        self.parents = {"r": None, "p": "r", "c": "p"}
        self.heads = {"r": [0, 0, 0], "p": [0, 1, 0], "c": [0, 2, 0]}
        self.rest = {"root": "r", "bones": {
            "r": dict(head=self.heads["r"], tail=self.heads["p"]),
            "p": dict(head=self.heads["p"], tail=self.heads["c"]),
            "c": dict(head=self.heads["c"], tail=[0, 3, 0], joint="p")},
            "vertices": [[0, 3, 0]], "weights": [{"c": .75, "p": .25}]}

    def test_two_joints(self):
        self.assertTrue(hierarchy(self.parents, "r", {"c"}, self.heads))
        self.assertFalse(hierarchy(self.parents, "r", {"c", "p"}, self.heads))

    def test_multiple_children_and_cycle(self):
        self.assertFalse(hierarchy(dict(self.parents, d="p"), "r", {"c", "d"},
                                   dict(self.heads, d=[1, 2, 0])))
        self.assertFalse(hierarchy(dict(self.parents, p="c"), "r", {"c"}, self.heads))

    def test_disconnected_intermediate(self):
        self.assertFalse(hierarchy(self.parents, "r", {"c"}, dict(self.heads, c=self.heads["p"])))
        self.rest["bones"]["c"]["head"] = [0, 1.5, 0]
        with self.assertRaises(QueryError):
            model._rest(self.rest)

    def test_noncommuting(self):
        h = sqrt(.5)
        parent, child = [h, 0, 0, h], [h, h, 0, 0]
        world = multiply(parent, child)
        self.assertGreater(dist(world, multiply(child, parent)), .9)
        self.assertLess(dist(relative(parent, world), child), 1e-12)

    def test_joint_pivot_and_skin(self):
        # 父骨绕 Z 转九十度，子骨绕 X 转九十度。骨架另沿 X 平移两单位。
        h = sqrt(.5)
        row = dict(frame=1., root=[2, 0, 0], shape=0.,
                   rotations={"r": [1, 0, 0, 0], "p": [h, 0, 0, h], "c": [.5]*4},
                   tails={"r": [2, 1, 0], "p": [1, 1, 0], "c": [1, 1, 1]},
                   vertices=[[.75, 1., .75]])
        rest = model._rest(self.rest)
        local = model._read(row, rest, "r", 1e-5)
        self.assertLess(dist(local["c"], [h, h, 0, 0]), 1e-12)
        errors = model._errors(rest, row, local, row["root"], local, 0.)
        self.assertLess(max(errors.values()), 1e-12)
        wrong = model._errors(rest, row, local, row["root"], row["rotations"], 0.)
        self.assertGreater(wrong["angle_rad"], 1.)

    def test_flat_reference_unchanged(self):
        self.assertTrue(hierarchy(dict(self.parents, c="r"), "r", {"p", "c"}, None))


class TimingTests(TestCase):
    def test_order_and_warmup(self):
        from tools.run_playback_test import variability
        rows = [dict(count=144, scene_ns=t, curves_ns=10) for t in (200, 100)]
        pair = dict(baseline=rows[0], owned=rows[1])
        trial = [pair, dict(reversed(pair.items()))]*21
        result = variability(trial)
        self.assertEqual(result["scene_ns"]["block"], .5)
        self.assertEqual(result["curves_ns"]["fast"], 0)
        self.assertEqual(result["scene_ns"]["baseline"]["relative"], 0.)
        with self.assertRaises(RuntimeError):
            variability(trial[::-1])


class ClockTests(TestCase):
    base = 1.0010000467300415

    def check_clock(self, target, scale=2.):
        channels = [dict(path=p, index=i, holds=[14.875]) for i, p in enumerate(("root", "tip"))]
        return inspect(dict(scale=scale, pose=dict(channels=channels), shape=None), 30, self.base, target)

    def test_exact_double(self):
        report = self.check_clock(60/self.base)
        self.assertFalse(report["collisions"])
        self.assertIsNone(report["distinct_clock"])

    def test_rounded_rate(self):
        report = self.check_clock(60)
        entry, = report["collisions"]
        self.assertEqual(report["boundaries"], 2)
        self.assertEqual(entry["side"], 1)
        self.assertEqual(entry["tick"], 29.7801513671875)
        self.assertLess(entry["inside"], entry["outside"])
        self.assertEqual(len(entry["channels"]), 2)
        self.assertEqual(report["distinct_clock"]["receiver_fps_base"], self.base)

    def test_shape_has_own_clock(self):
        row = dict(path="v", index=0, holds=[14.875])
        a = inspect(dict(scale=2., pose=dict(channels=[]), shape=dict(channels=[row])), 30, self.base, 60)
        b = inspect(dict(scale=1., pose=dict(channels=[]), shape=dict(channels=[row])), 30, self.base, 60)
        self.assertEqual(a, b)

    def test_trim_and_keep_gap(self):
        spans = [[1., 1.125, [[1., 0.]]], [1.25, 1.375, [[1.25, .25]]]]
        a, b, controls = combine(spans)[0]
        self.assertEqual((a, b), (1., 1.375))
        self.assertEqual(controls[0], [1.125, 0., 0.])
        self.assertEqual(controls[-1], [1.25, .25, .25])
        self.assertEqual([p[1:] for p in controls[1:-1]], [[0., 1.], [0., 1.]])
