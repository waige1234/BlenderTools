"""普通 Python 复核标尺、拆点拓扑、采样与蒙皮误差，不导入 unreal 或 bpy。"""

from copy import deepcopy
import unittest

from tools.review_unreal_exchange import gauge, geometry, measure, remap, vertices


class Co:
    """本测试只用单位旋转。"""
    @staticmethod
    def convert(row, **kwargs):
        return row

    @staticmethod
    def angle(a, b):
        if a != b:
            raise ValueError("unexpected rotation")
        return 0.


def transform(p):
    return dict(translation=p, rotation=[0., 0., 0., 1.], scale=[1., 1., 1.])


def fixture():
    points = [[i/10, .5+i/10, .1] for i in range(6)]
    faces = [[0, 1, 3], [0, 3, 2], [2, 3, 4], [3, 5, 4]]
    model = dict(vertices=points, faces=faces, scale=1., bound=True, samples=[],
                 weights=[{"Root": .75, "Tip": .25} for _ in points])
    rig = dict(skeleton="S", bones=["Rig", "Root", "Tip"], parents={"Rig": None, "Root": "Rig", "Tip": "Root"},
               root="Rig", reference={"Rig": transform([0, 0, 0])})
    clip = dict(frame_rate=dict(numerator=30, denominator=1), poses=[], tracks=rig["bones"],
                rig=rig, space="component")
    data = dict(source=clip, rig=rig, hz=30, playback=[], posed=[])
    for i in range(81):
        x = i/100
        xx = x*100
        vs = [[p[0]+x, p[1], p[2]] for p in points]
        model["samples"].append(dict(vertices=vs, frame=1+i/10, root=[x, 0, 0], head=[x, 1, 0],
                                     tail=[x, 2, 0], pose={"Tip": dict(rotation=[1, 0, 0, 0])}))
        packet = dict(vertices=[[j, v[0]*100, -v[1]*100, v[2]*100] for j, v in enumerate(vs)],
                      root=transform([xx, 0, 0]), tip=transform([xx, -100, 0]), seconds=i/240, faces=faces)
        data["playback"].append(packet)
        if i % 8 == 0:
            clip["poses"].append(dict(Rig=rig["reference"]["Rig"], Root=packet["root"], Tip=packet["tip"]))
            data["posed"].append(deepcopy(packet))
    return dict(source=model, sampling=dict(duration_seconds=8/24, fps=24, start=1)), data


class UnrealExchange(unittest.TestCase):
    def test_signed_gauge_with_permuted_vertices(self):
        axes = ["-Y", "X", "Z"]
        pts = [[11, -23, 37], [111, -23, 37], [11, 177, 37], [11, -23, 337]]
        src = dict(vertices=pts, faces=[[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], units=dict(scale_length=.01))
        data = dict(points=[remap(p, axes, 1.) for p in pts[::-1]],
                    indices=[3-i for f in src["faces"] for i in f])
        self.assertEqual(gauge(src, data)["axes"], axes)
        data["points"][0][0] += .02
        with self.assertRaises(RuntimeError):
            gauge(src, data)

    def test_render_split_and_winding(self):
        p = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [0, 0, 0]]
        faces = [[0, 1, 2], [0, 2, 3]]
        render = dict(enumerate(p+[p[0]]))
        r, ids = geometry(p, faces, render, [[2, 1, 0], [3, 2, 4]])
        self.assertEqual((r["order"], ids[4]), ("reversed", 0))
        with self.assertRaises(RuntimeError):
            geometry(p, faces, render, [[2, 1, 0], [4, 2, 3]])

    def test_skin_packet_guards(self):
        for rows in ([[0, 1, 2, 3]]*2, [[0, 1, 2]], [[0, 1, 2, float("nan")]]):
            with self.assertRaises(RuntimeError):
                vertices(dict(vertices=rows))

    def test_interkey_only_and_binding(self):
        src, dst = fixture()
        dst["playback"][35]["vertices"][3][1] += .25
        result = measure(src, dst, ["X", "-Y", "Z"], Co)
        self.assertAlmostEqual(result["source"]["skin_mm"], 0)
        self.assertAlmostEqual(result["on_keys"]["skin_mm"], 0)
        self.assertAlmostEqual(result["playback_vs_posed"]["skin_mm"], 0)
        dst["playback"][8]["vertices"][3][1] += .125
        changed = measure(src, dst, ["X", "-Y", "Z"], Co)
        self.assertAlmostEqual(changed["playback_vs_posed"]["skin_mm"], 1.25)
        self.assertAlmostEqual(result["playback"]["skin_mm"], 2.5)
        self.assertAlmostEqual(result["playback"]["binding_mm"], 2.5)
        self.assertEqual(result["worst_skin_frame"], 4.5)

    def test_weight_inference_requires_separation(self):
        src, dst = fixture()
        self.assertFalse(measure(src, dst, ["X", "-Y", "Z"], Co)["weights"])
        dst["playback"][30]["tip"]["translation"][1] += 4
        dst["playback"][30]["vertices"][0][2] += 1
        result = measure(src, dst, ["X", "-Y", "Z"], Co)
        self.assertAlmostEqual(result["weights"]["0"]["inferred"], .25)
        self.assertAlmostEqual(result["weights"]["1"]["inferred"], 0)

    def test_root_removed_per_frame(self):
        src, dst = fixture()
        for row in dst["playback"][20]["vertices"]:
            row[1] += 4
        for name in ("root", "tip"):
            dst["playback"][20][name]["translation"][0] += 4
        peaks = measure(src, dst, ["X", "-Y", "Z"], Co)["playback"]
        self.assertAlmostEqual(peaks["skin_mm"], 40)
        self.assertAlmostEqual(peaks["relative_mm"], 0)
        self.assertAlmostEqual(peaks["binding_mm"], 0)

    def test_clock_parent_and_frame_coverage(self):
        for fault in ("rate", "clock", "parent", "pose"):
            src, dst = fixture()
            if fault == "rate":
                dst["source"]["frame_rate"]["numerator"] = 24
            if fault == "clock":
                dst["playback"][3]["seconds"] += .01
            if fault == "parent":
                dst["rig"]["parents"]["Tip"] = None
            if fault == "pose":
                dst["posed"].pop()
            with self.subTest(fault=fault), self.assertRaises(RuntimeError):
                measure(src, dst, ["X", "-Y", "Z"], Co)


if __name__ == "__main__":
    unittest.main()
