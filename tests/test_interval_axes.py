"""不用宿主的骨轴、局部旋转、窄峰和源端防误判检查。"""

from math import cos, dist, radians, sin
import unittest

from tools.run_exchange_test import _helper


axes = _helper("blender_interval_axes")


def _rotate(point, normal, angle):
    # 以已知世界法向用 Rodrigues 公式检查两次基变换。
    x, y, z = normal
    a, b, c = point
    cross = (y*c-z*b, z*a-x*c, x*b-y*a)
    dot = x*a+y*b+z*c
    return [p*cos(angle)+d*sin(angle)+u*dot*(1-cos(angle)) for p, d, u in zip(point, cross, normal)]


def sample(case, *, ticks=32):
    normals = {"Root": (0., 0., 1.), "Tip": (0., 0., 1.), "Side": (0., 0., 1.)}
    rest = {"Tip": (0., 1.625, 0.), "Side": (.5, .375, 0.)}
    if case == "TILTED":
        normals.update(Tip=(0., -5/13, 12/13), Side=(0., .8, .6))
        rest.update(Tip=(0., 1.5, .625), Side=(.5, .225, -.3))
    joint = (.75, .875, .125)
    bones = [dict(name="Root", parent=None, head=(.75, -.125, .125), tail=joint)]
    for name, v in rest.items():
        bones.append(dict(name=name, parent="Root", head=joint, tail=[x+y for x, y in zip(joint, v)]))
    weights = [dict(Root=1.), dict(Root=1.), dict(Root=.75, Tip=.25), dict(Root=.375, Tip=.125, Side=.5),
               dict(Tip=1.), dict(Tip=.75, Side=.25)]
    vertices = [(i/5, 1., .25) for i in range(6)]
    morph = [(i/5, 1., .25+i/8) for i in range(6)]
    rows = []
    for i in range(18*ticks+1):
        t = 1+i/ticks
        factor, shape, angles = axes._motion(t)
        head = [.75+.875*factor, -.125-.4375*factor, .125+.21875*factor]
        posed = [head[0], head[1]+1, head[2]]
        pose = dict(Root=dict(head=head, tail=posed))
        for name, v in rest.items():
            delta = _rotate(v, normals[name], angles[name])
            pose[name] = dict(head=posed, tail=[x+y for x, y in zip(posed, delta)])
        points = []
        for j, groups in enumerate(weights):
            local = (j/5-.75, .125, .125+j/8*shape)
            point = posed.copy()
            for name, weight in groups.items():
                delta = _rotate(local, normals[name], angles[name])
                point = [x+y*weight for x, y in zip(point, delta)]
            points.append(point)
        rows.append(dict(frame=t, shape=shape, pose=pose, vertices=points))
    return dict(bones=bones, vertices=vertices, weights=weights, morph=morph, samples=rows,
                fps=30, fps_base=1.001, scale=.01, bound=True)


class IntervalAxesTests(unittest.TestCase):
    def test_non_coplanar_same_lengths(self):
        for name, v in axes._REST.items():
            tilted = axes._tilt("TILTED", name, v)
            self.assertAlmostEqual(dist(v, (0, 0, 0)), dist(tilted, (0, 0, 0)))
            self.assertGreater(abs(tilted[2]), .25)
        for case in axes.CASES:
            axes.validate_source(case, sample(case))

    def test_pulse_and_fixed_quarter_boundaries(self):
        for t, factor, shape in ((4.25, 1.25, .9375), (6, .75, 1), (6.125, -.25, .1875), (6.25, .6875, .9375),
                                 (14.75, -.875, .875), (16, -.375, .3), (16.125, .375, .75),
                                 (16.25, -.34375, .275)):
            f, s, angles = axes._motion(t)
            self.assertAlmostEqual(f, factor)
            self.assertAlmostEqual(s, shape)
            self.assertAlmostEqual(angles["Tip"], radians(60*factor))
        self.assertAlmostEqual(axes._motion(6+1/32)[0], .5)
        self.assertAlmostEqual(axes._motion(16+1/32)[0], -.1875)

    def test_axis_and_motion_are_independent(self):
        data = sample("TILTED")
        with self.assertRaisesRegex(AssertionError, "rest axis"):
            axes.validate_source("COMBINED", data)
        row = data["samples"][33]
        row["pose"]["Tip"]["tail"][2] += .01
        with self.assertRaisesRegex(AssertionError, "endpoint"):
            axes.validate_source("TILTED", data)

    def test_between_keys_skin_and_shape_guard(self):
        data = sample("COMBINED")
        row = data["samples"][161]
        row["vertices"][3][1] += .01
        with self.assertRaisesRegex(AssertionError, "source skin"):
            axes.validate_source("COMBINED", data)
        row["shape"] += .1
        with self.assertRaisesRegex(AssertionError, "source motion"):
            axes.validate_source("COMBINED", data)
        data["samples"].pop()
        with self.assertRaisesRegex(AssertionError, "time grid"):
            axes.validate_source("COMBINED", data)
