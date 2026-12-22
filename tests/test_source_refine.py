"""以显式三角函数构造带偏移、扭转、形态与多骨权重的源探测读数。"""

from copy import deepcopy
from math import atan2, cos, pi, sin
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._source_refine import refine


def reference():
    return dict(root="R",
                bones={"R": dict(head=[2, 3, 4], tail=[2, 4, 4]),
                       "L": dict(head=[2, 4, 4], tail=[2, 5, 4])},
                vertices=[[2, 3, 4], [4, 4, 4]], morph=[[2, 3, 4], [5, 4, 4]],
                weights=[{"R": 1}, {"R": .25, "L": .75}])


def sample(i, x=0., shape=0., angle=0., twist=False):
    # 末顶点先沿 X 变形，再以静止骨头为中心绕 Z 摆动或绕 Y 扭转。
    c, s = cos(angle), sin(angle)
    w, v = cos(angle/2), sin(angle/2)
    root = [2+x, 3, 4]
    radius = 2+shape
    vertex = [2+x+(.25+.75*c)*radius, 4., 4.]
    if twist:
        leaf, q = [2+x, 5, 4], [w, 0, v, 0]
        vertex[2] -= .75*radius*s
    else:
        leaf, q = [2+x-s, 4+c, 4], [w, 0, 0, v]
        vertex[1] += .75*radius*s
    return dict(frame=11+i/128, root=root, shape=shape, vertices=[root[:], vertex],
                tails={"R": [2+x, 4, 4], "L": leaf}, rotations={"R": [1, 0, 0, 0], "L": q})


def options(**kwargs):
    return dict(dict(angle_rad=10., position_m=10., skin_m=10., shape=10., max_keys=100), **kwargs)


class SourceRefineTests(unittest.TestCase):
    def reject(self, code, *args):
        with self.assertRaises(QueryError) as error:
            refine(*args)
        self.assertEqual(error.exception.code, code)

    def test_refines_only_between_preserved_keys(self):
        ref = reference()
        del ref["morph"]
        rows = [sample(i, x=(min(i, 8)/8)**2) for i in range(17)]
        original = deepcopy((ref, rows))
        for tol, keys, peak in ((.25, [], .25), (.065, [4], 1/16),
                                (.016, [2, 4, 6], 1/64), (.004, list(range(1, 8)), 0.)):
            indices, stats = refine(ref, rows, 8, options(position_m=tol, max_keys=len(keys)))
            self.assertEqual(indices, keys)
            self.assertEqual(stats["inserted"], len(keys))
            self.assertEqual(stats["baseline"], 3)
            self.assertEqual(stats["probes"], 17)
            self.assertEqual(stats["before"]["position_m"], .25)
            self.assertEqual(stats["after"]["position_m"], peak)
            self.assertEqual(stats["after"]["skin_m"], peak)
        self.reject("SOURCE_BUDGET", ref, rows, 8, options(position_m=.016, max_keys=2))
        self.assertEqual((ref, rows), original)

    def test_off_center_shape_peak_and_probe_limit(self):
        rows = [sample(i, shape=x) for i, x in enumerate([0, 1, 2/3, 1/3, 0])]
        keys, stats = refine(reference(), rows, 4, options(shape=.01))
        self.assertEqual(keys, [1])
        self.assertEqual(stats["triggers"]["shape"], 1)
        self.assertEqual(stats["before"]["shape"], 1.)
        self.assertLess(stats["after"]["skin_m"], 1e-14)
        # 未提供的半格上可以有更高峰值，不能把探测结果当连续上界。
        rows = [sample(i, shape=x) for i, x in enumerate([0, 1, 0, 0, 0])]
        self.assertEqual(refine(reference(), rows[::2], 2, options(shape=.01))[0], [])
        self.assertEqual(refine(reference(), rows, 4, options(shape=.01))[0], [1, 2])

    def test_twist_has_no_tail_error_but_moves_skinned_vertex(self):
        rows = [sample(i, x=i/8, shape=i/2, angle=a, twist=True)
                for i, a in enumerate([0, pi/2, 0])]
        for metric in ("angle_rad", "skin_m"):
            keys, stats = refine(reference(), rows, 2, options(**{metric: .1}))
            self.assertEqual(keys, [1])
            self.assertEqual(stats["triggers"][metric], 1)
            self.assertEqual(stats["before"]["position_m"], 0.)
            self.assertAlmostEqual(stats["before"]["angle_rad"], pi/2)
            self.assertAlmostEqual(stats["before"]["skin_m"], .75*2.5*2**.5)
            self.assertLess(max(stats["after"].values()), 1e-14)

    def test_tail_alone_can_force_a_key(self):
        rows = [sample(i, angle=a) for i, a in enumerate([0, pi/2, 0])]
        keys, stats = refine(reference(), rows, 2, options(position_m=.1))
        self.assertEqual(keys, [1])
        self.assertEqual(stats["triggers"]["position_m"], 1)
        self.assertAlmostEqual(stats["before"]["position_m"], 2**.5)

    def test_linear_quaternion_components_with_signed_endpoints(self):
        rows = [sample(i, angle=pi*i/6) for i in range(5)]
        rows[4]["rotations"]["L"] = [-x for x in rows[4]["rotations"]["L"]]
        peak = pi/6-2*atan2(sin(pi/3), 3+cos(pi/3))
        keys, stats = refine(reference(), rows, 4, options(angle_rad=.001))
        self.assertTrue(keys)
        self.assertAlmostEqual(stats["before"]["angle_rad"], peak)
        self.assertLessEqual(stats["after"]["angle_rad"], .001)
        rows[4] = sample(4, angle=pi)
        self.reject("ROTATION_ARC", reference(), rows, 4, options())

    def test_checks_every_measurement_even_if_not_selected(self):
        rows = [sample(i) for i in range(3)]
        for key, value in (("vertices", [[2, 3, 4], [4, 4.01, 4]]),
                           ("tails", {"R": [2, 4, 4], "L": [2, 5, 5]}),
                           ("rotations", {"R": [0., 1., 0., 0.], "L": [1., 0., 0., 0.]}),
                           ("shape", float("nan")), ("root", [2, float("inf"), 4])):
            invalid = [rows[0], dict(rows[1], **{key: value}), rows[2]]
            self.reject("SOURCE_MODEL", reference(), invalid, 2, options())
        rows[1]["vertices"][1][0] += 1e-7
        self.reject("SOURCE_MODEL", reference(), rows, 2, options(skin_m=1e-8))
        self.assertAlmostEqual(refine(reference(), rows, 2, options())[1]["model"]["skin_m"], 1e-7)

    def test_invalid_reference_grid_budget_and_timeout(self):
        rows = [sample(i) for i in range(5)]
        bad = reference()
        bad["weights"][1]["L"] = .5
        self.reject("SOURCE_MODEL", bad, rows, 2, options())
        bad = reference()
        bad["bones"]["L"]["parent"] = "other"
        self.reject("SOURCE_MODEL", bad, rows, 2, options())
        for stride in (True, 0, 3):
            self.reject("INVALID_ARGUMENT", reference(), rows, stride, options())
        for bad in (options(max_keys=True), options(max_keys=-1), options(angle_rad=0.),
                    options(position_m=float("inf")), options(shape=False)):
            self.reject("INVALID_ARGUMENT", reference(), rows, 2, bad)
        rows[2]["frame"] += .001
        self.reject("FRAME_PRECISION", reference(), rows, 2, options())
        with time_budget(1e-15):
            self.reject("TIMEOUT", reference(), rows, 2, options())
