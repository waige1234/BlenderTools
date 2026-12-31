"""同岛重复覆盖、面内折叠及结果完整性，不需要 Blender。"""

import json
import math
import sys
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _uv_overlap as overlap
from BlenderTools._uv_self_overlap import inspect_self
from test_uv import geometry, square


FOLD = [(0, 0), (1, 1), (0, 1), (1, 0)]
DIAGONAL = [(0, 1, 2), (0, 2, 3)]


def read(geo, *, epsilon=1e-6, limit=10, offset=0):
    return inspect_self(geo, epsilon, limit, offset=offset, context={"layer": "Main"})


def folded_pair():
    geo = geometry([(0, 1, 2, 3), (3, 2, 1, 0)], FOLD + FOLD[::-1])
    geo.uv_triangles = [DIAGONAL, DIAGONAL]
    return geo


class SelfOverlapTests(unittest.TestCase):
    def test_registered_query_and_arguments(self):
        info = bt.help("uv_self_overlaps")
        self.assertTrue(info["read_only"] and info["batch"])
        self.assertEqual(info["sources"], ["ORIGINAL", "EDIT", "EVALUATED"])
        with patch.dict(sys.modules, bpy=None):
            for source in info["sources"]:
                self.assertEqual(bt.uv_self_overlaps(source=source)["error"]["code"], "NO_HOST")
        for options in (dict(offset=-1), dict(limit=0), dict(epsilon=-1), dict(source="OTHER"),
                        dict(layer=""), dict(fields=["unexpected"])):
            with self.subTest(options=options):
                self.assertEqual(bt.uv_self_overlaps(**options)["error"]["code"], "INVALID_ARGUMENT")

    def test_shared_edge_and_point_contact(self):
        self.assertEqual(read(square())["status"], "PASS")
        shape = geometry([(0, 1, 2), (2, 1, 3), (2, 3, 4)],
                         [(0, 0), (1, 0), (0, 1), (0, 1), (1, 0), (1, 1), (0, 1), (1, 1), (0, 2)])
        self.assertEqual((read(shape)["island_count"], read(shape)["total"]), (1, 0))

    def test_folded_triangle_pair_and_split(self):
        geo = square()
        geo.uv[5] = (0, 0)
        self.assertEqual(read(geo)["items"], [dict(island=0, faces=[0, 1], kind="FACE_PAIR")])
        geo.uv[3] = (0, 0.9999)
        self.assertEqual(read(geo, epsilon=1e-6)["total"], 0)
        self.assertEqual(read(geo, epsilon=.001)["total"], 1)

    def test_different_islands_ignored_even_when_coincident(self):
        tri = [(0, 0), (1, 0), (0, 1)]
        geo = geometry([(0, 1, 2), (3, 4, 5)], tri*2)
        self.assertEqual((read(geo)["island_count"], read(geo)["total"]), (2, 0))
        self.assertEqual(overlap._report(geo, 1e-6, set(), 0, 10)["total"], 1)

    def test_tiny_cap_uses_exact_area(self):
        geo = square()
        geo.uv[5] = (.5, math.nextafter(.5, 0))
        self.assertEqual(read(geo)["total"], 1)
        geo.uv[5] = (.5, math.nextafter(.5, 1))
        self.assertEqual(read(geo)["total"], 0)

    def test_concave_face_depends_on_real_diagonal(self):
        geo = geometry([(0, 1, 2, 3)], [(0, 0), (1, 0), (.25, .25), (0, 1)])
        self.assertFalse(read(geo)["complete"])
        geo.uv_triangles = [DIAGONAL]
        self.assertEqual(read(geo)["status"], "PASS")
        geo.uv_triangles = [[(0, 1, 3), (1, 2, 3)]]
        self.assertEqual(read(geo)["items"], [dict(island=0, faces=[0, 0], kind="FOLDED_FACE")])

    def test_pairs_page_and_deduplication(self):
        rows = [read(folded_pair(), limit=1, offset=i) for i in range(4)]
        self.assertEqual(rows[0]["status"], "FAIL")
        self.assertEqual([r["next_offset"] for r in rows], [1, 2, None, None])
        self.assertEqual([r["items"][0]["faces"] for r in rows[:3]], [[0, 0], [0, 1], [1, 1]])
        self.assertEqual(rows[3]["items"], [])
        self.assertEqual(len({r["report_digest"] for r in rows}), 1)

    def test_invalid_face_keeps_known_evidence(self):
        geo = geometry([(0, 1, 2, 3), (4, 5, 6), (7, 8, 9)],
                       FOLD + [(0, 0), (1, 0), (2, 0), (math.nan, 1), (0, 0), (0, 1)])
        geo.uv_triangles = [DIAGONAL, [(0, 1, 2)], [(0, 1, 2)]]
        result = read(geo, limit=1)
        self.assertEqual((result["known_total"], result["total"], result["status"]), (1, None, "INCOMPLETE"))
        self.assertEqual(result["invalid_faces"], {"count": 2, "indices": [1], "truncated": True})
        json.dumps(result, allow_nan=False)

    def test_budgets_partial_evidence(self):
        for key, maximum, known in (("_MAX_WORK", 1, 0), ("_MAX_PAIRS", 1, 1)):
            with patch.object(overlap, key, maximum):
                result = read(folded_pair())
            self.assertTrue(result["budget_exhausted"])
            self.assertEqual((result["known_total"], result["total"], result["complete"]), (known, None, False))

    def test_missing_and_empty(self):
        self.assertEqual(read(None)["status"], "NO_UV")
        self.assertIsNone(read(geometry([], None))["total"])
        self.assertEqual(read(geometry([], []))["status"], "EMPTY")
