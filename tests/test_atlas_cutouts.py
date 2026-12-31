"""离线检查硬裁切顺序、独立掩码坐标、透明阈值和实例归属。"""

from types import SimpleNamespace
import unittest

import BlenderTools as bt
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_cutouts import Cutout, _sample, bind_cutouts, validate_cutouts
from BlenderTools._core import QueryError


def _cut(alpha=1., threshold=.5):
    owner = SimpleNamespace(material_slots=[None])
    return Cutout(1, owner, 0, (alpha, threshold, None, None), {})


def _rect(index, depth, cut=None, flipped=False):
    corners = [(0, 0), (1, 0), (1, 1), (0, 1)]
    for tri in ((0, 1, 2), (0, 2, 3)):
        uv = [corners[i] for i in tri]
        clip = [(2*x-1, 2*y-1, depth, 1) for x, y in uv]
        pos = [(x, y, -2, 1-x, y) if flipped else (x, y, -2) for x, y in uv]
        yield index, clip, uv, pos, cut


def _screen(target, **kwargs):
    return _summary(target, (4, 4), (8, 8), 1, [(0, 0), (3, 0)], **kwargs)


class Cutouts(unittest.TestCase):
    def test_declarations(self):
        help_ = bt.help("atlas_projection")
        self.assertEqual((help_["max_instances"], help_["max_cutouts"]), (256, 64))
        for key in ("instancer_uids", "cutouts"):
            self.assertIn(key, help_["signature"])
        args = help_["example"]["args"]
        rule = dict(uid=1, slot=0, opacity=.5)
        for change in (dict(instancer_uids=[1]), dict(cutouts=[rule]*2), dict(cutouts=[rule]*65),
                       dict(cutouts=None), dict(cutouts=[{}]), dict(cutouts=[dict(rule, slot=True)]),
                       dict(cutouts=[dict(rule, opacity=-1)]), dict(cutouts=[dict(rule, threshold=float("nan"))]),
                       dict(cutouts=[dict(rule, node="Alpha")]), dict(cutouts=[dict(rule, layer="UV")]),
                       dict(cutouts=[dict(rule, dynamic=True)]), dict(cutouts=[dict(rule, alpha=1)])):
            self.assertEqual(bt.atlas_projection(**args, **change)["error"]["code"], "INVALID_ARGUMENT", change)

    def test_binding(self):
        args = [dict(uid=7, slot=1, node="Alpha", layer="UV", path=["Surface"], dynamic=True)]
        rules = validate_cutouts(args)
        args[0]["path"].clear()
        self.assertEqual(rules[7][1][-1].path, ("Surface",))
        with self.assertRaises(QueryError):
            bind_cutouts(rules, {})
        with self.assertRaises(QueryError):
            bind_cutouts(rules, {7: SimpleNamespace(material_slots=[])})

    def test_bilinear_taps(self):
        for mode, expected in (("CLIP", .5), ("EXTEND", 1), ("REPEAT", .625), ("MIRROR", 1)):
            self.assertEqual(_sample([1, .25], 2, 1, 0., .5, mode, True), expected)
        self.assertEqual(_sample([1, .25], 2, 1, -.25, .5, "REPEAT", False), .25)
        self.assertEqual(_sample([1, .25], 2, 1, -.25, .5, "MIRROR", False), 1.)
        with self.assertRaises(QueryError):
            _sample([1], 1, 1, float("inf"), 0., "EXTEND", True)

    def test_threshold_equality_and_depth(self):
        cut = _cut(.5)
        # 等于阈值时不写深度，后面的另一实例可见。
        blockers = [*_rect(-2, -.8, cut), *_rect(-3, -.5)]
        ids = [dict(parent_uid=7, source_uid=9, persistent_id=[i]) for i in (0, 1)]
        for order in (blockers, blockers[::-1]):
            view = _screen(_rect(0, 0), blockers=order, instances=ids)
            self.assertEqual(view["covered_pixels"], 0)
            self.assertEqual([o["pixels"] for o in view["occluders"]], [0, 16])
            self.assertEqual(view["samples"][0]["instance"], ids[1])
        self.assertEqual(cut.record["discarded_fragments"], 32)

    def test_independent_uv_and_silhouette(self):
        cut = _cut()
        cut.trace, cut.alpha, cut.w, cut.h = True, [0., 1.], 2, 1
        cut.mode, cut.linear = "EXTEND", False
        view = _screen(_rect(0, 0, cut, True))
        self.assertEqual(view["target_pixels"], 8)
        self.assertEqual(view["samples"][0]["uv"], [.125, .125])
        self.assertEqual(view["samples"][0]["depth"], 2.)
        self.assertFalse(view["samples"][1]["hit"])
        self.assertEqual(view["lod_range"], [1., 1.])
        self.assertEqual(cut.record["discarded_fragments"], 8)

    def test_unselected_slot_can_reveal_target(self):
        for alpha, expected in ((.5, 16), (.51, 0)):
            view = _screen([*_rect(-1, -.25, _cut(alpha)), *_rect(2, 0)])
            self.assertEqual(view["target_pixels"], expected)
            self.assertEqual(view["occluded_pixels"], 0)

    def test_perspective_mask(self):
        cut = _cut()
        cut.trace, cut.alpha, cut.w, cut.h = True, [0., 1.], 2, 1
        cut.mode, cut.linear = "EXTEND", False
        # 左边 w=1、右边 w=4，u=0.5 的投影分界应在屏幕宽度的 80%。
        tris = []
        for i, clip, uv, pos, _ in _rect(0, 0, cut, True):
            coords = [tuple(v*(4 if p[0] else 1) for v in row) for row, p in zip(clip, uv)]
            tris.append((i, coords, uv, pos, cut))
        self.assertEqual(_screen(tris)["target_pixels"], 12)


if __name__ == "__main__":
    unittest.main()
