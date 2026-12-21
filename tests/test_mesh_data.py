"""用手工构造的焊接前后快照，独立核对各域的值和面角对应关系。"""

from copy import deepcopy
import unittest

from BlenderTools._mesh_data import MeshData, QueryError


def snapshots():
    # 两个三角形只在空间中共边。焊接 3→1、5→2 后仍保留两套不同的面角 UV。
    a, b, c, d = (0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)
    raised = (1, 0, 0.5)
    weight = ((0, 0.75), (1, 0.25))
    uv = ((0, 0), (1, 0), (0, 1), (0.6, 0.1), (1, 1), (0.1, 0.6))
    meta = {"materials": [17, 23], "uv": [("UV", True, True, False)],
            "keys": ("Basis", "Raised")}
    before = MeshData(
        points=[a, b, c, b, d, c],
        edges=[(0, 1), (1, 2), (2, 0), (3, 4), (4, 5), (5, 3)],
        faces=[(0, 1, 2), (3, 4, 5)],
        weights=[(), weight, (), weight, (), ()],
        keys=((a, b, c, b, d, c), (a, raised, c, raised, d, c)),
        edge_flags=[False, True, False, False, False, True],
        face_flags=[(0, False), (1, True)],
        layers={"UV": ("CORNER", "FLOAT2", uv),
                "points": ("POINT", "INT", (5, 6, 7, 6, 8, 7)),
                "edges": ("EDGE", "INT", (10, 11, 12, 13, 14, 11)),
                "faces": ("FACE", "INT", (21, 22))},
        meta=meta, unsupported=[],
    )
    # 输出点序为 D A C B。交换两面顺序，各自循环改变首角，并将边重排、反向。
    after = MeshData(
        points=[d, a, c, b],
        edges=[(2, 0), (2, 3), (3, 1), (0, 3), (1, 2)],
        faces=[(2, 3, 0), (3, 2, 1)],
        weights=[(), (), (), weight],
        keys=((d, a, c, b), (d, a, c, raised)),
        edge_flags=[False, True, False, False, False],
        face_flags=[(1, True), (0, False)],
        layers={"UV": ("CORNER", "FLOAT2", (uv[5], uv[3], uv[4], uv[1], uv[2], uv[0])),
                "points": ("POINT", "INT", (8, 5, 7, 6)),
                "edges": ("EDGE", "INT", (14, 11, 10, 13, 12)),
                "faces": ("FACE", "INT", (22, 21))},
        meta=deepcopy(meta), unsupported=[],
    )
    return before, after


class MeshDataTests(unittest.TestCase):
    def setUp(self):
        self.before, self.after = snapshots()
        self.mapping = {3: 1, 5: 2}
        self.order = [4, 0, 2, 1]

    def assert_mismatch(self, result):
        with self.assertRaises(QueryError) as error:
            self.before.verify(result, self.mapping, self.order)
        self.assertEqual(error.exception.code, "ATTRIBUTE_MISMATCH")

    def test_weld_preserves_split_uv_materials_and_cyclic_face_order(self):
        self.assertEqual(self.before.conflicts(self.mapping), {})
        self.before.verify(self.after, self.mapping, self.order)
        self.assertEqual(self.after.counts(), {
            "vertices": 4, "edges": 5, "polygons": 2, "loops": 6, "uv_layers": 1,
            "slots": 2, "shape_keys": 2, "weighted_vertices": 1, "marked_seams": 1,
        })

    def test_vertex_conflicts_identify_sources_not_targets(self):
        self.before.weights[3] = ((0, 1.0),)
        basis, raised = self.before.keys
        self.before.keys = (basis, raised[:5] + ((0, 1, 0.1),))
        self.before.layers["points"] = ("POINT", "INT", (5, 6, 7, 9, 8, 7))
        self.assertEqual(self.before.conflicts(self.mapping), {
            "weight_vertices": [3], "shape_vertices": [5], "attribute_vertices": [3],
        })

    def test_collapsing_reversed_edges_must_agree_on_seam_and_attributes(self):
        self.before.edge_flags[5] = False
        self.before.layers["edges"] = ("EDGE", "INT", (10, 11, 12, 13, 14, 99))
        self.assertEqual(self.before.conflicts(self.mapping), {
            "seam_edges": [5], "attribute_edges": [5],
        })
        self.assertEqual(self.before.conflicts({3: 1}), {})

    def test_reversing_face_even_with_its_uv_is_rejected(self):
        self.after.faces[0] = (2, 0, 3)
        domain, kind, uv = self.after.layers["UV"]
        self.after.layers["UV"] = (domain, kind, (uv[0], uv[2], uv[1]) + uv[3:])
        self.assert_mismatch(self.after)

    def test_attribute_values_on_each_domain_are_checked(self):
        for name in self.after.layers:
            with self.subTest(layer=name):
                changed = deepcopy(self.after)
                domain, kind, values = changed.layers[name]
                changed.layers[name] = (domain, kind, (values[1], values[0]) + values[2:])
                self.assert_mismatch(changed)
                self.assertNotEqual(self.after.signature(), changed.signature())

    def test_face_flags_and_slot_identities_are_checked(self):
        for flags in ((0, True), (1, False)):
            with self.subTest(flags=flags):
                changed = deepcopy(self.after)
                changed.face_flags[0] = flags
                self.assert_mismatch(changed)
        self.after.meta["materials"].reverse()
        self.assert_mismatch(self.after)

    def test_layer_loss_addition_and_schema_changes_are_rejected(self):
        for action in ("missing", "extra", "domain", "type", "unsupported"):
            with self.subTest(action=action):
                changed = deepcopy(self.after)
                if action == "missing":
                    del changed.layers["UV"]
                elif action == "extra":
                    changed.layers["unexpected"] = ("FACE", "BOOLEAN", (False, False))
                elif action == "domain":
                    changed.layers["faces"] = ("POINT", "INT", (22, 21, 0, 0))
                elif action == "type":
                    changed.layers["faces"] = ("FACE", "FLOAT", (22.0, 21.0))
                else:
                    changed.unsupported.append("opaque")
                self.assert_mismatch(changed)

    def test_only_empty_new_uv_selection_is_harmless(self):
        self.after.layers[".uv_select_vert"] = ("CORNER", "BOOLEAN", (False,) * 6)
        self.after.layers[".uv_select_edge"] = ("CORNER", "BOOLEAN", (False,) * 6)
        self.after.layers[".uv_select_face"] = ("FACE", "BOOLEAN", (False,) * 2)
        self.before.verify(self.after, self.mapping, self.order)
        self.after.layers[".uv_select_vert"] = ("CORNER", "BOOLEAN", (True,) + (False,) * 5)
        self.assert_mismatch(self.after)

    def test_false_values_do_not_excuse_wrong_uv_selection_schema(self):
        for name, layer in ((".uv_select_face", ("POINT", "BOOLEAN", (False,) * 4)),
                            (".uv_select_vert", ("FACE", "BOOLEAN", (False,) * 2)),
                            (".uv_select_edge", ("CORNER", "INT", (0,) * 6))):
            with self.subTest(layer=name):
                changed = deepcopy(self.after)
                changed.layers[name] = layer
                self.assert_mismatch(changed)


if __name__ == "__main__":
    unittest.main()
