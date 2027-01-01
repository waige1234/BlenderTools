"""独立检查透视积分、前后关系、分组复核和设备遮罩变换。"""

from math import cos, radians, sin
import unittest
from unittest.mock import patch

from BlenderTools._atlas_address import _repeat_taps, _taps
from BlenderTools._atlas_area import _footprint, _support
from BlenderTools._atlas_joint_coverage import JointCoverage
from BlenderTools._atlas_perspective import Projection
from BlenderTools._atlas_subpixels import validate_edges
from test_atlas_address import _panel
from test_atlas_joint_coverage import _screen
from test_mask_sampling import _bind
from tools._subpixel_device import _panel as matrix
from tools.review_atlas_tilt import scope


def _blocker(depth=-.3, seam=0., slope=.3):
    cut = _bind(mode="CLIP", filter="BASE", threshold=.24)
    cut.linear, cut.mode = True, "REPEAT"
    corners = ((0., 0.), (1., 0.), (1., 1.), (0., 1.))
    for k, tri in enumerate(((0, 1, 2), (2, 3, 0))):
        clip, pos, uv = [], [], []
        for i in tri:
            x, y = corners[i]
            w = 1/(1+slope*x)
            clip.append(((2*x-1)*w, (2*y-1)*w, (depth+.2*x)*w, w))
            pos.append((x, y, -w, x*w+seam*k, y*w))
            uv.append((x, y))
        yield -2, clip, uv, pos, cut


def _query(budget=64, **kwargs):
    options = validate_edges(dict(pattern="AREA", budget=budget), 2)
    return _screen(_panel(0), list(_blocker(**kwargs)), grid=2, edge_sampling=options)["joint"]


