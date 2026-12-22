"""对照解析固定轴运动、单精度帧号和实测值不服从预测的情况。"""

from copy import deepcopy
import json
from math import atan2, cos, floor, pi, sin
from struct import pack, unpack
import unittest

from exchange_precision_clock import clock_metrics, key_neighborhood
from test_rotation_keys import sample


def _single(value):
    return unpack("f", pack("f", value))[0]


def _fixture(ratio=2., *, rounded=True, norm=0.):
    # 头两段绕 Z 轴转过 60° 再返回。四元数原值特意保留两个不同的范数。
    frames = [_single((16+i/8)*ratio) for i in range(9)]
    a = (1-norm, 0., 0., 0.)
    b = ((1+norm)*cos(pi/6), 0., 0., (1+norm)*sin(pi/6))
    keys = [dict(owner="rig", path='pose.bones["Tip"].rotation_quaternion', index=k,
                 keys=[[frame, (b if j == 1 else a)[k], "LINEAR"] for j, frame in enumerate(frames)])
            for k in range(4)]
    keys.append(dict(owner="shape", path="value", index=0, keys=[[t, 0., "LINEAR"] for t in frames]))
    rows = []
    for i in range(257):
        f = 16+i/256
        request = f*ratio
        host = _single(request) if rounded else request
        if host <= frames[1]:
            t = (host-frames[0])/(frames[1]-frames[0])
        else:
            t = (frames[2]-host)/(frames[2]-frames[1])
        t = max(0., t)
        angle = atan2(t*b[3], (1-t)*a[0]+t*b[0])
        sign = -1 if i % 3 else 1
        q = [sign*cos(angle), 0., 0., sign*sin(angle)]
        rows.append(dict(frame=f, received_frame=request, evaluated_frame=host, pose=dict(Tip=dict(local=q))))
    return keys, rows


