"""离线交叉验证连续容限建议与非矩形图集的实际中心采样。"""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from test_atlas_edges import png
from tools.review_atlas_adaptive import CASES, _FACES, _FIXED, _MOVABLE, _RGB, _mask, _triangles


def geometry(p, scale):
    def quads(verts, faces):
        parts = []
        for a, b, c, d in faces:
            parts.extend([[verts[a], verts[b], verts[c]], [verts[a], verts[c], verts[d]]])
        return parts

    anchor = quads(_FIXED, [(0, 1, 2, 3)])
    old = quads([(17+x, 16+y) for x, y in _MOVABLE], _FACES)
    new = quads([(53+2*p+x*scale, p+y*scale) for x, y in _MOVABLE], _FACES)
    return [anchor, old], [anchor, new]


class AdaptiveAtlas(unittest.TestCase):
    def test_edited_or_incomplete_triangle_list(self):
        before, after = geometry(7, 1)
        _triangles(before, after, 7, 1)
        for kind in ("anchor", "repeated", "missing", "flipped", "moved"):
            invalid = deepcopy(after)
            if kind == "anchor":
                invalid[0][0][0] = (14, 15)
            elif kind == "repeated":
                invalid[1][0] = invalid[1][1]
            elif kind == "missing":
                invalid[1].pop()
            elif kind == "flipped":
                invalid[1][0].reverse()
            else:
                invalid[1][0][0] = (66, 7)
            with self.assertRaises(RuntimeError, msg=kind):
                _triangles(before, invalid, 7, 1)

    def test_coverage_and_spill(self):
        areas = []
        with TemporaryDirectory() as root:
            for name, limit, p, scale in CASES:
                with self.subTest(name=name):
                    opts = dict(levels=[2.5], filters=["TRILINEAR"], timeout=90)
                    result = bt.atlas_spacing(image_size=[128, 128], sample_domain="CONTINUOUS",
                                              max_error=limit, **opts)
                    self.assertTrue(result["ok"], result)
                    choice = result["data"]
                    self.assertEqual(choice["pack_args"], dict(image_size=[128, 128], margin_px=p))
                    self.assertEqual(choice["bake_args"], dict(margin_px=p))
                    _triangles(*geometry(p, scale), p, scale)
                    owners = _mask(p, scale)
                    self.assertEqual(owners.count(1), 3081)
                    areas.append(owners.count(2))
                    path = Path(root).resolve()/(name+".png")
                    path.write_bytes(png(128, 128, b"".join(_RGB[i] for i in _mask(p, scale, p))))
                    profile = inspect_stage(path, owners, 128, 128, p)["profile"]
                    read = bt.atlas_mipmaps(path=str(path), profile=profile, points=[[52, 24]], **opts)
                    self.assertTrue(read["ok"], read)
                    row, = read["data"]["results"]
                    self.assertLessEqual(row["max_error"], choice["results"][0]["error_bound"])
                    self.assertLessEqual(row["max_error"], limit)
                    self.assertEqual(row["samples"][0]["actual"], [255-(11-p), 11-p, 0])
                    self.assertEqual(row["foreign_pixels"] == 0, p == 11)
        self.assertEqual(areas, [1908, 2658, 3658])
