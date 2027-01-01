"""多层透光的相关性、深度交叉、独立历史和低预算裁剪。"""

from random import Random
import unittest
from unittest.mock import patch

from BlenderTools._atlas_area import _clip, _unit
from BlenderTools._atlas_stack import Stack
from BlenderTools._atlas_receiver import check_frame
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError
from test_atlas_address import _panel
from test_atlas_joint_coverage import _screen
from test_atlas_tilt import _blocker


def _query(target, front=(), budget=64, **extra):
    options = dict(pattern="STACK", budget=budget,
                   receiver_points={"a": [[.125, .25]], "b": [[.625, .25]]})
    opts = validate_edges(dict(options, **extra), 2)
    return _screen(target, front, grid=2, blend=True, edge_sampling=opts)["joint"]["edge_sampling"]


def _mask(index, shift=0., blend=False):
    for _, clip, uv, pos, cut in _blocker(slope=0, depth=-.45):
        if blend:
            cut.blend, cut.threshold = True, None
        yield index, clip, uv, [(x, y, z, u+shift, v) for x, y, z, u, v in pos], cut


class StackTests(unittest.TestCase):
    def test_correlated(self):
        for n in (4, 8, 64):
            entry = _query(_panel(0), [*_mask(-2), *_mask(-3)], n)
            self.assertEqual(entry["area"]["joint_pixels"], 1)
            self.assertAlmostEqual(entry["refined"]["effective_pixels"], .12)
            self.assertEqual(entry["receivers"]["a"]["effective_pixels"], 1.)
            self.assertEqual(entry["used"], n)

    def test_disjoint(self):
        row = _query(_panel(0), [*_mask(-2), *_mask(-3, .5)])
        self.assertEqual(row["refined"]["effective_pixels"], 0.)

    def test_blends(self):
        # 每张透射曲线是一条高为 1、底宽 .5 的三角形，乘积积分为 1/6。
        row = _query(_panel(0), [*_mask(-2, blend=True), *_mask(-3, blend=True)])
        self.assertEqual(row["area"]["blend_textures"], 2)
        self.assertAlmostEqual(row["refined"]["effective_pixels"], 1/6)

    def test_owner(self):
        seen = []
        original = Stack._inside

        def observe(stack, x, y):
            result = original(stack, x, y)
            if result:
                seen.append(stack.target[0][4])
            return result

        # 在 x=.5 的深度交线两侧，前后两片互换。
        tilted = [(i, [(x, y, .25*x, w) for x, y, _, w in clip], uv, pos)
                  for i, clip, uv, pos in _panel(2, shift=4.)]
        with patch.object(Stack, "_inside", observe):
            row = _query([*_panel(0), *tilted], review_grid=0)
        self.assertGreaterEqual(seen[0], 4.)
        self.assertLess(seen[1], 4.)
        self.assertAlmostEqual(row["area"]["hidden_area"], 1.)
        self.assertAlmostEqual(row["refined"]["effective_pixels"], 1.)

    def test_partial_occlusion(self):
        row = _query([*_panel(0, right=.5), *_panel(2, z=-.2, left=-.5)])
        self.assertAlmostEqual(row["refined"]["geometry_effective_pixels"], 1.)
        self.assertAlmostEqual(row["area"]["hidden_area"], .5)

    def test_limits(self):
        for target, front in (([*_panel(0), *_panel(2)], []),
                              (_panel(0), [*_mask(-2), *_mask(-3), *_mask(-4)])):
            result = _query(target, front)
            self.assertEqual(result["receiver_status"], "UNSUPPORTED_GEOMETRY")

    def test_clipping(self):
        rng = Random(5)
        for _ in range(100):
            poly = [(rng.uniform(-1, 2), rng.uniform(-1, 2)) for _ in range(5)]
            for axis in (0, 1):
                for high in (False, True):
                    normal = [0, 0]
                    normal[axis] = 1 if high else -1
                    self.assertEqual(_unit(poly, axis, high), _clip(poly, *normal, -int(high)))


class HistoryTests(unittest.TestCase):
    def options(self, **extra):
        points = [[.25, .25]]
        profile = dict(method="HISTORY", previous_frame=4, points=points,
                       device="GPU", pairs=[[2., 2.125]]*4)
        options = dict(pattern="STACK", budget=0, receiver_points={"GPU": points},
                       receiver_lod={"GPU": dict(profile, **extra)})
        return validate_edges(options, 2)

    def test_history(self):
        opts = self.options()
        check_frame(opts, 5, 0.)
        predict = opts["receiver_lod"]["GPU"].predict
        self.assertEqual(predict(2., 7), (2.125, True))
        self.assertEqual(predict(3., 7), (3., False))
        for frame, sub in ((4, 0.), (6, 0.), (5, .5)):
            with self.assertRaises(QueryError):
                check_frame(opts, frame, sub)

    def test_untrusted_samples(self):
        for pairs in ([[2., 2.1]]*3, [[2., 2.51]]*5):
            self.assertEqual(self.options(pairs=pairs)["receiver_lod"]["GPU"].predict(2., 7), (2., False))
        for row in (dict(device="CPU"), dict(points=[[.5, .5]]), dict(pairs=[[2, float("nan")]]),
                    dict(pairs=[]), dict(previous_frame=True)):
            with self.assertRaises(QueryError):
                self.options(**row)