class Tilt(unittest.TestCase):
    def test_screen_area(self):
        # u = 4x/(1+0.3x) - 0.5，缝隙为 |u| <= .24。积分应回到屏幕空间。
        def inverse(u):
            return u/(4-.3*u)
        expected = inverse(.74)-inverse(.26)
        for n in (4, 8, 16, 32, 64):
            data = _query(n)["edge_sampling"]
            self.assertTrue(data["area"]["projective"])
            self.assertEqual(data["area"]["pixels"], 1)
            self.assertAlmostEqual(data["refined"]["effective_pixels"], expected, places=10)

    def test_order_and_uv_seam(self):
        for kwargs in (dict(depth=-.1), dict(seam=.05), dict(depth=.2)):
            row = _query(**kwargs)
            self.assertEqual(row["edge_sampling"]["area"]["fallback_pixels"], 1)
            with patch.object(JointCoverage, "_pair", return_value=None):
                self.assertEqual(row, _query(**kwargs))

    def test_fast_mask(self):
        result = _query()
        with patch.object(JointCoverage, "_pair", return_value=None):
            self.assertEqual(result, _query())

    def test_projective_inverse(self):
        cut = _bind(filter="BASE")
        a = (0., 0., 0., 1., 0., 0., 0., 0., 0., .5, .25)
        gx = (1., 0., 0., .3, 0., 0., 0., 0., 0., -.4, .1)
        gy = (0., 1., 0., -.2, 0., 0., 0., 0., 0., .1, 2.)
        transform = Projection([], cut, a, gx, gy)
        corners, u, v, inverse = transform.footprint(0, 0)
        for (x, y), (s, t) in zip(corners, ((0, 0), (1, 0), (1, 1), (0, 1))):
            p, q = inverse(x-u, y-v)
            self.assertAlmostEqual(s, p)
            self.assertAlmostEqual(t, q)
        cut.opacity, cut.threshold = 1., 1.
        tris = _footprint(cut, corners, dict(cells=0, mixed_cells=0), u, v, inverse)
        self.assertAlmostEqual(sum(t[0] for t in tris), 1.)
        transform.ux = 10000
        self.assertIsNone(transform.footprint(0, 0))
        transform.qx = -2
        self.assertIsNone(transform.footprint(0, 0))

    def test_support(self):
        def sample(a, n):
            return .25, dict(ao=dict(actual=(a,), isolated=(0.,)), normal=dict(error=n))
        def marks(left, right):
            return _support([sample(*left), sample(*right)]*2, .5,
                            dict(ao=8, normal=5), dict(ao=12, normal=8))
        self.assertEqual(marks((17, 6), (17, 8)), ["ao", "normal"])
        self.assertEqual(marks((17, 6), (16, 6)), ["normal"])
        self.assertEqual(marks((17, 8), (-17, 5)), [])
        self.assertEqual(marks((-18, 4), (-25, 7)), ["ao"])

    def test_panel(self):
        for tilt in (0, 25, -40):
            for x, y in ((.25, .3), (.64, .55), (.5, .5)):
                for side in (32, 48, 64):
                    rows, k = matrix(((1., 0., 0.), (0., 1., 0.)), tilt, side, .75)
                    u, v = [(a*x+b*y+c)/(1+k*x) for a, b, c in rows]
                    z = 128/side+(u-.5)*sin(radians(tilt))
                    self.assertAlmostEqual(x, .5+((u-.5)*cos(radians(tilt))-1.5/side)*128/(z*side))
                    self.assertAlmostEqual(y, .5+(v-.5)*128/(z*side))
        self.assertEqual(len(list(scope(48, "flat"))), 48*45)
        self.assertLess(len(list(scope(48, "back"))), 48*45)

    def test_repeat(self):
        for uv in ((0., 1.), (.25, .8), (-2., 3.75), (-.03125, 1.125)):
            for lod in (0., .7, 1., 2.75):
                ref = _taps(uv, (16, 8), lod, "REPEAT")
                current = _repeat_taps(uv, (16, 8), lod)
                self.assertEqual([t[:4] for t in current], [t[:4] for t in ref])

    def test_receiver(self):
        from BlenderTools._atlas_area import _priority
        from BlenderTools._core import QueryError

        row, limits = dict(normal=5.1), dict(normal=5.)
        self.assertEqual(_priority([], .999, row, limits), [])
        self.assertEqual(_priority(["ao"], .999, row, limits), ["ao"])
        self.assertEqual(_priority([], 1., row, limits), ["normal"])
        self.assertEqual(_priority(["normal"], 2., dict(normal=5.), limits), [])
        for value in (0, -1, 1.5, True, "32", 16777217):
            with self.assertRaises(QueryError):
                validate_edges(dict(budget=8, pattern="AREA", receiver_samples=value), 2)
        with self.assertRaises(QueryError):
            validate_edges(dict(budget=8, pattern="GRID", receiver_samples=64), 2)
        opts = validate_edges(dict(budget=64, pattern="AREA", receiver_samples=144), 2)
        for blockers in ([], list(_blocker())):
            result = _screen(_panel(0), blockers, grid=2, edge_sampling=opts)
            stats = result["joint"]["edge_sampling"]["area"]
            self.assertEqual((stats["priority"], stats["review"]), (0, 0))

    def test_flat_sample_coordinates(self):
        # 非对称导数。直接把送去图集着色的屏幕点投回遮罩，验证两个分量。
        from unittest.mock import Mock
        from BlenderTools._atlas_area import Area

        cut = _bind(mode="CLIP", filter="BASE", threshold=.3)
        box = (0., 1., 0., 1.)
        target = ((0., 0., 0., 1., 0., 0.), (0., 0., 0., 0., 1., 0.), (0., 0., 0., 0., 0., 1.))
        origin = (0., 0., 0., 1., 0., 0., 0., 0., 0., .125, .5)
        query = Area(box, box, cut, origin, (1., -.25), (.75, 1.), 1.1875, target)
        risk = Mock()
        risk.primary.measure.return_value = dict(status="PASS")
        points = [(.1, .45), (.2, .8), (.15, .3), (.24, .7)]
        with patch("BlenderTools._atlas_area._samples", return_value=points):
            query.measure(0, 0, 4, risk, 1.)
        readings = risk._read.call_args.args[2]
        for (s, t), (_, (x, y), _, _, _) in zip(points, readings, strict=True):
            self.assertAlmostEqual(x-.25*y, s)
            self.assertAlmostEqual(.75*x+y, t)
