"""无需 Blender 的拓扑、数量及证据序号用例。"""

from math import dist
from random import Random
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._topology import TOPOLOGY_FIELDS, inspect_topology


def sample(vertices=(), faces=(), wires=()):
    edges = list(wires)
    indices = {tuple(sorted(pair)): i for i, pair in enumerate(edges)}
    sides = []
    for face in faces:
        ring = []
        for a, b in zip(face, face[1:] + face[:1]):
            edge = tuple(sorted((a, b)))
            if edge not in indices:
                indices[edge] = len(edges)
                edges.append((a, b))
            ring.append(indices[edge])
        sides.append(tuple(ring))
    return SimpleNamespace(vertices=vertices, edges=edges, faces=faces, face_edges=sides,
                           normals=[(0, 0, 1)] * len(faces), materials=[0] * len(faces), slots=0)


QUAD = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]


class TopologyTests(unittest.TestCase):
    def test_empty_and_closed(self):
        cube = sample(QUAD + [(x, y, 1) for x, y, _ in QUAD],
                      [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                       (2, 3, 7, 6), (3, 0, 4, 7)])
        for data in (sample(), cube):
            result = inspect_topology(data, 1e-6, 3)
            self.assertEqual(tuple(result), TOPOLOGY_FIELDS)
            for field, value in result.items():
                self.assertEqual(value, {"count": 0, "indices": [], "truncated": False}, field)

    def test_boundary_wire_isolated_and_samples(self):
        data = sample(QUAD + [(0, 0, 1), (0, 0, 2)], [(0, 1, 2, 3)], [(0, 4)])
        r = inspect_topology(data, 0, 2)
        self.assertEqual(r["boundary_edges"], {"count": 4, "indices": [1, 2], "truncated": True})
        self.assertEqual(r["isolated_vertices"]["indices"], [5])
        self.assertEqual(r["wire_edges"]["indices"], [0])
        self.assertEqual(r["non_manifold_edges"]["count"], 5)
        self.assertEqual(r["multi_face_edges"]["count"], 0)
        self.assertEqual(r["disconnected_vertices"]["count"], 0)

    def test_shells_sharing_only_a_vertex_have_no_bad_edge(self):
        vertices = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                    (-1, 0, 0), (0, -1, 0), (0, 0, -1)]
        faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3),
                 (0, 4, 5), (0, 6, 4), (0, 5, 6), (4, 6, 5)]
        r = inspect_topology(sample(vertices, faces), 0, 5)
        self.assertEqual(r["non_manifold_edges"]["count"], 0)
        self.assertEqual(r["winding_conflicts"]["count"], 0)
        self.assertEqual(r["disconnected_vertices"]["indices"], [0])

    def test_fans_link_locally_and_transitively(self):
        points = QUAD + [(-1, 1, 0), (-1, 0, 0), (-2, 0, 0), (-3, 0, 0)]
        faces = [(0, 1, 2), (0, 3, 4), (1, 4, 5)]
        data = sample(points, faces, wires=[(2, 3), (6, 7)])
        r = inspect_topology(data, 0, 2)
        self.assertEqual(r["disconnected_vertices"], {"count": 3, "indices": [0, 1], "truncated": True})
        # 新面在顶点 0 处通过邻边把之前两个面扇连接。线框没有连通作用。
        faces.append((0, 2, 3))
        r = inspect_topology(sample(points, faces), 0, 10)
        self.assertEqual(r["disconnected_vertices"]["indices"], [1, 4])

    def test_large_number_of_fans_is_counted_once(self):
        points = [(0, 0, 0)] + [(i, i % 2, 1) for i in range(600)]
        faces = [(0, i, i + 1) for i in range(1, 601, 2)]
        r = inspect_topology(sample(points, faces), 0, 1)
        self.assertEqual(r["disconnected_vertices"], {"count": 1, "indices": [0], "truncated": False})

    def test_winding_conflict_is_distinct_from_radial_count(self):
        data = sample(QUAD, [(0, 1, 2), (2, 0, 3)])
        r = inspect_topology(data, 0, 5)
        self.assertEqual(r["winding_conflicts"]["indices"], [2])
        self.assertEqual(r["non_manifold_edges"]["indices"], [0, 1, 3, 4])
        data = sample(QUAD + [(1, 1, 1)], [(0, 1, 2), (0, 2, 3), (2, 0, 4)])
        r = inspect_topology(data, 0, 5)
        self.assertEqual(r["winding_conflicts"]["count"], 0)
        self.assertEqual(r["multi_face_edges"]["indices"], [2])
        self.assertEqual(r["non_manifold_edges"]["count"], 7)
        self.assertEqual(r["disconnected_vertices"]["count"], 0)

    def test_duplicate_ids_ignore_direction_and_cyclic_shift(self):
        r = inspect_topology(sample(QUAD, [(0, 1, 2, 3), (2, 3, 0, 1), (0, 3, 2, 1),
                                           (0, 2, 1, 3)], [(0, 1), (1, 0)]), 0, 5)
        self.assertEqual(r["duplicate_edges"]["indices"], [1])
        self.assertEqual(r["duplicate_faces"]["indices"], [1, 2])
        self.assertEqual(r["degenerate_faces"]["indices"], [3])

    def test_same_face_does_not_count_twice_on_one_edge(self):
        data = sample(QUAD, [(0, 1, 2, 1)])
        r = inspect_topology(data, 0, 5)
        self.assertEqual(r["boundary_edges"]["indices"], [0, 1])
        self.assertEqual(r["degenerate_faces"]["indices"], [0])

    def test_distance_includes_threshold_and_previous_duplicates(self):
        data = sample([(-1, 0, 0), (0, 0, 0), (1, 0, 0), (1, 0, 0), (1.8, .8, 0)],
                      wires=[(0, 1), (2, 3), (3, 4)])
        r = inspect_topology(data, 1, 2)
        self.assertEqual(r["duplicate_vertices"], {"count": 3, "indices": [1, 2], "truncated": True})
        self.assertEqual(r["short_edges"]["indices"], [0, 1])
        for epsilon in (0, 5e-324):
            r = inspect_topology(data, epsilon, 2)
            self.assertEqual(r["duplicate_vertices"]["indices"], [3])
            self.assertEqual(r["short_edges"]["indices"], [1])

    def test_spatial_search_matches_brute_force(self):
        rng = Random(1729)
        points = [tuple(rng.uniform(-1, 1) for _ in range(3)) for _ in range(100)]
        for eps in (0.04, 0.25, 0.8):
            expected = [i for i, p in enumerate(points) if any(dist(p, q) <= eps for q in points[:i])]
            r = inspect_topology(sample(points), eps, 100)
            self.assertEqual(r["duplicate_vertices"]["indices"], expected)

    def test_normals_materials_and_translated_area(self):
        data = sample([(x + 10**9, y + 10**9, 0) for x, y, _ in QUAD], [(0, 1, 2), (0, 2, 3)])
        data.normals = [(0, 0, 0), (float("nan"), 1, 0)]
        data.materials = [0, 1]
        r = inspect_topology(data, .5, 5)
        self.assertEqual(r["degenerate_faces"]["count"], 0)
        self.assertEqual(r["invalid_normals"]["indices"], [0, 1])
        self.assertEqual(r["invalid_materials"]["indices"], [1])
        data.slots = 2
        data.materials[0] = -1
        r = inspect_topology(data, 1, 5)
        self.assertEqual(r["degenerate_faces"]["indices"], [0, 1])
        self.assertEqual(r["invalid_materials"]["indices"], [0])

    def test_malformed_snapshots_fail_instead_of_negative_indexing(self):
        data = sample(QUAD, [(0, 1, 2)])
        data.face_edges[0] = (-1, 1, 2)
        for broken in (data, sample(QUAD, wires=[(0, -1)])):
            with self.assertRaises(QueryError) as error:
                inspect_topology(broken, 1e-6, 5)
            self.assertEqual(error.exception.code, "INVALID_GEOMETRY")
        with self.assertRaises(QueryError) as error:
            inspect_topology(sample([(0, 0, float("inf"))]), 1e-6, 5)
        self.assertEqual(error.exception.code, "INVALID_RESULT")

    def test_deadline_while_scanning(self):
        with patch("BlenderTools._core.monotonic", side_effect=[1.0, 1.1, 1.2, 2.0]):
            with time_budget(1), self.assertRaises(QueryError) as error:
                inspect_topology(sample(QUAD), 0, 2)
        self.assertEqual(error.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
