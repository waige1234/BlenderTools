"""斜边间距按横纵像素尺寸分别换算。临界值按精确分数比较。"""

import json
import math
import unittest

from BlenderTools._uv_clearance import IslandDistances
from BlenderTools._uv_pack_layout import pixel_clearance
from test_uv_islands import pinned
from test_uv_overlap import rectangle, separate
from test_uv_pack import moved, pack


A, B = (10, 0), (20, 0)
LEFT = [(.125, .125), (.75, .125), (.125, .75)]
RIGHT = [(.875, .875), (.25, .875), (.875, .25)]


def profile(*faces):
    uv, starts = [], [0]
    for face in faces:
        uv.extend(face)
        starts.append(len(uv))
    return uv, starts, list(range(len(faces)))


def measure(a, b, size, radius, **kwargs):
    profiles = {A: profile(a), B: profile(b)}
    boxes = {}
    for key, (uv, _, _) in profiles.items():
        x, y = zip(*uv)
        boxes[key] = min(x), min(y), max(x), max(y)
    result = pixel_clearance(boxes, set(), size, radius, profiles=profiles, **kwargs)
    json.dumps(result, allow_nan=False)
    return result


class SlopedTests(unittest.TestCase):
    def test_diagonal_distance_scales_per_axis(self):
        for size in ((32, 32), (32, 64), (64, 32), (64, 64), (128, 48), (2048, 2048)):
            w, h = size
            expected = .25*w*h/(w+h)
            r = measure(LEFT, RIGHT[::-1], size, 3, fixed={A, B})
            self.assertEqual((r["distance_metric"], r["box_min_gap_px"]), ("CHEBYSHEV", 0))
            self.assertEqual((r["refined_pairs"], r["cleared_pairs"]), (1, int(expected >= 6)))
            self.assertAlmostEqual(r["min_gap_px"], expected)
            self.assertEqual(r["status"], "PASS" if expected >= 6 else "FAIL")
            self.assertEqual(r["protected_conflicts"], int(expected < 6))

    def test_edge_exactly_at_requirement_and_one_step_short(self):
        equal = measure(LEFT, RIGHT, [64, 64], 4)
        self.assertEqual((equal["min_gap_px"], equal["status"]), (8, "PASS"))
        x = math.nextafter(.25, 0)
        right = [(.875, .875), (x, .875), (.875, x)]
        too_close = measure(LEFT, right, [64, 64], 4)
        self.assertEqual(too_close["status"], "FAIL")
        self.assertLess(too_close["min_gap_px"], 8)
        self.assertFalse(too_close["cleared_pairs"])

    def test_no_false_clearance_for_containment_crossing_or_touch(self):
        for b in (LEFT, rectangle(.25, .25, .125, .125), rectangle(.5, .25, .25, .25),
                  [(.75, .125), (.125, .75), (.75, .75)]):
            row = measure(LEFT, b, [64, 64], 1)
            self.assertEqual((row["min_gap_px"], row["cleared_pairs"], row["status"]), (0, 0, "FAIL"))

    def test_concave_contours_and_union_of_faces(self):
        elbow = [(.125, .125), (.75, .125), (.75, .25), (.25, .25), (.25, .75), (.125, .75)]
        other = rectangle(.375, .375, .125, .125)
        row = measure(elbow, other, [64, 64], 4)
        self.assertEqual((row["min_gap_px"], row["cleared_pairs"]), (8, 1))
        profiles = {A: profile(elbow, rectangle(.3, .375, .0625, .125)), B: profile(other)}
        distance = IslandDistances(profiles, (64, 64), [1000])
        self.assertAlmostEqual(distance.distance(A, B), .8)
        self.assertEqual(distance.distance(A, B), distance.distance(B, A))

    def test_broad_phase_allowance_budget_and_invalid_polygon(self):
        far = measure(rectangle(.125, .125, .125, .125), rectangle(.625, .625, .125, .125), [64, 64], 2)
        self.assertEqual((far["refined_pairs"], far["min_gap_px"]), (0, 24))
        boxes = {A: (.125, .125, .75, .75), B: (.25, .25, .875, .875)}
        clear = pixel_clearance(boxes, {(B, A)}, [64, 64], 3, profiles={})
        self.assertEqual((clear["refined_pairs"], clear["status"]), (0, "PASS"))
        self.assertEqual(measure(LEFT, RIGHT, [64, 64], 0)["refined_pairs"], 0)
        for data in (pixel_clearance(boxes, set(), [64, 64], 3, profiles={}),
                     measure(LEFT, [(0, 0), (.5, .5), (1, 1)], [64, 64], 3),
                     measure(LEFT, RIGHT, [64, 64], 3, budget=[12])):
            self.assertFalse(data["complete"])
            self.assertEqual(data["status"], "INCOMPLETE")
            self.assertIsNone(data["min_gap_px"])
            self.assertIsNone(data["conflict_total"])
        self.assertTrue(data["budget_exhausted"])

    def test_packing_preserves_fixed_diagonal_while_moving_another_island(self):
        geos = {10: pinned(separate(LEFT), 0), 20: pinned(separate(RIGHT), 1)}
        blocked, changes = pack(geos, image_size=[64, 32], margin_px=3)
        self.assertIn("PROTECTED_MARGIN", blocked["blockers"])
        self.assertFalse(changes)
        clear, changes = pack(geos, image_size=[64, 32], margin_px=2)
        self.assertEqual(clear["pixel_after"]["cleared_pairs"], 1)
        self.assertFalse(changes)
        geos[30] = pinned(separate(rectangle(.125, .125, .0625, .0625)))
        packed, changes = pack(geos, image_size=[256, 256], margin_px=3)
        self.assertEqual(set(changes), {30})
        self.assertEqual(packed["pixel_after"]["status"], "PASS")
        again, edits = pack(moved(geos, changes), image_size=[256, 256], margin_px=3)
        self.assertEqual(packed["pixel_after"], again["pixel_before"])
        self.assertFalse(edits)
