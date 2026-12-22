"""在固定源帧上用解析单轴旋转和形态三角峰分离舍入、近键取值和最终通道。"""

from copy import deepcopy
import json
from math import cos, floor, hypot, pi, sin
from struct import pack, unpack
import unittest

from blender_hint_fixture import audit_times
from exchange_near_metrics import verify


def _float(x):
    return unpack("f", pack("f", x))[0]


def _fixture(fps=30, *, exact=True, snap=True):
    base = _float(1.001)
    target = fps/base if exact else fps
    source = 30/base
    ratio = target/source
    first = 14.
    peak, last = first+7/4096, first+14/4096
    extras = [dict(frame=t) for t in (peak, last)]
    meta = dict(start=11, end=19, subdivisions=8, fps=30, fps_base=base, adaptive=dict(samples=extras))
    request = dict(fps=fps, fps_base=base if exact else 1., handoff=dict(meta=meta))
    keys = [dict(owner="rig", path='pose.bones["Tip"].rotation_quaternion', index=i, keys=[]) for i in range(4)]
    keys.append(dict(owner="shape", path='key_blocks["Rise"].value', index=0, keys=[]))
    lo, hi, end = (_float(t*ratio) for t in (first, peak, last))

    def values(u):
        return [1+u*(cos(pi/6)-1), 0., 0., u*sin(pi/6), u*.75]

    for t in sorted([11+i/8 for i in range(65)]+[peak, last]):
        for channel, value in zip(keys, values(float(t == peak)), strict=True):
            channel["keys"].append([_float(t*ratio), value, "LINEAR"])
    rows, direct = [], []
    for i, t in enumerate(audit_times(11, 19)):
        request_time = t*ratio
        whole = floor(request_time)
        host = _float(whole+_float(request_time-whole))
        x = host
        if snap:
            x = next((k for k in (lo, hi, end) if abs(k-x) < .0001), x)
        u = max(0., min((x-lo)/(hi-lo), (end-x)/(end-hi)))
        raw = values(u)
        direct.append(raw)
        # matrix_basis 分解的符号可以取反，曲线上的原始分量符号不能换。
        norm = hypot(*raw[:4])*(-1 if i % 3 else 1)
        local = [v/norm for v in raw[:4]]
        rows.append(dict(frame=t, received_frame=request_time, evaluated_frame=host,
                         pose=dict(Tip=dict(local=local)), shape=raw[-1]))
    snapshot = dict(fps=fps, fps_base=request["fps_base"], samples=rows)
    return dict(keys=keys, plan=dict(request=request), corrected=dict(snapshot=snapshot), direct=direct)


class NearMetricsTests(unittest.TestCase):
    def test_same_grid_different_clocks_distinguish_snap_from_rounding(self):
        for fps, steps in ((15, 6), (30, 3), (60, 1)):
            run = _fixture(fps)
            before = deepcopy(run)
            result = verify(run)
            self.assertEqual(run, before)
            self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
            self.assertEqual(result["count"], 2557)
            self.assertEqual(result["two_step_matches"], result["count"])
            self.assertEqual(result["single_matches"], result["count"])
            self.assertEqual((result["key_max_frames"], result["query_max_frames"]), (0, 0))
            for kind in ("rotation", "shape"):
                group = result[kind]
                self.assertEqual((group["snapped"], group["snapped_inserted"]), (4*steps, 3*steps))
                self.assertEqual(group["snap_max_frames"], steps/32768*(fps/30))
                self.assertEqual(group["peak"]["timing"], 0.)
                self.assertLess(group["peak"]["final"], 1e-12)
                self.assertGreater(group["peak"]["curve"], .01)
                self.assertEqual(group["at_total_peak"]["total"], group["peak"]["total"])
            self.assertAlmostEqual(result["shape"]["peak"]["curve"], .75*steps/56)

    def test_rounding_alone_and_combined(self):
        rounded = verify(_fixture(60, exact=False, snap=False))
        combined = verify(_fixture(60, exact=False))
        self.assertGreater(rounded["query_max_frames"], 0.)
        self.assertGreater(rounded["key_max_frames"], 0.)
        self.assertLess(rounded["single_matches"], rounded["count"])
        self.assertEqual(rounded["two_step_matches"], rounded["count"])
        for kind in ("rotation", "shape"):
            group = rounded[kind]
            self.assertEqual(group["snapped"], 0)
            self.assertLess(group["peak"]["curve"], 1e-12)
            self.assertAlmostEqual(group["peak"]["timing"], group["peak"]["total"])
            for name in ("query", "storage", "timing"):
                self.assertGreater(group["peak"][name], 1e-5)
                self.assertEqual(combined[kind]["peak"][name], group["peak"][name])
            self.assertGreater(combined[kind]["peak"]["curve"], group["peak"]["timing"]*10)
            self.assertLess(combined[kind]["at_total_peak"]["timing"], group["peak"]["timing"])

    def test_incomplete_or_changed_evidence(self):
        for change in (lambda r: r["direct"].pop(), lambda r: r["direct"][0].pop(),
                       lambda r: r["direct"][1].__setitem__(0, -1.),
                       lambda r: r["direct"][2].__setitem__(4, float("nan")),
                       lambda r: r["keys"][-1]["keys"][1].__setitem__(0, 11.1249),
                       lambda r: r["keys"][0]["keys"][0].__setitem__(1, -1.),
                       lambda r: r["plan"]["request"]["handoff"]["meta"]["adaptive"]["samples"].reverse(),
                       lambda r: r["corrected"]["snapshot"].update(fps=60)):
            run = _fixture()
            change(run)
            with self.assertRaises(ValueError):
                verify(run)
        for change in (dict(frame=11), dict(received_frame=12), dict(evaluated_frame=11),
                       dict(shape=.5), dict(pose={"Tip": {"local": [0., 1., 0., 0.]}})):
            run = _fixture()
            run["corrected"]["snapshot"]["samples"][1].update(change)
            with self.assertRaises(ValueError):
                verify(run)
