"""邻键复读按实际时间、物理单位与唯一的静止顶点对应计分。"""

from copy import deepcopy
import json
from math import cos, floor, sin, sqrt
import unittest

from exchange_rotation_keys import _single
from exchange_side_metrics import audit_times, midpoint_changes, verify
from test_precision_source import _control


_H = 1/65536
_TIMES = audit_times(1, 9, [1, 4, 9])


def _fixture(times=_TIMES):
    snap = _control()["snapshot"]
    base = snap.pop("samples")[0]
    base["pose"]["Side"]["rotation"] = [1., 0., 0., 0.]
    snap["fps_base"] = _single(1.001)
    meta = dict(start=1, end=9, fps=snap["fps"], fps_base=snap["fps_base"])
    request = dict(fps=60, fps_base=1., handoff=dict(meta=meta))
    source = dict(snapshot=dict(snap, samples=[dict(base, frame=t, evaluated_frame=t) for t in times]))

    # 接收坐标改为米、静止与求值点序一起反转，保持相同物理位置。
    def meters(v):
        return [.01*x for x in v]

    target = dict(snap, fps=60, fps_base=1., scale=1., samples=[])
    for key in ("vertices", "morph"):
        target[key] = list(map(meters, reversed(snap[key])))
    target["bones"] = [dict(b, head=meters(b["head"]), tail=meters(b["tail"])) for b in snap["bones"]]
    target["weights"] = snap["weights"][::-1]
    pose = {k: dict(b, head=meters(b["head"]), tail=meters(b["tail"])) for k, b in base["pose"].items()}
    sample = dict(base, pose=pose, vertices=list(map(meters, reversed(base["vertices"]))),
                  **{key: meters(base[key]) for key in ("root", "head", "tail")})
    for t in times:
        x = t*(60/(meta["fps"]/meta["fps_base"]))
        host = _single(floor(x)+_single(x-floor(x)))
        target["samples"].append(dict(sample, frame=t, received_frame=x, evaluated_frame=host))
    return source, dict(plan=dict(request=request), corrected=dict(snapshot=target))


