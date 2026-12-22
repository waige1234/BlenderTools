"""解析平移和形态斜坡，检查原半格与目标钟近键残差的独立性。"""

from copy import deepcopy
from math import hypot, sqrt
import unittest

from exchange_local_metrics import times
from exchange_side_residual import check_model
from test_precision_source import _control


_STEP = 1/32768


def _fixture(mode):
    # 整段线性根运动叠加线性形态。两倍时钟下，离键一个 _STEP 时直接取该键。
    snap = _control()["snapshot"]
    snap.update(fps=30, fps_base=1.)
    seed = [6+7/4096, 6+1/128]
    grid = times(6, 7, [], 1, hints=seed[:1])
    centers = [6+i/8 for i in range(9)]+seed
    neighbors = {t for c in centers for j in (1, 1.75, 3, 4, 5, 6, 8, 10)
                 for t in (c-j*_STEP, c+j*_STEP) if 6 < t < 7}
    assert len(neighbors) == 160 and not neighbors.intersection(grid)

    def sample(t):
        v = t-6

        def shift(point, target=None):
            x, y, z = point
            return [x+v, y, z+v*(target[2]-z) if target else z]

        pose = {b["name"]: dict(head=shift(b["head"]), tail=shift(b["tail"]), rotation=[1., 0., 0., 0.])
                for b in snap["bones"]}
        vertices = [shift(b, m) for b, m in zip(snap["vertices"], snap["morph"], strict=True)]
        return dict(frame=t, pose=pose, root=pose["Root"]["head"], head=pose["Tip"]["head"],
                    tail=pose["Tip"]["tail"], vertices=vertices, shape=v)

    # 额外奇数半步不能参与选键或占用源采样预算。
    snap["samples"] = [sample(t) for t in sorted(set(grid) | neighbors | {6+_STEP/2})]
    peak = dict(position_m=.01*_STEP, angle_rad=0., shape=_STEP, skin_m=.01*hypot(1., .625)*_STEP)
    options = dict.fromkeys(peak, 1e-5)
    options.update(max_keys=2, neighbors=mode)
    added = [6+4*_STEP] if mode == "CORRECT" else []
    selected = seed if mode == "AUDIT" else added+seed[:1]
    # 原键贡献 16 个近邻，每个额外的保留键贡献 2 个。
    snapped = {"AUDIT": 20, "PRUNE": 18, "CORRECT": 20}[mode]
    rms = {k: v*sqrt(snapped/160) for k, v in peak.items()}
    stats = dict(baseline=9, probes=130, inserted=len(selected), after=dict.fromkeys(peak, 0.),
                 local=dict(regions=[], depth=1),
                 hints=dict(keys=seed[:1], frames=seed[:1], depth=1, limit=419),
                 independent=dict(count=129, peak=dict.fromkeys(peak, 0.),
                                  frames=dict.fromkeys(peak, grid[1]), within=True),
                 neighbors=dict(seed=seed, target_rate=60., mode=mode, count=160, total=419,
                                peak=peak, rms=rms, within=False, added=added, removed=int(mode != "AUDIT")))
    return snap, dict(root="Root", samples=[dict(frame=t) for t in selected], stats=stats, options=options)


class SideResidualTests(unittest.TestCase):
    def test_three_schedules_only_charge_measured_times(self):
        for mode in ("AUDIT", "PRUNE", "CORRECT"):
            snap, adaptive = _fixture(mode)
            before = deepcopy(adaptive)
            snap["samples"][1]["shape"] = .9
            measured = check_model(snap, adaptive)
            self.assertEqual(before, adaptive)
            self.assertEqual(measured["total"], 419)
            self.assertTrue(measured["independent"]["within"])
            self.assertFalse(measured["neighbors"]["within"])
            for k, v in measured["neighbors"]["peak"].items():
                self.assertAlmostEqual(v, adaptive["stats"]["neighbors"]["peak"][k])

    def test_right_neighbor_and_independent_midpoint(self):
        snap, adaptive = _fixture("CORRECT")
        rows = {r["frame"]: r for r in snap["samples"]}
        stats = adaptive["stats"]
        rows[6+3*_STEP]["shape"] += .125
        stats["neighbors"]["peak"]["shape"] = .125-_STEP
        stats["neighbors"]["rms"]["shape"] = sqrt(((.125-_STEP)**2+19*_STEP**2)/160)
        mid = stats["independent"]["frames"]["shape"]
        rows[mid]["shape"] += .25
        stats["independent"]["peak"]["shape"] = .25
        stats["independent"]["within"] = False
        report = check_model(snap, adaptive)
        self.assertEqual(report["neighbors"]["frames"]["shape"], 6+3*_STEP)
        self.assertEqual(report["independent"]["frames"]["shape"], mid)
        self.assertFalse(report["independent"]["within"])

    def test_reject_tampered_schedule_and_metrics(self):
        snap, source = _fixture("CORRECT")
        for field, value in (("count", 161), ("total", 420), ("removed", 0), ("added", []),
                             ("target_rate", 120.), ("mode", "PRUNE"), ("within", True),
                             ("seed", [6., 6+1/128]), ("seed", [6+1/128]*2)):
            changed = deepcopy(source)
            changed["stats"]["neighbors"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_model(snap, changed)
        for where, value in (("neighbors", 1.), ("independent", float("nan"))):
            changed = deepcopy(source)
            changed["stats"][where]["peak"]["skin_m"] = value
            with self.assertRaises(ValueError):
                check_model(snap, changed)
        for field in ("rms", "after"):
            changed = deepcopy(source)
            stats = changed["stats"]
            (stats["after"] if field == "after" else stats["neighbors"]["rms"])["shape"] += .01
            with self.assertRaises(ValueError):
                check_model(snap, changed)
        for t in (6., 6+_STEP/2, 6+7/8192):
            changed = deepcopy(source)
            changed["samples"][0]["frame"] = changed["stats"]["neighbors"]["added"][0] = t
            with self.assertRaises(ValueError):
                check_model(snap, changed)
        changed = deepcopy(source)
        changed["samples"][0]["frame"] = changed["stats"]["neighbors"]["added"][0] = 6+1.75*_STEP
        with self.assertRaisesRegex(ValueError, "平台"):
            check_model(snap, changed)
        for key, owner in (("limit", source["stats"]["hints"]), ("max_keys", source["options"])):
            owner[key] -= 1
            with self.assertRaises(ValueError):
                check_model(snap, source)
            owner[key] += 1
        side = snap["samples"][2]["pose"]["Side"]["tail"]
        old, side[0] = side[0], float("nan")
        with self.assertRaises(ValueError):
            check_model(snap, source)
        side[0] = old
        self.assertEqual(snap["samples"][3]["frame"], 6+1.75*_STEP)
        del snap["samples"][3]
        with self.assertRaises(ValueError):
            check_model(snap, source)
