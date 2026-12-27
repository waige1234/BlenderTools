"""离线验证跨端坐标、骨架、帧时间及实测蒙皮误差的区分。"""

import math
import unittest

from tools.review_cascadeur_exchange import actor_report, axes, gauge_report, pose_skin


def pair():
    points = [[i, i/2, 0] for i in range(6)]
    weights = [{"Root": 1.} for _ in points]
    weights[2] = {"Root": .75, "Tip": .25}
    bones = [dict(name="Root", parent=None), dict(name="Tip", parent="Root", head=[0, 1, 0], tail=[0, 2, 0])]
    q = [1., 0., 0., 0.]
    rows = []
    for i in range(81):
        x = i/10
        rows.append(dict(frame=x, root=[x, 0, 0], head=[x, 1, 0], tail=[x, 2, 0],
                         vertices=[[a+x, b, c] for a, b, c in points], pose={"Tip": dict(rotation=q)}))
    src = dict(source=dict(vertices=points, faces=[[0, 1, 2]], groups=["Root", "Tip"], weights=weights,
                           bound=True, bones=bones, scale=1., fps=24, fps_base=1., samples=rows),
               sampling=dict(fps=24, start=0, duration_seconds=8/24))
    frames = list(range(11))
    tracks = {}
    for key, name, parent, z in (("a", "Root", "rig", 0), ("b", "Tip", "a", -100)):
        tracks[key] = dict(name=name, parent=parent, values=dict(position=[[i*80, 0, z] for i in frames],
                                                                rotation=[q]*len(frames)))
    dst = dict(context=dict(play=dict(fps=30)), raw=points, faces=[[0, 1, 2]],
               weights=[[[0, 1.]] if i != 2 else [[0, .75], [1, .25]] for i in range(6)],
               temp=dict(objects=dict(items=[dict(id="rig", name="BT_Rig"), dict(id="a", name="Root")]),
                         timeline=dict(frame_count=11), layers=[dict(kind="layer", keys=[0, 10])]),
               tracks=dict(space="global", tracks=tracks, frames=frames),
               points=[[[x*100+i*80, 0, -100*y] for x, y, z in points] for i in frames])
    return src, dst


class CrossHost(unittest.TestCase):
    def test_gauge_with_nonzero_origin_and_distinct_lengths(self):
        pts = [[11, -23, 37], [111, -23, 37], [11, 177, 37], [11, -23, 337]]
        src = dict(vertices=pts, faces=[[0, 1, 2]], units=dict(scale_length=.01))
        dst = dict(raw=pts, faces=src["faces"], temp=dict(joints=dict(total=0)), links=dict(parent=None),
                   transform=dict(rotation=[1, -1, 0, 0], position=[0]*3, scale=[1]*3))
        self.assertLess(gauge_report(src, dst)["error_m"], 1e-12)
        for wrong in (dict(rotation=[1, 0, 0, 0]), dict(scale=[.01]*3), dict(position=[1, 0, 0])):
            with self.assertRaises(RuntimeError):
                gauge_report(src, dict(dst, transform=dict(dst["transform"], **wrong)))

    def test_seconds_do_not_follow_key_ordinals(self):
        src, dst = pair()
        r = actor_report(src, dst)
        self.assertEqual(r["samples"][3]["source_frame"], 2.4)
        self.assertLess(max(r["peaks"].values()), 1e-7)
        dst["context"]["play"]["fps"] = 24
        with self.assertRaises(RuntimeError):
            actor_report(src, dst)

    def test_world_drift_separate_from_local_skin_and_binding(self):
        src, dst = pair()
        for item in dst["tracks"]["tracks"].values():
            item["values"]["position"][4][0] += 5
        for p in dst["points"][4]:
            p[0] += 5
        peaks = actor_report(src, dst)["peaks"]
        self.assertAlmostEqual(peaks["root_m"], .05)
        self.assertAlmostEqual(peaks["skin_m"], .05)
        self.assertLess(peaks["relative_skin_m"], 1e-12)
        dst["points"][4][2][0] += .1
        with self.assertRaisesRegex(RuntimeError, "skin"):
            actor_report(src, dst)

    def test_hierarchy_weights_and_full_sampling(self):
        for change in ("parent", "weight", "missing", "topology", "key"):
            src, dst = pair()
            if change == "parent":
                dst["tracks"]["tracks"]["b"]["parent"] = "rig"
            if change == "weight":
                dst["weights"][2][1][1] = .5
            if change == "missing":
                dst["tracks"]["frames"].pop()
            if change == "topology":
                dst["faces"][0].reverse()
            if change == "key":
                dst["temp"]["layers"][0]["keys"] = [0, 2, 2, 10]
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                actor_report(src, dst)

    def test_rotation_delta_and_partial_influence(self):
        source = dict(vertices=[[2, 1, 0]], weights=[{"Root": .75, "Tip": .25}])
        tracks = dict(Root=dict(position=[[0, 0, 0]]*2, rotation=[[1, 0, 0, 0]]*2),
                      Tip=dict(position=[[0, 0, -100]]*2, rotation=[[1, 0, 0, 0], [-1, 0, -1, 0]]))
        self.assertLess(math.dist(pose_skin(source, tracks, 1)[0], axes([1.5, 1.5, 0])), 1e-9)


if __name__ == "__main__":
    unittest.main()
