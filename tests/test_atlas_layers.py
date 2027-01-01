"""分区面积、透明多层、差分导数与设备层级归属。"""

from math import log2
import unittest

from BlenderTools._atlas_receiver import Receiver, quad
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._atlas_surface_coverage import Surface
from BlenderTools._core import QueryError
from test_atlas_address import _panel
from test_atlas_blend import _surface
from test_atlas_joint_coverage import _screen
from test_atlas_tilt import _blocker
from tools.review_atlas_layers import projection


def _query(target, blockers=(), budget=64):
    options = validate_edges(dict(pattern="LAYERED", budget=budget,
                                  receiver_points={"left": [[.125, .75]], "right": [[.875, .75]]}), 2)
    return _screen(target, blockers, grid=2, blend=True, edge_sampling=options)["joint"]["edge_sampling"]


def _notch():
    coords = [(0, 0), (1, 0), (1, .5), (.625, .5), (.625, 1), (0, 1)]
    for i, tri in enumerate(((0, 1, 3), (3, 1, 2), (0, 3, 5), (5, 3, 4))):
        uv = [coords[k] for k in tri]
        yield i, [(x*2-1, y*2-1, 0., 1.) for x, y in uv], uv, [(x, y, -2.) for x, y in uv]


class Layered(unittest.TestCase):
    def test_ndc_precision_and_depth_break(self):
        def triangles(z):
            rows = list(_panel(0))
            for k, (index, clip, uv, pos) in enumerate(rows):
                # 倒数深度 .125 时 NDC 本身的误差仍是投影后的数值。
                yield index, [(8*x, 8*y, k*8*z, 8.) for x, y, _, _ in clip], uv, pos
        self.assertTrue(_query(triangles(1.3e-7))["area"]["surface"])
        self.assertFalse(_query(triangles(.01))["area"]["surface"])

    def test_target_seam(self):
        target = list(_notch())
        target[2][2][0] = (.001, .002)
        self.assertFalse(_query(target)["area"]["surface"])

    def test_zero_budget(self):
        row = _query(_notch(), _surface(-2, -.4, .75), budget=0)
        self.assertEqual(row["used"], 0)
        self.assertEqual(row["receivers"]["left"]["effective_pixels"], .25)
        self.assertEqual(row["receivers"]["right"]["effective_pixels"], 0.)

    def test_indented_target(self):
        for n in (4, 8, 64):
            row = _query(_notch(), budget=n)
            self.assertEqual(row["used"], n)
            self.assertAlmostEqual(row["refined"]["geometry_effective_pixels"], .8125)
            self.assertEqual(row["area"]["triangles"], 4)
            self.assertEqual(row["receivers"]["left"]["effective_pixels"], 1.)
            self.assertEqual(row["receivers"]["right"]["effective_pixels"], 0.)
        self.assertAlmostEqual(projection(64, 0., 1.), (64*.76)**2*.8125)

    def test_two_layers(self):
        first = _surface(-2, -.5, .25)
        second = _surface(-3, -.2, .5)
        for faces in (first+second, second+first):
            row = _query(_notch(), faces)
            self.assertEqual(row["area"]["blend_planes"], 2)
            self.assertAlmostEqual(row["refined"]["effective_pixels"], .8125*.75*.5)
            self.assertEqual(row["receivers"]["left"]["effective_pixels"], .375)

    def test_partial_constant(self):
        cut = _surface(-2, -.5, .5)[0][-1]
        left = [(*t, cut) for t in _panel(-2, -.5, right=0.)]
        row = _query(_panel(0), left+list(_blocker(slope=0)))
        self.assertAlmostEqual(row["refined"]["effective_pixels"], .06)
        self.assertEqual(row["receivers"]["left"]["effective_pixels"], .5)

    def test_fallback(self):
        for target, front in ((list(_panel(0))+list(_panel(2)), ()),
                              (_notch(), _surface(-2, .3, .8)),
                              (_panel(0), list(_blocker())+list(_blocker()))):
            row = _query(target, front)
            self.assertFalse(row["area"]["surface"])
            self.assertEqual(row["receiver_status"], "UNSUPPORTED_GEOMETRY")


class Device(unittest.TestCase):
    def test_quad(self):
        a = [0., 0., 0., 1., 0., 0.]
        gx = [0., 0., 0., .25, 1., 0.]
        gy = [0.]*6
        def uv(x):
            return x/(1+.25*x)
        for x in (.125, 1.125):
            value = quad((a, gx, gy), (128, 128), 7, x, .5, (uv(x), 0.))
            self.assertAlmostEqual(value, log2(128*(uv(1.125)-uv(.125))))

    def test_measured(self):
        surface = Surface(([(1, 2), (3, 4)], [], 0, 0), None, [], None, (128, 128), 1)
        profile = dict(origin=[1, 2], size=[2, 2], levels=list(range(8)))
        stats = {"shade_points": 1}
        model = Receiver(surface, profile, 2, stats)
        self.assertEqual(model.adjust(surface, 1, (.5, [0., 0.], 2., .75, 2.75))[2], 5)
        model.finish()
        self.assertEqual(stats["mean_shift"], 3.)
        for change in (dict(origin=[2, 2]), dict(levels=[8.]*8)):
            with self.assertRaises(QueryError):
                Receiver(surface, dict(profile, **change), 2, {})

    def test_profile_arguments(self):
        points = [[0., .5], [.5, .5]]
        row = dict(origin=[0, 0], size=[1, 1], points=points, levels=[.125, 2.])
        options = dict(pattern="SURFACE", budget=0, receiver_points={"A": points})
        for change in (dict(points=points[::-1]), dict(origin=[-1, 0]), dict(size=[1, True]),
                       dict(levels=[1.]), dict(levels=[0, float("nan")]), dict(levels=[True, 0])):
            with self.assertRaises(QueryError):
                validate_edges(dict(options, receiver_lod={"A": dict(row, **change)}), 2)
        with self.assertRaises(QueryError):
            validate_edges(dict(options, receiver_lod={"B": "QUAD"}), 2)
        valid = validate_edges(dict(options, receiver_lod={"A": row}), 2)
        row["levels"][0] = 1.
        self.assertEqual(valid["receiver_lod"]["A"]["levels"][0], .125)
