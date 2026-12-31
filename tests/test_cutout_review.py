"""独立复核的裁切边界、近远层、归属保护和动态采样。"""

from collections import Counter
from math import hypot, radians
import unittest

from tools import review_atlas_cutouts as review


class CutoutReview(unittest.TestCase):
    def test_nearest_layer(self):
        for stack in (review.STACK, review.STACK[::-1]):
            hits = Counter(review._front(x, y, stack, 1., False) for x in range(128) for y in range(128))
            self.assertEqual(hits, {None: 12288, "target": 2656, "A": 672, "C": 768})
        self.assertEqual(review._front(32, 79, ("back",), 1., False), "target")
        self.assertEqual(review._front(32, 79, ("A",), .4, False), "target")
        self.assertEqual(review._front(32, 79, ("A",), .7, False), "A")
        self.assertEqual(review._front(32, 80, ("A",), 1., False), "target")
        self.assertFalse(review._keep(1, 1, .8))
        self.assertTrue(review._keep(1, 1, .81))

    def test_discard_before_depth(self):
        receipt = dict(source_uid=10, mask_image_uid=11)
        trace = dict(image=dict(uid=11, size=[4, 4]), node="Cutout", layer="Atlas", slot=0, path=[],
                     extension="EXTEND", interpolation="Closest", matrix=[[1, 0, 0], [0, 1, 0]])
        row = dict(texture=trace, uid=10, slot=0, opacity=1., threshold=.5, tested_fragments=4608,
                   discarded_fragments=2304)
        self.assertEqual(review._cutouts([row], review.STACK, 1., False, receipt), (4608, 2304))
        for overrides in (dict(uid=9), dict(tested_fragments=3072), dict(texture=dict(trace, interpolation="Linear"))):
            with self.assertRaises(RuntimeError):
                review._cutouts([dict(row, **overrides)], review.STACK, 1., False, receipt)

    def test_instance_identity(self):
        ids = dict(A=4)
        rows = [dict(uid=4, parent_uid=4, source_uid=12, persistent_id=[0, 1], pixels=768)]
        result = review._instances(rows, dict(A=768), ids, 12)
        self.assertEqual(result["A"], dict(parent_uid=4, source_uid=12, persistent_id=[0, 1]))
        for overrides in (dict(uid=5), dict(source_uid=4), dict(parent_uid=12), dict(persistent_id=[]), dict(pixels=0)):
            with self.assertRaises(RuntimeError):
                review._instances([dict(rows[0], **overrides)], dict(A=768), ids, 12)

    def test_subframe_interpolation(self):
        matrix = review._matrix(2.5)
        self.assertAlmostEqual(hypot(matrix[0][0], matrix[1][0]), 4.625)
        self.assertAlmostEqual(hypot(matrix[0][1], matrix[1][1]), .875)
        self.assertEqual(review.KEYS[2.5][2], radians(15))
        self.assertEqual(review._coord(matrix, 31.5, 31.5), [.5478515625, -.109375])
        self.assertNotEqual(matrix[0][0], (review._matrix(2)[0][0]+review._matrix(3)[0][0])/2)

    def test_subframe_requires_its_own_render(self):
        spec = next(c for c in review.CASES if c[0] == "subframe")
        case = dict(name="subframe", sheet="subframe/main.png", sha256="a"*64, frame=2.5,
                    query=dict(frame=2, subframe=.5), occluders=list(review.STACK), samples=256,
                    method="NATIVE_SUBFRAME", cut_target=False, opacity=1., errors={},
                    ready=True, restored=True, repeat=True)
        for changes in (dict(samples=64), dict(method="RENDER_STILL"), dict(query=dict(frame=2, subframe=0)),
                        dict(restored=False), dict(repeat=False)):
            with self.assertRaisesRegex(RuntimeError, "恢复记录"):
                review._case(None, dict(case, **changes), spec, {})

    def test_target_holes_and_color(self):
        pixels = bytearray(128*128*3)
        for y in range(32, 96):
            for x in range(32, 96):
                if ((x-32)//16+(y-32)//16) % 4 >= 2:
                    i = 3*(128*y+x)
                    pixels[i:i+3] = bytes((round((x-31.5)*255/64), round((y-31.5)*255/64), 255))
        result = review._image(pixels, review._matrix(1), (), 1., True)
        self.assertEqual(result["visible"], 2048)
        self.assertLessEqual(result["max_direct_gap"], .5)
        pixels[3*(128*32+32)] = 1
        with self.assertRaises(RuntimeError):
            review._image(pixels, review._matrix(1), (), 1., True)
