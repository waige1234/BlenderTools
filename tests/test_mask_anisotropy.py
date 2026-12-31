"""遮罩主轴抽头、按子样点裁切及目标有效贡献。"""

from fractions import Fraction
from math import log2
import unittest

from BlenderTools import _atlas_cutouts as masks
from BlenderTools._atlas_camera import _summary
from BlenderTools._core import QueryError, time_budget
from test_atlas_cutouts import _rect
from test_mask_sampling import _bind, _planes


class MaskAnisotropy(unittest.TestCase):
    def test_invalid_rules(self):
        for opts in (dict(anisotropy=4), dict(filter="BASE", anisotropy=1), dict(coverage_grid=1),
                     dict(coverage_width=1.), dict(mode="CLIP", coverage_width=.75),
                     *(dict(filter="ANISOTROPIC", anisotropy=x) for x in (0, 1, 3, 32, 4., True, None)),
                     *(dict(mode="CLIP", coverage_grid=x) for x in (0, 3, 16, 2., False)),
                     *(dict(mode="CLIP", coverage_grid=4, coverage_width=x)
                       for x in (-1, 0, 1.01, True, None, float("nan")))):
            with self.subTest(opts=opts), self.assertRaises(QueryError) as cm:
                _bind(**opts)
            self.assertEqual(cm.exception.code, "INVALID_ARGUMENT")

    def test_texel_space_and_cap(self):
        # 纵向跨度为 8 个纹素，横向跨度只有 1 个纹素。
        for limit, n, level in ((2, 2, 2.), (4, 4, 1.), (8, 8, 0.), (16, 8, 0.)):
            lod, offsets = masks._aniso_kernel((.25, 0.), (0., .5), (4, 16), limit)
            self.assertEqual(lod, level)
            self.assertEqual(offsets, tuple((0., ((i+.5)/n-.5)*.5) for i in range(n)))
        for dx, dy in (((0., 0.), (0., 0.)), ((.18, 0.), (0., 0.)), ((.5, 0.), (0., .125))):
            self.assertEqual(masks._aniso_kernel(dx, dy, (4, 16))[1], ((0., 0.),))

    def test_rotated_axis_and_screen_rotation(self):
        # 纹素空间主轴 (3,-4) 与短轴 (.8,.6) 正交。交换屏幕基不改变纹理足迹。
        u, v = (3/8, -4/16), (.8/8, .6/16)
        kernel = masks._aniso_kernel(u, v, (8, 16), 8)
        self.assertEqual(kernel, masks._aniso_kernel(v, u, (8, 16), 8))
        lod, taps = kernel
        self.assertAlmostEqual(lod, 0.)
        self.assertEqual(len(taps), 5)
        for i, (x, y) in enumerate(taps):
            self.assertAlmostEqual(x, (i-2)/5*u[0])
            self.assertAlmostEqual(y, (i-2)/5*u[1])

    def test_filter_and_bias(self):
        p = _planes(width=4.)
        af = _bind(filter="ANISOTROPIC")
        self.assertEqual(af.sample(p, 0., 0.), .375)
        self.assertEqual(af.record["lod_range"], [0., 0.])
        self.assertEqual(af.record["taps_range"], [4, 4])
        self.assertEqual(len(af.chain), 1)
        self.assertEqual(af.sample(p, 0., 0.), .375)
        self.assertEqual(af.record["tap_count"], 8)
        self.assertEqual(_bind(filter="ANISOTROPIC", lod_bias=.5).sample(p, 0., 0.), .46875)
        self.assertEqual(_bind(filter="ANISOTROPIC", anisotropy=2).sample(p, 0., 0.), .5625)
        self.assertEqual(_bind().sample(p, 0., 0.), .75)

    def test_independent_addressing(self):
        size = (4, 1)
        kernel = masks._aniso_kernel((1., 0.), (0., 0.), size)
        for mode, expected in (("CLIP", .625), ("EXTEND", 1.), ("MIRROR", 1.), ("REPEAT", 1.)):
            got = masks._aniso_sample([[1.]*4], size, .125, .5, mode, kernel)
            self.assertEqual(got, expected)

    def test_threshold_before_average(self):
        p = _planes(u=.21875)
        cut = _bind(mode="CLIP", coverage_grid=4)
        self.assertFalse(cut.blend)
        self.assertTrue(cut.requires_layers)
        self.assertFalse(_bind(mode="CLIP").requires_layers)
        # 四列分别为 0、.25、.5、.75，严格大于 .5 的只有一列。
        self.assertEqual(cut.sample(p, 0., 0.), .25)
        self.assertEqual(cut.record["center_coverage_sum"], 0.)
        self.assertEqual(cut.record["center_disagreements"], 1)
        self.assertEqual(cut.record["tap_count"], 17)
        self.assertEqual(cut.record["tested_fragments"], 1)
        self.assertEqual(cut.record["partial_fragments"], 1)
        self.assertEqual(_bind(mode="CLIP", coverage_grid=4, coverage_width=.25).sample(p, 0., 0.), 0.)
        self.assertEqual(_bind(mode="CLIP", coverage_grid=4, opacity=.5).sample(p, 0., 0.), 0.)

    def test_projection_and_thin_triangles(self):
        planes = _planes(width=4., u=0., dq=1.)
        cut = _bind(filter="ANISOTROPIC", anisotropy=2, mode="CLIP", coverage_grid=2)
        a = cut.sample(planes, .5, 0.)
        # 子样点处的 UV 导数是 1/(1+x)²。中心选层为 0，左侧子样点需要下一层。
        self.assertAlmostEqual(cut.record["lod_range"][1], log2(2/1.25**2))
        self.assertEqual(cut.record["tap_count"], 10)
        exact = tuple(tuple(map(Fraction, v)) for v in planes)
        self.assertEqual(cut.sample(exact, Fraction(1, 2), Fraction(0)), a)
        self.assertEqual(cut.record["tap_count"], 20)

    def test_foreground_visibility(self):
        cut = _bind(mode="CLIP", coverage_grid=4, threshold=.75)
        screen = _summary(_rect(0, 0.), (4, 4), (8, 8), 1, [(2, 1)],
                          blockers=_rect(-2, -.1, cut, True), uids=[1], blend=cut.requires_layers)
        self.assertEqual(screen["occluded_pixels"], 8)
        self.assertEqual(screen["visibility"]["effective_pixels"], 5.)
        self.assertEqual(screen["visibility"]["partial_pixels"], 4)
        self.assertEqual(screen["samples"][0]["weight"], .25)
        self.assertEqual(cut.record["center_disagreements"], 4)
        self.assertEqual(cut.record["center_coverage_sum"], 12.)
        self.assertEqual(cut.record["coverage_sum"], 11.)

    def test_limits(self):
        cut = _bind(filter="ANISOTROPIC", mode="CLIP", coverage_grid=8, anisotropy=16)
        with self.assertRaises(QueryError) as cm, time_budget(1e-30):
            cut.sample(_planes(), 0., 0.)
        self.assertEqual(cm.exception.code, "TIMEOUT")
        with self.assertRaises(QueryError):
            cut.sample(_planes(dq=4.), 0., 0.)
        with self.assertRaises(QueryError):
            masks._aniso_kernel((0., float("nan")), (0., 0.), (4, 1))


if __name__ == "__main__":
    unittest.main()
