"""按原始面角序号核对岛级汇总、单位块、连续性与预检的实际数值。"""

from copy import deepcopy
import json
import math
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._core import QueryError
from BlenderTools._uv_edit import transform
from BlenderTools._uv_islands import analyze
from test_uv import geometry, square


def pinned(geo, *indices):
    geo.pins = [i in indices for i in range(len(geo.uv))]
    return geo


def strip():
    # 面 0 和 2 相接于整块边界，面 1 单独落在负块。
    return geometry([(0, 1, 4, 3), (6, 7, 8), (1, 2, 5, 4)],
                    [(0, 0), (1, 0), (1, 1), (0, 1), (-1, 0), (0, 0), (-1, 1),
                     (1, 0), (2, 0), (2, 1), (1, 1)], marked=[1])


def plan(geo, **kwargs):
    args = {"uid": 1, "layer": "UV", "islands": [0], **kwargs}
    spec = bt._prepare("plan_uv_transform", args).spec
    return transform(geo, spec)


class IslandTests(unittest.TestCase):
    def test_paging_keeps_complete_counts_and_original_indices(self):
        result = analyze(pinned(strip(), 1, 2, 5, 9), 0, 1)
        self.assertEqual(result.groups, {0: [0, 2], 1: [1]})
        p = result.page(0, 1)
        self.assertEqual((p["total"], p["next_offset"], p["tile_count"]), (2, 1, 3))
        self.assertEqual((p["cross_tile_islands"], p["cross_tile_faces"]), (1, 0))
        self.assertTrue(p["tiles_complete"] and p["tiles_truncated"])
        self.assertEqual(p["pinned_loops"], {"count": 4, "indices": [1], "truncated": True})
        self.assertEqual(p["next_tile_offset"], 1)
        self.assertEqual(result.page(1, 1, 1)["tiles"],
                         [{"u": 0, "v": 0, "udim": 1001, "faces": 1, "islands": 1}])
        a, = p["items"]
        self.assertEqual((a["id"], a["faces"], a["loops"], a["area"]), (0, 2, 8, 2))
        self.assertEqual(a["face_indices"], {"count": 2, "indices": [0], "truncated": True})
        self.assertEqual(a["pinned_loops"]["count"], 3)
        self.assertTrue(a["cross_tile"])
        self.assertEqual(a["tile_count"], 2)
        q = result.page(p["next_offset"], 1)
        b, = q["items"]
        self.assertIsNone(q["next_offset"])
        self.assertEqual(b["tiles"], [{"u": -1, "v": 0, "udim": None}])
        self.assertEqual(b["pinned_loops"]["indices"], [5])
        self.assertEqual(result.page(2, 1)["items"], [])

    def test_area_uses_absolute_face_areas_and_tiles_are_unique(self):
        geo = geometry([(0, 1, 2), (1, 2, 3), (4, 5, 6)],
                       [(0, 0), (1, 0), (0, 1), (1, 0), (0, 1), (1, 1),
                        (0, 0), (1, 0), (0, 1)])
        p = analyze(pinned(geo), 0, 10).page(0, 10)
        self.assertEqual([(a["id"], a["area"]) for a in p["items"]], [(0, 1), (2, 0.5)])
        self.assertEqual(p["tiles"], [{"u": 0, "v": 0, "udim": 1001, "faces": 3, "islands": 2}])

    def test_partial_coverage_does_not_claim_complete_totals(self):
        geo = pinned(strip(), 5)
        geo.uv[5] = (math.nan, math.inf)
        geo.uv[8] = (1e30, 0)
        p = analyze(geo, 0, 10).page(0, 10)
        json.dumps(p, allow_nan=False)
        self.assertEqual(p["invalid_faces"]["indices"], [1])
        self.assertEqual(p["unknown_tile_faces"]["indices"], [2])
        self.assertEqual(p["pinned_loops"]["indices"], [5])
        self.assertEqual(p["total"], 1)
        self.assertFalse(p["tiles_complete"])
        for name in ("tile_count", "cross_tile_islands", "cross_tile_faces"):
            self.assertIsNone(p[name])
        self.assertIsNone(p["items"][0]["cross_tile"])

    def test_empty_mismatched_pins_and_deadline(self):
        empty = analyze(pinned(geometry([], [])), 0, 1).page(0, 1)
        self.assertEqual((empty["total"], empty["tile_count"]), (0, 0))
        geo = pinned(square())
        geo.pins.pop()
        with self.assertRaises(QueryError) as exc:
            analyze(geo, 0, 1)
        self.assertEqual(exc.exception.code, "INVALID_GEOMETRY")
        result = analyze(pinned(square()), 0, 1)
        with patch("BlenderTools._core.check_time", side_effect=QueryError("TIMEOUT", "late")):
            with self.assertRaises(QueryError) as exc:
                result.page(0, 1)
        self.assertEqual(exc.exception.code, "TIMEOUT")


