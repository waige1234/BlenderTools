"""离线验证候选归属及焊接新增拓扑冲突。"""

from math import dist
from random import Random
import unittest
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._topology import _duplicates
from BlenderTools._weld import analyze


def sample(points, faces, epsilon=0, wires=()):
    edges = dict.fromkeys(wires)
    for face in faces:
        for a, b in zip(face, face[1:] + face[:1]):
            edges[tuple(sorted((a, b)))] = None
    return analyze(points, list(edges), faces, epsilon)


OPEN = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0), (0, 0, 0), (0, -1, 0)]


class WeldTests(unittest.TestCase):
    def test_no_candidates_skip_topology(self):
        self.assertEqual(analyze([], [], [], 0), ({}, {}))
        self.assertEqual(analyze(OPEN[:3], None, None, 0.5), ({}, {}))

    def test_exact_subnormal_and_dense(self):
        for epsilon in (0, 5e-324, 0.1):
            points = [(1e30, 0, 0), (2, 0, 0), (1e30, 0, 0), (1e30, 0, 0)]
            self.assertEqual(analyze(points, [], [], epsilon), ({2: 0, 3: 0}, {}))
        points = [(i / 10000, 0, 0) for i in range(2000)] + [(0, 0, 0)] * 2000
        self.assertEqual(analyze(points, [], [], 1), (dict.fromkeys(range(1, 4000), 0), {}))

    def test_threshold_and_spatial_cells(self):
        points = [(-1, 0, 0), (0, 0, 0), (2, 0, 0), (2.8, 0.8, 0), (-1, 0, 0)]
        self.assertEqual(analyze(points, [], [], 1), ({1: 0, 4: 0}, {}))
        # 包围盒对角距离超过阈值，但各点间距都符合阈值。
        points = [(0, 0, 0), (0.9, 0, 0), (0.45, 0.8, 0), (0, 0, 0.1)]
        self.assertEqual(analyze(points, [], [], 1), ({1: 0, 2: 0, 3: 0}, {}))

    def test_chain_bridge_and_non_clique(self):
        for coords in ((0, 0.75, 1.5), (0, 1.5, 0.75), (0.75, 0, 1.5)):
            with self.subTest(coords=coords):
                points = [(x, 0, 0) for x in (*coords, coords[2])]
                mapping, conflicts = analyze(points, [], [], 1)
                self.assertEqual(conflicts, {"ambiguous_vertices": [2, 3]})
                self.assertEqual(mapping, {} if coords[1] == 1.5 else {1: 0})

    def test_sources_match_topology_and_targets_are_direct(self):
        rng = Random(489)
        points = [tuple(rng.randrange(-5, 6) / 8 for _ in range(3)) for _ in range(250)]
        for epsilon in (0, 0.13, 0.25, 0.5):
            mapping, conflicts = analyze(points, [], [], epsilon)
            sources = sorted([*mapping, *conflicts.get("ambiguous_vertices", ())])
            self.assertEqual(sources, list(_duplicates(points, epsilon)))
            for i, target in mapping.items():
                self.assertLess(target, i)
                self.assertNotIn(target, sources)
                self.assertLessEqual(dist(points[i], points[target]), epsilon)

    def test_open_triangles_join_along_edge(self):
        faces = [(0, 1, 2), (3, 4, 5)]
        self.assertEqual(sample(OPEN, faces), ({3: 1, 4: 0}, {}))
        # 最低序号顶点也可以是孤点。
        points = [OPEN[0], *OPEN]
        self.assertEqual(sample(points, [(1, 2, 3), (4, 5, 6)]), ({1: 0, 4: 2, 5: 0}, {}))

    def test_collapsed_edges_and_non_adjacent_face_corners(self):
        self.assertEqual(sample(OPEN, [(0, 4, 2)])[1], {"collapsed_edges": [0], "collapsed_faces": [0]})
        self.assertEqual(sample(OPEN, [(0, 1, 4, 2)])[1], {"collapsed_faces": [0]})

    def test_face_area_can_collapse_without_losing_corners(self):
        for height in (0.1, 0.001):
            points = [(0, 0, 0), (-1, 0, 0), (1, 0, 0), (0, height, 0)]
            self.assertEqual(sample(points, [(1, 2, 3)], 0.125), ({3: 0}, {"collapsed_faces": [0]}))

    def test_duplicate_face_ignores_rotation_and_winding(self):
        for other in ((2, 3, 4), (3, 2, 4)):
            self.assertEqual(sample(OPEN, [(0, 1, 2), other])[1]["duplicate_faces"], [1])

    def test_merge_uses_original_edge_index_for_winding_and_radial_conflicts(self):
        self.assertEqual(sample(OPEN, [(0, 1, 2), (4, 3, 5)])[1], {"winding_conflicts": [0]})
        faces = [(0, 1, 2), (3, 4, 5), (4, 3, 6)]
        self.assertEqual(sample(OPEN + [(0, 0, 1)], faces)[1], {"multi_face_edges": [0]})

    def test_fans_need_a_chain_of_common_edges(self):
        points = [(0, 0, 0), (-1, 0, 0), (0, 1, 0), (0, 0, 0), (1, 0, 0), (0, -1, 0)]
        faces = [(0, 1, 2), (3, 4, 5)]
        self.assertEqual(sample(points, faces, wires=[(1, 4)])[1], {"disconnected_vertices": [0]})
        self.assertEqual(sample(points, [], wires=[(0, 1), (3, 1), (3, 2)]), ({3: 0}, {}))
        # 第三个来源面从中间衔接前两个来源，首尾仍然仅共用顶点。
        self.assertEqual(sample(points + [(0, 0, 0)], [*faces, (6, 2, 4)]), ({3: 0, 6: 0}, {}))

    def test_closed_shells_would_share_only_one_vertex(self):
        points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                  (0, 0, 0), (-1, 0, 0), (0, -1, 0), (0, 0, -1)]
        faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3),
                 (4, 5, 6), (4, 7, 5), (4, 6, 7), (5, 7, 6)]
        self.assertEqual(sample(points, faces), ({4: 0}, {"disconnected_vertices": [0]}))

    def test_shared_edge_cannot_hide_new_fans(self):
        points = OPEN + [(2, 0, 1), (2, 1, 1), (-2, 0, 1), (-2, 1, 1)]
        faces = [(0, 1, 2), (3, 4, 5), (0, 6, 7)]
        # 第三个面在 0 处原本已分离，前两个面焊接后仍只两组。
        self.assertEqual(sample(points, faces)[1], {})
        # 4 处也有独立的一组，焊接后从各两组变成共三组。
        self.assertEqual(sample(points, [*faces, (4, 8, 9)])[1], {"disconnected_vertices": [0]})

    def test_unrelated_preexisting_defects_do_not_block(self):
        points = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (-1, 0, 0), (0, -1, 0),
                  (0, 0, 0)]
        for faces in ([(0, 1, 2), (0, 4, 5)], [(0, 1, 2), (0, 1, 3)], [(0, 1, 2)] * 3):
            self.assertEqual(sample(points, faces), ({6: 0}, {}))

    def test_bad_coordinates_or_indices(self):
        with self.assertRaises(QueryError) as error:
            analyze([(0, 0, float("nan"))], [], [], 0.1)
        self.assertEqual(error.exception.code, "INVALID_RESULT")
        for edges, faces in (([(-1, 0)], []), ([], [(0, 1, 6)]), ([], [(0, 1, 2)])):
            with self.assertRaises(QueryError) as error:
                analyze(OPEN, edges, faces, 0)
            self.assertEqual(error.exception.code, "INVALID_GEOMETRY")

    def test_deadline_during_candidate_and_topology_scan(self):
        for allowed in (1, len(OPEN) + 2):
            with patch("BlenderTools._core.monotonic", side_effect=[0] * allowed + [2]):
                with time_budget(1), self.assertRaises(QueryError) as error:
                    sample(OPEN, [(0, 1, 2), (3, 4, 5)])
            self.assertEqual(error.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