class ClockTests(unittest.TestCase):
    def test_exact_frame_grid_preserves_raw_component_norm(self):
        for norm in (0., 8e-6):
            keys, rows = _fixture(norm=norm)
            before = deepcopy((keys, rows))
            result = clock_metrics(keys, keys, rows, 16, 17)
            angles = result["angles"]
            self.assertEqual((result["count"], result["single_matches"]), (257, 257))
            self.assertTrue(all(v["max_frames"] == 0 and v["max_seconds"] is None
                                for v in result["times"].values()))
            self.assertEqual(angles["key"]["max_rad"], 0.)
            self.assertLess(angles["residual"]["max_rad"], 1e-14)
            self.assertGreater(angles["interpolation"]["max_rad"], .0046)
            self.assertAlmostEqual(angles["total"]["max_rad"], angles["interpolation"]["max_rad"], places=13)
            self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
            self.assertEqual(before, (keys, rows))

    def test_key_storage_and_query_rounding(self):
        keys, rows = _fixture(2.00200009346)
        result = clock_metrics(keys, keys, rows, 16, 17, fps=60)
        angles, times = result["angles"], result["times"]
        self.assertEqual(result["single_matches"], 257)
        for name, group in (("rounding", rows), ("key", rows[::32])):
            delta = max(abs(r["received_frame"]-r["evaluated_frame"]) for r in group)
            self.assertEqual(times[name]["max_frames"], delta)
            self.assertEqual(times[name]["max_seconds"], delta/60)
            self.assertGreater(angles[name]["max_rad"], 1e-6)
        self.assertEqual(angles["host_vs_f32"]["max_rad"], 0.)
        self.assertLess(angles["residual_f32"]["max_rad"], 1e-14)
        self.assertAlmostEqual(angles["residual_request"]["max_rad"], angles["rounding"]["max_rad"], places=13)
        self.assertGreater(angles["rounding"]["max_rad"], 5e-6)

    def test_host_can_differ_from_single_precision(self):
        keys, rows = _fixture(2.00200009346, rounded=False)
        result = clock_metrics(keys, keys, rows, 16, 17)
        angles = result["angles"]
        self.assertLess(result["single_matches"], 257)
        self.assertEqual(angles["host"]["max_rad"], 0.)
        self.assertLess(angles["residual"]["max_rad"], 1e-14)
        self.assertGreater(angles["residual_f32"]["max_rad"], 5e-6)
        self.assertEqual(angles["host_vs_f32"], angles["rounding"])

    def test_relocate_at_peak_and_clamp_outside(self):
        keys, rows = _fixture()
        rows[0]["evaluated_frame"] -= .001
        rows[-1]["evaluated_frame"] += .001
        rows[32]["evaluated_frame"] += .001
        t = 1-.001/.25
        a = atan2(t*.5, 1-t+t*cos(pi/6))
        rows[32]["pose"]["Tip"]["local"] = [cos(a), 0., 0., sin(a)]
        angles = clock_metrics(keys, keys, rows, 16, 17)["angles"]
        self.assertLess(angles["residual"]["max_rad"], 2e-14)
        self.assertAlmostEqual(angles["host"]["max_rad"], pi/3-2*a, places=13)
        self.assertEqual(angles["host"]["frame"], 16.125)

    def test_multiaxis_denser_keys_reduce_only_interpolation_model(self):
        _, base, dense, timing = sample()
        samples = []
        for i in range(2049):
            f = 11+i/256
            request = f*timing["target_step"]*8
            a = min(1, i/32)*pi/6
            q = [.8*cos(a), .6*cos(a), -.6*sin(a), .8*sin(a)]
            samples.append(dict(frame=f, received_frame=request, evaluated_frame=_single(request),
                                pose=dict(Tip=dict(local=q))))
        loose, tight = [clock_metrics(base, k, samples, 11, 19)["angles"] for k in (base, dense)]
        self.assertEqual(loose["key"], tight["key"])
        self.assertEqual(loose["total"], tight["total"])
        self.assertGreater(loose["interpolation"]["max_rad"], .0046)
        self.assertLess(tight["interpolation"]["max_rad"], 9.1e-6)
        self.assertLess(tight["total"]["max_rad"], 1e-7)

    def test_real_disagreement_survives_model_comparison(self):
        keys, rows = _fixture()
        rows[128]["pose"]["Tip"]["local"] = [cos(.01), 0., sin(.01), 0.]
        result = clock_metrics(keys, keys, rows, 16, 17)
        peak = result["at_total_peak"]
        self.assertEqual(peak["frame"], 16.5)
        self.assertAlmostEqual(peak["radians"]["total"], .02)
        self.assertAlmostEqual(peak["radians"]["residual"], .02)
        self.assertEqual(peak["radians"]["interpolation"], 0.)

    def test_near_keys_are_grouped_by_nominal_time_without_a_snap_rule(self):
        keys, rows = _fixture()
        edited = deepcopy(keys)
        for k, channel in enumerate(edited[:4]):
            for i, shift in ((48, 2**-17), (16, 0.)):
                q = rows[i]["pose"]["Tip"]["local"]
                channel["keys"].insert(i//32+1, [rows[i]["received_frame"]+shift, abs(q[k]), "LINEAR"])
        groups = key_neighborhood(keys, edited, rows)["groups"]
        self.assertEqual(groups["original"]["count"], 9)
        self.assertEqual(groups["inserted_exact"]["count"], 1)
        self.assertEqual(groups["inserted_exact"]["max_rad"], 0.)
        self.assertEqual(groups["between"]["count"], 246)
        self.assertIsNone(groups["between"]["key_max_rad"])
        near = groups["inserted_near"]
        self.assertEqual((near["count"], near["over"], near["frame"]), (1, 1, 16.1875))
        self.assertGreater(near["max_rad"], 1e-5)
        self.assertEqual(near["max_frames"], 2**-17)
        self.assertEqual(near["key_max_rad"], 0.)
        # 保持实测帧号不变，只改观测四元数。直接取键模型也可能不成立。
        rows[48]["pose"]["Tip"]["local"] = [1., 0., 0., 0.]
        changed = key_neighborhood(keys, edited, rows)["groups"]
        self.assertAlmostEqual(changed["inserted_near"]["key_max_rad"], pi/6)
        for channel in edited[:4]:
            channel["keys"][1][0] += .001
        with self.assertRaisesRegex(ValueError, "采样网格"):
            key_neighborhood(keys, edited, rows)

    def test_two_step_rounding_and_empty_groups(self):
        keys, rows = _fixture(2.00200009346)
        first = key_neighborhood(keys, keys, rows)
        self.assertLess(first["two_step_matches"], len(rows))
        self.assertGreater(first["two_step_max_frames"], 0.)
        self.assertIsNone(first["groups"]["inserted_near"]["frame"])
        for row in rows:
            x = row["received_frame"]
            row["evaluated_frame"] = _single(floor(x)+_single(x-floor(x)))
        result = key_neighborhood(keys, keys, rows)
        self.assertEqual(result["two_step_matches"], len(rows))
        self.assertEqual(result["two_step_max_frames"], 0.)
        self.assertEqual(sum(r["count"] for r in result["groups"].values()), len(rows))
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))

    def test_bad_readings_and_ambiguous_keys(self):
        keys, rows = _fixture()
        for fps in (True, 0., -1., float("nan")):
            with self.assertRaises(ValueError):
                clock_metrics(keys, keys, rows, 16, 17, fps=fps)
        for change in (lambda x: x.pop(), lambda x: x[0].pop("evaluated_frame"),
                       lambda x: x[1].update(received_frame=32.), lambda x: x[2].update(evaluated_frame=1.),
                       lambda x: x[1]["pose"]["Tip"].update(local=[0.]*4),
                       lambda x: x[2]["pose"]["Tip"].update(local=[float("nan"), 0., 0., 0.])):
            bad = deepcopy(rows)
            change(bad)
            with self.assertRaises(ValueError):
                clock_metrics(keys, keys, bad, 16, 17)
        for change in (lambda x: x[0]["keys"].pop(), lambda x: x[0]["keys"][1].__setitem__(1, -.5),
                       lambda x: x[2]["keys"][0].__setitem__(2, "BEZIER")):
            bad = deepcopy(keys)
            change(bad)
            with self.assertRaises(ValueError):
                clock_metrics(keys, bad, rows, 16, 17)
        for channel in keys[:4]:
            channel["keys"][1][1] *= -1
        with self.assertRaisesRegex(ValueError, "符号"):
            clock_metrics(keys, keys, rows, 16, 17)
