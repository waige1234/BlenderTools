"""普通 Python 检查面角域、边配对、有向面积与有限的 UV 证据。"""

import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError
from BlenderTools._uv import UV_FIELDS, inspect_uv


def geometry(faces, uv, marked=()):
    ids = {}
    face_edges = []
    for face in faces:
        edges = []
        for first, second in zip(face, face[1:] + face[:1]):
            pair = tuple(sorted((first, second)))
            edges.append(ids.setdefault(pair, len(ids)))
        face_edges.append(tuple(edges))
    return SimpleNamespace(vertices=[], edges=list(ids), faces=faces,
                           face_edges=face_edges, seams=[i in marked for i in range(len(ids))], uv=uv)


def square(marked=()):
    return geometry([(0, 1, 2), (2, 1, 3)],
                    [(0, 0), (1, 0), (0, 1), (0, 1), (1, 0), (1, 1)], marked)


class UVTests(unittest.TestCase):
    def test_marked_seam_alone_does_not_split(self):
        r = inspect_uv(square([1]), 0, 10)
        self.assertEqual(set(r), set(UV_FIELDS))
        self.assertEqual(r["bounds"], {"min": [0, 0], "max": [1, 1]})
        self.assertEqual(r["marked_seams"]["indices"], [1])
        self.assertEqual(r["islands"], 1)
        for name in ("outside_loops", "split_edges", "split_vertices", "zero_area_faces",
                     "mirrored_faces", "nonfinite_loops"):
            self.assertEqual(r[name], {"count": 0, "indices": [], "truncated": False})

    def test_one_end_split_and_tolerance(self):
        g = square()
        g.uv[3] = (0.125, 1)
        self.assertEqual(inspect_uv(g, 0.125, 1)["islands"], 1)
        result = inspect_uv(g, 0.124, 1)
        self.assertEqual(result["split_edges"]["indices"], [1])
        self.assertEqual(result["split_vertices"]["indices"], [2])
        self.assertEqual(result["marked_seams"]["count"], 0)
        self.assertEqual(result["islands"], 2)

    def test_same_winding_uses_vertex_identity(self):
        g = geometry([(0, 1, 2), (1, 2, 3)],
                     [(0, 0), (1, 0), (0, 1), (1, 0), (0, 1), (1, 1)])
        r = inspect_uv(g, 0, 1)
        self.assertEqual(r["mirrored_faces"]["indices"], [1])
        self.assertEqual(r["islands"], 1)
        self.assertEqual(r["split_edges"]["count"], 0)

    def test_vertex_only_and_overlap_do_not_join_faces(self):
        g = geometry([(0, 1, 2), (0, 3, 4)], [(0, 0), (1, 0), (0, 1)] * 2)
        self.assertEqual(inspect_uv(g, 0, 2)["islands"], 2)

    def test_nonmanifold_edge_does_not_join_first_two_faces(self):
        g = geometry([(0, 1, 2), (0, 1, 3), (0, 1, 4)], [(0, 0), (1, 0), (0, 1)] * 3)
        g.uv[6] = (0.5, 0)
        r = inspect_uv(g, 0, 3)
        self.assertEqual(r["islands"], 3)
        self.assertEqual(r["split_edges"]["count"], 0)
        self.assertEqual(r["split_vertices"]["indices"], [0])

    def test_nonfinite_corners_and_bounded_evidence(self):
        g = square()
        g.uv[0] = (-1, 2)
        g.uv[1] = (1.1, 0)
        g.uv[3] = (math.nan, 3)
        g.uv[4] = (math.inf, -1)
        r = inspect_uv(g, 0, 1)
        json.dumps(r, allow_nan=False)
        self.assertEqual(r["nonfinite_loops"], {"count": 2, "indices": [3], "truncated": True})
        self.assertEqual(r["outside_loops"], {"count": 2, "indices": [0], "truncated": True})
        self.assertEqual(r["bounds"], {"min": [-1, 0], "max": [1.1, 2]})
        self.assertEqual(r["islands"], 1)
        self.assertEqual(r["split_edges"]["count"], 0)

    def test_missing_layer_distinct_from_empty(self):
        g = square([1])
        g.uv = None
        absent = inspect_uv(g, 0, 1)
        self.assertEqual(absent["marked_seams"]["count"], 1)
        self.assertTrue(all(v is None for k, v in absent.items() if k != "marked_seams"))
        empty = inspect_uv(geometry([], []), 0, 1)
        self.assertIsNone(empty["bounds"])
        self.assertEqual(empty["islands"], 0)
        self.assertEqual(empty["nonfinite_loops"]["count"], 0)

    def test_area_threshold_and_large_translation(self):
        g = geometry([(0, 1, 2)], [(0, 0), (0, 0.25), (0.5, 0)])
        r = inspect_uv(g, 0.25, 1)
        self.assertEqual(r["zero_area_faces"]["count"], 1)
        self.assertEqual(r["mirrored_faces"]["count"], 0)
        g.uv = [(u + 1e9, v + 1e9) for u, v in g.uv]
        self.assertEqual(inspect_uv(g, 0, 1)["mirrored_faces"]["count"], 1)

    def test_ngon_and_cycle_of_faces(self):
        g = geometry([(0, 1, 2, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)])
        self.assertEqual(inspect_uv(g, 0, 1)["zero_area_faces"]["count"], 0)
        faces = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1)]
        points = [(0.5, 0.5), (0, 0), (1, 0), (1, 1), (0, 1)]
        g = geometry(faces, [points[v] for face in faces for v in face])
        self.assertEqual(inspect_uv(g, 0, 1)["islands"], 1)

    def test_invalid_loop_count_and_deadline(self):
        g = square()
        g.uv.pop()
        with self.assertRaises(QueryError) as exc:
            inspect_uv(g, 0, 1)
        self.assertEqual(exc.exception.code, "INVALID_GEOMETRY")
        with patch("BlenderTools._uv.check_time", side_effect=QueryError("TIMEOUT", "late")):
            with self.assertRaises(QueryError) as exc:
                inspect_uv(square(), 0, 1)
            self.assertEqual(exc.exception.code, "TIMEOUT")

    def test_mismatched_edge_indices_are_rejected(self):
        g = square()
        g.face_edges[0] = (1, 0, 2)
        with self.assertRaises(QueryError) as exc:
            inspect_uv(g, 0, 1)
        self.assertEqual(exc.exception.code, "INVALID_GEOMETRY")


if __name__ == "__main__":
    unittest.main()