class SideMetricsTests(unittest.TestCase):
    def test_midpoints_compare_per_frame_even_if_the_peak_falls(self):
        def rows(values):
            return {i: dict(angle_rad=0., root_m=0., tail_m=v, shape=0., skin_m=v)
                    for i, v in enumerate(values)}
        before, after = rows([0., 2., 5., 2.]), rows([1.1, 3., 4., 1.])
        options = dict(angle_rad=.1, position_m=1., shape=.1, skin_m=1.)
        result = midpoint_changes(before, after, range(4), options)
        self.assertEqual(result["violations"], 2)
        self.assertEqual(result["metrics"]["skin_m"], dict(prior=3, current=3, cleared=1,
                         introduced=1, worsened=1, frame=1, excess=1.))
        for frames in ([], [0, 0], [1, 4]):
            with self.assertRaises(ValueError):
                midpoint_changes(before, after, frames, options)

    def test_common_grid_and_overlap(self):
        self.assertEqual(len(_TIMES), 2557+32+24+7)
        self.assertEqual(_TIMES, sorted(set(_TIMES)))
        self.assertEqual((_TIMES[0], _TIMES[-1]), (1, 9))
        self.assertEqual(audit_times(1, 9, [9, 4, 1, 4]), _TIMES)
        self.assertEqual(audit_times(11, 19, [11, 14, 19]), [t+10 for t in _TIMES])
        for t in (True, 0, 10, 4+_H, 4+_H/4, float("nan")):
            with self.assertRaises(ValueError):
                audit_times(1, 9, [t])
        source, run = _fixture(audit_times(1, 9, [1, 4, 4+16*_H, 9]))
        groups = dict(edges=[1, 9], empty=[], near=[4, 4+16*_H])
        stats = verify(source, run, groups)
        self.assertEqual(stats["edges"]["all"]["count"], 32)
        self.assertEqual(stats["edges"]["odd_right"]["count"], 8)
        self.assertEqual(stats["empty"]["left"]["count"], 0)
        self.assertIsNone(stats["empty"]["all"]["peak"]["shape"])
        self.assertEqual(stats["near"]["all"]["count"], 49)
        self.assertEqual(stats["near"]["odd"]["count"], 24)
        self.assertEqual(stats["near"]["all"]["peak"]["skin_m"], 0)

    def test_quarter_center_uses_absolute_odd_half_steps(self):
        q = _H/2
        for sign in (-1, 1):
            center = 6+sign*7*q
            times = audit_times(1, 9, [center])
            for direction in (-1, 1):
                self.assertIn(center+direction*7*q, times)
                self.assertIn(center+direction*40*q, times)
            source, run = _fixture(times)
            rows = run["corrected"]["snapshot"]["samples"]
            left, right = center-(2-sign)*q, center+(2+sign)*q
            for t, delta in ((center+_H, .5), (left, .125), (right, .25)):
                row = rows[times.index(t)]
                row["shape"] += delta
            stats = verify(source, run, dict(new=[center]))["new"]
            self.assertEqual(stats["all"]["count"], 32)
            self.assertEqual(stats["all"]["frame"]["shape"], center+_H)
            self.assertEqual(stats["odd"]["count"], 16)
            self.assertAlmostEqual(stats["odd"]["peak"]["shape"], .25)
            for side, t in (("odd_left", left), ("odd_right", right)):
                self.assertEqual(stats[side]["count"], 8)
                self.assertEqual(stats[side]["frame"]["shape"], t)
                self.assertEqual(t*65536 % 2, 1)

    def test_odd_left_even_right_peaks_and_rms(self):
        source, run = _fixture()
        rows = run["corrected"]["snapshot"]["samples"]
        left, right = 4-_H, 4+2*_H
        i, j = _TIMES.index(left), _TIMES.index(right)
        a, b = deepcopy(rows[i]), deepcopy(rows[j])
        rows[i], rows[j] = a, b
        a["pose"]["Side"]["rotation"] = [-cos(.1), -sin(.1), 0., 0.]
        a["pose"]["Side"]["tail"][1] += .002
        a["shape"] -= .1
        b["shape"] += .2
        b["vertices"][4][2] += .003
        b["root"][0] += .004
        b["pose"]["Root"]["head"] = b["root"]
        stats = verify(source, run, dict(extra=[4]))["extra"]
        self.assertEqual(stats, json.loads(json.dumps(stats, allow_nan=False)))
        self.assertAlmostEqual(stats["odd_left"]["peak"]["angle_rad"], .2)
        self.assertAlmostEqual(stats["odd"]["peak"]["tail_m"], .002)
        self.assertAlmostEqual(stats["right"]["peak"]["skin_m"], .003)
        self.assertAlmostEqual(stats["right"]["peak"]["root_m"], .004)
        self.assertAlmostEqual(stats["odd"]["rms"]["shape"], .1/4)
        self.assertAlmostEqual(stats["all"]["rms"]["shape"], sqrt(.05/32))
        self.assertEqual(stats["all"]["frame"]["tail_m"], left)
        self.assertEqual(stats["all"]["frame"]["skin_m"], right)
        self.assertEqual(stats["odd"]["peak"]["skin_m"], 0)

    def test_reject_missing_neighbors_or_broken_clocks(self):
        source, run = _fixture()
        i = _TIMES.index(4-_H)
        for mutate in (lambda s, d: (s["samples"].pop(i), d["samples"].pop(i)),
                       lambda s, d: s["samples"][i].update(frame=4.),
                       lambda s, d: d["samples"][i].update(received_frame=4.),
                       lambda s, d: d["samples"][i].update(evaluated_frame=4.),
                       lambda s, d: d["samples"][i].update(vertices=[]),
                       lambda s, d: d["samples"][i].update(shape=float("nan")),
                       lambda s, d: d.update(vertices=d["vertices"][:1]*6)):
            x, y = deepcopy((source, run))
            mutate(x["snapshot"], y["corrected"]["snapshot"])
            with self.assertRaises(ValueError):
                verify(x, y, dict(original=[4]))
