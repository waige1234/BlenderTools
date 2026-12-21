"""仅用值快照验证跨文件的几何对应、骨架差异及按时间分组的实际求值误差。"""

from copy import deepcopy
import json
import unittest

from exchange_compare import compare


def fixture():
    vertices = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 2, 0]]
    faces = [[0, 1, 2], [0, 2, 3]]
    uv = [[vertices[i][:2] for i in face] for face in faces]
    bones = [dict(name="Root", parent=None, head=[0, 0, 0], tail=[0, 1, 0]),
             dict(name="Tip", parent="Root", head=[0, 1, 0], tail=[0, 2, 0])]
    weights = [{"Root": 1}, {"Root": .25, "Tip": .75}, {"Tip": 1}, {"Tip": 1}]
    samples = [dict(frame=f, root=[x, 0, 0], head=[x, 1, 0], tail=[x, 2, 0],
                    vertices=[[u+x, v, w] for u, v, w in vertices]) for f, x in ((1, 0), (4.5, 1), (9, 0))]
    return dict(vertices=vertices, faces=faces, uv=uv, weights=weights, bones=bones, bound=True, samples=samples)


def split():
    # 接收第 0、3 点均为源第 2 点。面顺序和各自的起点都变化，角 UV 与顶点一起移动。
    result = fixture()
    order = [2, 0, 1, 2, 3]
    for row in [result, *result["samples"]]:
        row["vertices"] = [row["vertices"][i][:] for i in order]
    result["weights"] = [result["weights"][i].copy() for i in order]
    result["faces"] = [[3, 4, 1], [2, 0, 1]]
    result["uv"] = [[result["vertices"][i][:2] for i in face] for face in result["faces"]]
    return result


class ExchangeComparison(unittest.TestCase):
    def test_reorder_and_split_preserve_corners(self):
        a, b = fixture(), split()
        result = compare(a, b)
        self.assertEqual(result["mapping"], [2, 0, 1, 2, 3])
        self.assertTrue(result["split"] and result["reordered"])
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["all"]["vertices"]["count"], 15)
        self.assertEqual(result["rest"]["uv"]["count"], 6)
        self.assertEqual(result["all"]["vertices"]["max"], 0)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)
        self.assertEqual((a, b), (fixture(), split()))

    def test_time_slip_and_independent_subframe(self):
        received = fixture()
        for sample in received["samples"]:
            sample["frame"] -= 1
        self.assertEqual(compare(fixture(), received)["all"]["root"]["max"], 0)
        sample = received["samples"][1]
        sample["root"][0] -= .125
        sample["vertices"][2][0] -= .25
        result = compare(fixture(), received)
        self.assertEqual(result["integer"]["frames"], 2)
        self.assertEqual(result["integer"]["root"]["violations"], 0)
        self.assertEqual(result["subframe"]["root"]["max"], .125)
        self.assertEqual(result["all"]["vertices"], dict(max=.25, frame=4.5, received_frame=3.5,
                                                        index=2, count=12, violations=1))

    def test_topology_and_corner_changes(self):
        received = split()
        received["uv"][1][0][1] += .5
        result = compare(fixture(), received)
        self.assertEqual(result["issues"], ["UV"])
        self.assertEqual(result["rest"]["uv"]["max"], .5)
        received["faces"][0].reverse()
        result = compare(fixture(), received)
        self.assertFalse(result["topology"])
        self.assertIsNone(result["rest"]["uv"]["max"])

    def test_only_one_split_copy_moves_or_loses_weight(self):
        received = split()
        received["weights"][3]["Tip"] = .5
        received["samples"][2]["vertices"][3][0] += .25
        result = compare(fixture(), received)
        self.assertFalse(result["weights"])
        self.assertEqual(result["rest"]["weights"]["max"], .5)
        self.assertEqual(result["all"]["vertices"]["index"], 2)
        self.assertEqual(result["integer"]["vertices"]["violations"], 1)

    def test_renamed_chain_and_shorter_tip(self):
        received = fixture()
        received["bones"][1].update(name="End", tail=[0, 1.5, 0])
        for row in received["weights"]:
            if "Tip" in row:
                row["End"] = row.pop("Tip")
        received["samples"][1]["tail"][1] -= .5
        result = compare(fixture(), received)
        self.assertEqual(result["issues"], ["NAMES"])
        self.assertTrue(result["hierarchy"] and result["weights"])
        self.assertEqual(result["rest"]["length"]["max"], .5)
        self.assertEqual(result["all"]["tail"]["max"], .5)
        self.assertEqual(result["all"]["head"]["max"], 0)
        self.assertEqual(result["all"]["vertices"]["max"], 0)

    def test_missing_binding_and_wrong_parent(self):
        received = fixture()
        received["bound"] = False
        received["bones"][1]["parent"] = "Missing"
        result = compare(fixture(), received)
        self.assertEqual(result["issues"], ["BINDING", "HIERARCHY"])
        received["bones"].pop()
        self.assertFalse(compare(fixture(), received)["hierarchy"])

    def test_position_mismatch_never_uses_index_fallback(self):
        source, received = fixture(), fixture()
        received["vertices"][0][0] += 1
        result = compare(source, received)
        self.assertFalse(result["matched"])
        self.assertIn("MISSING_VERTEX", result["issues"])
        self.assertIsNone(result["all"]["vertices"]["max"])
        source["vertices"][0][0] += 1
        self.assertIn("AMBIGUOUS_VERTEX", compare(source, received)["issues"])

    def test_missing_samples_and_changed_vertex_count(self):
        received = fixture()
        received["samples"][1]["vertices"].pop()
        result = compare(fixture(), received)
        self.assertIn("SAMPLE_VERTEX_COUNT", result["issues"])
        self.assertIsNone(result["subframe"]["vertices"]["max"])
        received["samples"].pop()
        with self.assertRaises(ValueError):
            compare(fixture(), received)

    def test_no_subframes(self):
        received = fixture()
        received["samples"].pop(1)
        result = compare(deepcopy(received), received)
        self.assertEqual(result["subframe"]["frames"], 0)
        self.assertIsNone(result["subframe"]["root"]["max"])