class TransformTests(unittest.TestCase):
    def test_scale_then_rotate_then_translate_only_chosen_island(self):
        geo = pinned(strip(), 5)
        original = deepcopy(geo)
        details, issues, updates = plan(geo, pivot=[1, 0], scale=[0.5, 1], rotation=90,
                                        translate=[2, 3], limit=1)
        self.assertEqual(geo, original)
        self.assertFalse(issues)
        self.assertEqual(updates, {i: (3 - y, 3 + (x - 1) / 2)
                                   for i, (x, y) in enumerate(geo.uv) if i < 4 or i >= 7})
        self.assertEqual(details["changed_loops"], 8)
        self.assertEqual(details["uv_before"]["bounds"], {"min": [0, 0], "max": [2, 1]})
        self.assertEqual(details["uv_after"]["bounds"], {"min": [2, 2.5], "max": [3, 3.5]})
        self.assertEqual(details["uv_after"]["area"], 1)

    def test_exact_pivot_and_all_moving_pins(self):
        geo = pinned(square(), 0)
        details, issues, updates = plan(geo, rotation=-90, pivot=[0, 0])
        self.assertFalse(issues)
        self.assertNotIn(0, updates)
        self.assertEqual(details["changed_loops"], 5)
        self.assertEqual(updates[1], (0, -1))
        _, issues, _ = plan(pinned(strip(), 1, 2, 5, 9), islands=[0, 1],
                            translate=[0, 0.125], limit=1)
        self.assertEqual(issues["pinned_loops"], [1, 2, 5, 9])

    def test_closing_a_split_is_blocked(self):
        geo = pinned(square())
        geo.uv[3:] = [(x + 2, y) for x, y in geo.uv[3:]]
        self.assertEqual(analyze(geo, 0, 1).groups, {0: [0], 1: [1]})
        self.assertTrue(plan(geo, islands=[1], translate=[-2, 0])[1])

    def test_no_guess_for_multi_face_edges(self):
        geo = pinned(geometry([(0, 1, 2), (0, 1, 3), (0, 1, 4)],
                              [(0, 0), (1, 0), (0, 1)] * 3))
        self.assertEqual(len(analyze(geo, 0, 1).groups), 3)
        self.assertEqual(plan(geo, translate=[0, 1])[1], {"multi_face_edges": [0]})

    def test_a_new_split_can_leave_island_count_unchanged(self):
        # 中心扇面仍可从另一侧绕回。只比较连通分量会漏掉一条新断边。
        faces = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1)]
        points = [(0.5, 0.5), (0, 0), (1, 0), (1, 1), (0, 1)]
        geo = pinned(geometry(faces, [points[v] for face in faces for v in face]))
        geo.uv[1] = (0.0625, 0)
        scaled = deepcopy(geo)
        scaled.uv = [(4 * x, y) for x, y in geo.uv]
        a, b = (analyze(g, 0.125, 1) for g in (geo, scaled))
        self.assertEqual(a.groups, b.groups)
        self.assertEqual((len(a.split_ids), len(b.split_ids)), (0, 1))
        self.assertTrue(plan(geo, epsilon=0.125, scale=[4, 1])[1])

    def test_float32_rounding_and_unknown_tiles(self):
        geo = pinned(square())
        geo.uv = [(x + 1, y) for x, y in geo.uv]
        details, issues, updates = plan(geo, translate=[2**-27, 0])
        self.assertFalse(issues or updates)
        self.assertEqual(details["changed_loops"], 0)
        # 2**24 + 1 在宿主精度下回到 2**24，变换会把两个面压成线。
        _, collapse, _ = plan(pinned(square()), translate=[2**24, 0])
        self.assertEqual(collapse["degenerate_or_flipped_faces"], [0, 1])
        _, unknown, _ = plan(geo, scale=[1e8, 1])
        self.assertEqual(unknown["unknown_tile_faces"], [0, 1])

    def test_overflow_discards_all_updates(self):
        details, issues, updates = plan(pinned(square()), scale=[1e39, 1], translate=[0, 1])
        self.assertEqual(issues["overflow_loops"], [1, 4, 5])
        self.assertIsNone(details["uv_after"])
        self.assertFalse(updates)

    def test_one_short_edge_can_collapse_without_zero_area(self):
        geo = pinned(geometry([(0, 1, 2, 3)], [(0, 0), (2**-25, 0), (1, 1), (0, 1)]))
        details, issues, _ = plan(geo, translate=[1, 0])
        self.assertEqual(details["uv_after"]["area"], 0.5)
        self.assertEqual(issues, {"collapsed_edge_loops": [0]})

    def test_large_pivot_with_compensating_translation(self):
        geo = pinned(geometry([(0, 1, 2, 3)], [(0, 0), (3, 0), (3, 3), (0, 3)]))
        d = 2**54
        details, issues, updates = plan(geo, rotation=90, pivot=[d, 0], translate=[-d, d])
        self.assertFalse(issues)
        self.assertEqual(details["uv_after"]["area"], 9)
        self.assertEqual(updates, {1: (0, 3), 2: (-3, 3), 3: (-3, 0)})

    def test_tiny_negative_angle_does_not_round_to_full_turn(self):
        _, issues, updates = plan(pinned(square()), rotation=-1e-20)
        self.assertFalse(issues)
        self.assertLess(updates[1][1], 0)

    def test_non_seed_face_number_cannot_select_an_island(self):
        with self.assertRaises(QueryError) as exc:
            plan(pinned(strip()), islands=[0, 2], translate=[1, 0])
        self.assertEqual(exc.exception.code, "UV_ISLAND_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
