"""独立遮罩的透视导数、BOX 缩小、裁切与连续 Alpha。"""

from array import array
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from BlenderTools import _atlas_cutouts as masks
from BlenderTools._core import QueryError, time_budget


def _planes(width=1., u=.125, v=.5, dq=0.):
    # 图集的导数故意与遮罩相差很大，遮罩 4×1，width 为其每屏幕像素覆盖的纹素数。
    return ((0., 0., 0., 1., .25, .25, 0., 0., -1., u, v),
            (0., 0., 0., dq, 50., 0., 0., 0., 0., width/4, v*dq),
            (0., 0., 0., 0., 0., 50., 0., 0., 0., 0., 0.))


def _bind(cache=None, **options):
    owner = SimpleNamespace(material_slots=[None])
    row = dict(uid=1, slot=0, mode="BLEND", filter="TRILINEAR", node="Mask", layer="Stencil")
    rules = masks.validate_cutouts([row | options])
    rgba = array("f", [0., 0., 0., 0.]+[0., 0., 0., 1.]*3)

    # 模拟只读的 RNA 数组并核对共享图像复用。
    class Pixels:
        def __len__(self):
            return len(rgba)

        def foreach_get(self, buf):
            buf[:] = rgba

    image = SimpleNamespace(session_uid=7, channels=4, size=(4, 1), alpha_mode="STRAIGHT", pixels=Pixels())
    trace = dict(interpolation="Closest", extension="EXTEND")
    with patch.object(masks, "trace_mask", return_value=(trace, image)):
        return masks.Cutout(1, owner, 0, rules[1][0], cache if cache is not None else {})


class MaskSampling(unittest.TestCase):
    def test_arguments(self):
        row = dict(uid=1, slot=0, layer="UV", node="Mask")
        for bad in (dict(mode="BLEND", threshold=0.), dict(mode="BOTH"), dict(filter="BILINEAR"),
                    dict(lod_bias=.5), dict(lod_bias=False), dict(filter="TRILINEAR", lod_bias=-2.01),
                    dict(filter="NEAREST_MIP", lod_bias=float("nan"))):
            with self.subTest(bad=bad), self.assertRaises(QueryError) as caught:
                masks.validate_cutouts([row | bad])
            self.assertEqual(caught.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(QueryError):
            masks.validate_cutouts([dict(uid=1, slot=0, opacity=.3, filter="NEAREST_MIP")])

    def test_constant_blend(self):
        rules = masks.validate_cutouts([dict(uid=1, slot=0, opacity=.375, mode="BLEND")])
        cut = masks.bind_cutouts(rules, {1: SimpleNamespace(material_slots=[None])})[1][0]
        self.assertTrue(cut.blend)
        self.assertEqual(cut.sample(None, 0, 0), .375)
        self.assertIsNone(cut.record["threshold"])
        self.assertIsNone(cut.record["lod_range"])
        self.assertEqual(cut.record["partial_fragments"], 1)

    def test_level_selection(self):
        # 基础层第一个中心值 0，第一层为 .5，第二层为 .75。
        tri = _bind()
        self.assertEqual(tri.sample(_planes(), 0., 0.), 0.)
        self.assertEqual(tri.sample(_planes(2.), 0., 0.), .5)
        self.assertAlmostEqual(tri.sample(_planes(2**.5), 0., 0.), .25)
        self.assertEqual(tri.sample(_planes(100.), 0., 0.), .75)
        self.assertEqual(tri.record["lod_range"], [0., 2.])
        self.assertEqual(tri.record["tested_fragments"], 4)
        self.assertEqual(tri.record["discarded_fragments"], 1)
        self.assertEqual(tri.record["partial_fragments"], 3)
        self.assertAlmostEqual(tri.record["coverage_sum"], 1.5)
        nearest = _bind(filter="NEAREST_MIP")
        self.assertEqual(nearest.sample(_planes(2**.49), 0., 0.), 0.)
        self.assertEqual(nearest.sample(_planes(2**.51), 0., 0.), .5)
        self.assertEqual(nearest.record["lod_range"], [0., 1.])

    def test_in_level_linear_and_base_node_filter(self):
        nearest = _bind(filter="NEAREST_MIP")
        base = _bind(filter="BASE")
        self.assertEqual(nearest.sample(_planes(1., .25), 0., 0.), .5)
        self.assertEqual(base.sample(_planes(8., .25), 0., 0.), 1.)
        self.assertEqual(base.record["lod_range"], [0., 0.])

    def test_threshold_after_filtering(self):
        clip = _bind(mode="CLIP", opacity=.5, threshold=.25)
        self.assertFalse(clip.blend)
        self.assertFalse(clip.keep(_planes(2.), 0., 0.))
        self.assertTrue(clip.keep(_planes(4.), 0., 0.))
        self.assertEqual(clip.record["coverage_sum"], 1.)
        self.assertEqual(clip.record["partial_fragments"], 0)
        self.assertEqual(_bind(opacity=.5).sample(_planes(2.), 0., 0.), .25)

    def test_perspective_and_bias_before_clamp(self):
        tri = _bind()
        p = _planes(4., u=0., dq=1.)
        # u = x/(1+x)，两个位置的纹素足迹分别为 4 和 1。
        self.assertEqual(tri.sample(p, 0., 0.), .75)
        self.assertEqual(tri.sample(p, 1., 0.), 1.)
        self.assertEqual(tri.record["lod_range"], [0., 2.])
        self.assertEqual(_bind(lod_bias=1.).sample(_planes(.25), 0., 0.), 0.)
        self.assertEqual(_bind(lod_bias=-1.).sample(_planes(8.), 0., 0.), .75)
        self.assertAlmostEqual(_bind(lod_bias=.5).sample(_planes(1.), 0., 0.), .25)

    def test_box_chain(self):
        reduced = masks._reduce([0., .25, .5, 1., 0., .75, .5, 1.], 4, 2)
        self.assertEqual(list(reduced), [.25, .75])
        for w, h in ((1, 2), (2, 1)):
            self.assertEqual(list(masks._reduce(reduced, w, h)), [.5])
        with self.assertRaises(QueryError):
            masks._reduce([0.]*6, 3, 2)
        with self.assertRaises(QueryError):
            masks._reduce([-.5, .5], 2, 1)
        with self.assertRaises(QueryError) as caught, time_budget(1.e-30):
            masks._reduce([0.]*4, 2, 2)
        self.assertEqual(caught.exception.code, "TIMEOUT")

    def test_lazy_shared_mips(self):
        cache = {}
        a, b = _bind(cache), _bind(cache, mode="CLIP")
        self.assertIs(a.chain, b.chain)
        a.sample(_planes(2.), 0., 0.)
        self.assertEqual(len(b.chain), 2)
        b.sample(_planes(4.), 0., 0.)
        self.assertEqual(len(a.chain), 3)
        self.assertEqual(a.record["lod_range"], [1., 1.])
        self.assertEqual(b.record["lod_range"], [2., 2.])


if __name__ == "__main__":
    unittest.main()
