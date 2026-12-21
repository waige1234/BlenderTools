"""用已知姿势、独立平面几何与世界空间读数核对局部双铰链求解。"""

from copy import deepcopy
from math import atan, cos, dist, pi, radians, sin, tau
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._ik_hinge import branch, solve, validate
from BlenderTools._support_fk import position, prepare
from test_retarget_map import bone
from test_support_fk import world


ZERO = (0, 0, 0)


def leg(a=2, b=1, tilt=0, bend=0):
    root = bone()
    first = bone("Root", root["tail"], length=a, angle=tilt)
    second = bone("Upper", first["tail"], length=b, angle=tilt+bend)
    return dict(Root=root, Upper=first, Lower=second)


def chain(rest, matrix=None, target="Lower", point="TAIL"):
    return prepare(rest, world() if matrix is None else matrix, "Root", target, point)


def pose(u, v):
    return {"Upper": [0, 0, u], "Lower": [0, 0, v]}


def tip(u, v):
    return [-2*sin(u)-sin(u+v), 1+2*cos(u)+cos(u+v), 0]


class HingeTests(unittest.TestCase):
    def test_both_branches_and_existing_turns(self):
        c = chain(leg())
        target = tip(0, pi/2)
        for turns in (-2*tau, 0, tau):
            for sign in (-1, 1):
                # 同一目标沿半径镜像得到另一支解。
                u = turns + (0 if sign == 1 else 2*atan(.5))
                v = turns + sign*pi/2
                before = pose(u+.2, v-.1)
                angles, issue = solve(c, ZERO, before, target, .3)
                self.assertIsNone(issue)
                self.assertLess(dist(angles, (u, v)), 1e-12)
                self.assertEqual(branch(c, v-.1), branch(c, angles[1]))
                self.assertLess(dist(position(c, ZERO, pose(*angles)), target), 1e-12)

    def test_bent_rest_counts_toward_branch(self):
        c = chain(leg(tilt=-25, bend=50))
        # 下段局部角为负，但计入静止夹角后的实际弯曲为正。
        angles, issue = solve(c, ZERO, pose(0, radians(-15)), tip(0, radians(30)), .5)
        self.assertIsNone(issue)
        self.assertLess(dist(angles, (radians(25), radians(-20))), 1e-12)
        self.assertEqual(branch(c, radians(-15)), 0)
        self.assertEqual(branch(c, radians(-55)), -1)
        self.assertIsNone(branch(c, radians(130)))
        self.assertIsNone(branch(c, radians(-50)))

    def test_scaled_tilted_world_moving_root_and_parent(self):
        rest = leg(a=.7, b=2.2, tilt=20, bend=-35)
        rest["Root"] = bone(head=(3, 4, -2), angle=30, roll=52)
        rest["Pivot"] = bone("Root", head=(2, 5, 1), angle=75, roll=-10)
        rest["Upper"]["parent"] = "Pivot"
        c = chain(rest, world([7, 3, 4], 1.75, x=.4, y=-.65, z=2.1))
        location = [1.7, -.32, .12]
        base = dict(Root=[.43, -.31, .22], Pivot=[-.19, 1.23, -.56])
        before = {**base, **pose(.2, -.1)}
        goal = position(c, location, {**base, **pose(.5, -.6)})
        saved = deepcopy((c, location, before, goal))
        angles, issue = solve(c, location, before, goal, 1)
        self.assertIsNone(issue)
        self.assertLess(dist(angles, (.5, -.6)), 1e-12)
        self.assertEqual(saved, (c, location, before, goal))

    def test_chain_must_end_in_two_connected_nonroot_links(self):
        tilted = leg()
        tilted["Lower"] = bone("Upper", (0, 3, 0), roll=15)
        for c in (chain(leg(), target="Upper"), chain(leg(), point="HEAD"), chain(tilted)):
            self.assertEqual(validate(c)["reason"], "IK_CHAIN")
        for point in ((0, 1, 0), (0, .99, 0), (.2, 3, 0), (0, 3, .1)):
            rest = leg()
            rest["Lower"] = bone("Upper", point)
            self.assertEqual(validate(chain(rest))["detail"], "JOINT_OFFSET")

    def test_inner_outer_and_plane_distances_are_world_units(self):
        c = chain(leg(), world(scale=2))
        for target, code in (([0, 9, 0], "IK_UNREACHABLE"), ([0, 3, 0], "IK_UNREACHABLE"),
                             ([0, 7, -1], "IK_PLANE")):
            angles, issue = solve(c, ZERO, pose(0, -.5), target, pi)
            self.assertIsNone(angles)
            self.assertEqual(issue, dict(reason=code, distance=1))

    def test_singular_original_or_goal(self):
        c = chain(leg())
        for v in (0, pi, -pi, tau, pi+1e-8):
            self.assertEqual(solve(c, ZERO, pose(0, v), tip(0, .2), pi)[1],
                             dict(reason="IK_SINGULAR", detail="POSE"))
        for length, goal in ((2, [0, 4, 0]), (2, [0, 2, 0]), (1, [0, 1, 0])):
            self.assertEqual(solve(chain(leg(a=length)), ZERO, pose(0, .5), goal, pi)[1],
                             dict(reason="IK_SINGULAR", detail="GOAL"))

    def test_off_axis_angles_not_silently_zeroed(self):
        c = chain(leg())
        for name, index in (("Upper", 0), ("Upper", 1), ("Lower", 0), ("Lower", 1)):
            before = pose(.3, .7)
            before[name][index] = .01
            self.assertEqual(solve(c, ZERO, before, tip(.1, .5), pi), (None, dict(reason="IK_ROTATION")))

    def test_each_joint_limit_and_ambiguous_half_turn(self):
        c = chain(leg())
        for u, v, cap in ((.21, .8, .2), (0, 1.1, .2), (pi, .8, pi)):
            angles, issue = solve(c, ZERO, pose(0, .8), tip(u, v), cap)
            self.assertIsNone(angles)
            self.assertEqual(issue["reason"], "IK_ANGLE_LIMIT")
            self.assertAlmostEqual(issue["angle"], max(u, abs(v-.8)))

    def test_invalid_numbers_never_yield_angles(self):
        c, before, goal = chain(leg()), pose(.3, .7), tip(.2, .8)
        for bad in (float("nan"), float("inf"), False):
            invalid = (0, 0, bad)
            for args in ((invalid, before, goal, .5), (ZERO, before, invalid, .5),
                         (ZERO, {**before, "Root": invalid}, goal, .5), (ZERO, before, goal, bad)):
                with self.subTest(args=args):
                    angles, issue = solve(c, *args)
                    self.assertIsNone(angles)
                    self.assertIn(issue["reason"], ("IK_PRECISION", "IK_ROTATION"))

    def test_timeout_propagates(self):
        c = chain(leg())
        with self.assertRaises(QueryError) as err, time_budget(1e-30):
            solve(c, ZERO, pose(.2, .5), tip(.2, .4), pi)
        self.assertEqual(err.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
