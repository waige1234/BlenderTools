"""解析平移和形态斜坡，检查原半格与目标钟近键残差的独立性。"""

from copy import deepcopy
from math import hypot, sqrt
import unittest

from exchange_local_metrics import times
from exchange_side_residual import bridge_times, check_model, edge_times, holdout_times, selection_times, value_times
from test_precision_source import _control


_STEP = 1/32768


def _fixture(mode, *, added_step=4, shifted=False):
    # 整段线性根运动叠加线性形态。两倍时钟下，离键一个 _STEP 时直接取该键。
    snap = _control()["snapshot"]
    snap.update(fps=30, fps_base=1.)
    narrow = mode in ("PROTECT", "SELECT", "EDGE")
    seed = [6+(14 if narrow else 56)*_STEP, 6+1/128]
    grid = times(6, 7, [], 1, hints=seed[:1])
    centers = [6+i/8 for i in range(9)]+seed
    neighbors = {t for c in centers for j in (1, 1.75, 3, 4, 5, 6, 8, 10)
                 for t in (c-j*_STEP, c+j*_STEP) if 6 < t < 7}
    if narrow:
        # 两中心相距 14 步，重合 4 个原偏移。旧中点在第 7 步，新增两侧桥接点。
        neighbors.update((6+5.25*_STEP, 6+8.75*_STEP))
    assert len(neighbors) == (158 if narrow else 160) and not neighbors.intersection(grid)
    if mode in ("SELECT", "EDGE"):
        neighbors.update(6+j*_STEP for j in (2.25, 3.25, 3.75, 4.25, 9.75, 10.25, 10.75, 11.75))
    if mode == "EDGE":
        neighbors.update(6+j*_STEP for j in (2.75, 4.75, 9.25, 11.25))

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
    added = [6+added_step*_STEP] if mode == "CORRECT" or narrow else []
    if shifted:
        # 第 9.25 步提前取第 14 步的实测值，原中点的连续误差为 (14-9.25)/2 步。
        added = [6+4.75*_STEP, 6+9.25*_STEP]
        options.update(max_keys=3, shape=3*_STEP)
    selected = seed if mode == "AUDIT" else added+seed[:1]

    # 匀速线性输入，先处理接收端取整，再用换值段的已知斜率计算每个位置的误差。
    def errors(frames, extras):
        retained = centers[:9]+extras
        steps = []
        for t in frames:
            closest = min(retained, key=lambda c: abs(c-t))
            x = closest if abs(t-closest)*2 <= .0001 else t
            if shifted and extras == selected and added[0] < x < seed[0]:
                x = min(seed[0], added[0]+(x-added[0])*9.25/4.5)
            steps.append(abs(t-x)/_STEP)
        maxima = {k: v*max(steps) for k, v in peak.items()}
        rms = {k: v*sqrt(sum(s*s for s in steps)/len(frames)) for k, v in peak.items()}
        return dict(count=len(frames), peak=maxima, rms=rms, within=all(v <= options[k] for k, v in maxima.items()))

    total = len(grid)+len(neighbors)
    stats = dict(baseline=9, probes=130, inserted=len(selected), after=dict.fromkeys(peak, 0.),
                 local=dict(regions=[], depth=1),
                 hints=dict(keys=seed[:1], frames=seed[:1], depth=1, limit=total),
                 independent=dict(count=129, peak=dict.fromkeys(peak, 0.),
                                  frames=dict.fromkeys(peak, grid[1]), within=True),
                 neighbors=dict(seed=seed, target_rate=60., mode=mode, total=total, **errors(neighbors, selected),
                                added=added, removed=int(mode != "AUDIT")))
    if narrow:
        reserved = {c+d*_STEP for c in centers for d in (-3, 3) if 6 < c+d*_STEP < 7}
        stats["neighbors"]["guard"] = dict(before=errors(grid[1::2], seed), after=errors(grid[1::2], selected),
                                          holdout=errors(reserved, selected))
    if mode == "EDGE":
        stats["neighbors"].update(limit=len(selected), shifts=[[added[1], seed[0]]] if shifted else [])
        if shifted:
            stats["independent"]["peak"] = {k: v*2.375 for k, v in peak.items()}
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

    def test_protected_midpoints_and_disjoint_reserve(self):
        snap, adaptive = _fixture("PROTECT", added_step=5.25)
        info = adaptive["stats"]["neighbors"]
        holdout = holdout_times(6, 7, adaptive)
        self.assertEqual(len(holdout), 20)
        self.assertIn(6+1/128-3*_STEP, holdout)  # 已删中心的复核点仍保留
        self.assertTrue(holdout.isdisjoint(info["added"]))
        self.assertEqual(bridge_times(6, 7, adaptive), {6+5.25*_STEP, 6+8.75*_STEP})
        measured = check_model(snap, adaptive)
        self.assertEqual(measured["total"], 417)
        self.assertEqual(measured["guard"]["before"]["count"], 129)
        self.assertEqual(measured["guard"]["after"]["count"], 129)
        self.assertEqual(measured["guard"]["holdout"]["count"], len(holdout))
        self.assertTrue(all(v["within"] for v in measured["guard"].values()))
        self.assertFalse(measured["neighbors"]["within"])

    def test_selection_preserves_reference_and_reserved_grid(self):
        snap, adaptive = _fixture("SELECT", added_step=5.25)
        _, reference = _fixture("PROTECT", added_step=4)
        held = holdout_times(6, 7, adaptive)
        self.assertEqual(held, holdout_times(6, 7, reference))
        self.assertEqual(bridge_times(6, 7, reference), bridge_times(6, 7, adaptive))
        self.assertFalse(selection_times(6, 7, reference))
        extra = selection_times(6, 7, adaptive)
        self.assertEqual(extra, {6+j*_STEP for j in (2.25, 3.25, 3.75, 4.25, 9.75, 10.25, 10.75, 11.75)})
        self.assertTrue(extra.isdisjoint(held | bridge_times(6, 7, adaptive)))
        report = check_model(snap, adaptive)
        self.assertEqual(report["total"], 425)
        self.assertEqual(report["guard"]["holdout"]["count"], len(held))
        self.assertEqual(report["guard"]["after"]["count"], 129)
        for step in (3, 7):
            changed = deepcopy(adaptive)
            changed["samples"][0]["frame"] = changed["stats"]["neighbors"]["added"][0] = 6+step*_STEP
            with self.subTest(step=step), self.assertRaises(ValueError):
                check_model(snap, changed)
        del adaptive["stats"]["neighbors"]["guard"]
        with self.assertRaises(ValueError):
            check_model(snap, adaptive)

    def test_selection_charges_all_extra_points(self):
        snap, adaptive = _fixture("SELECT", added_step=4.25)
        self.assertEqual(check_model(snap, adaptive)["neighbors"]["count"], 166)
        for record, key in ((adaptive["stats"]["hints"], "limit"),
                            (adaptive["stats"]["neighbors"], "count"),
                            (adaptive["stats"]["neighbors"], "total")):
            record[key] -= 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_model(snap, adaptive)
            record[key] += 1
        # 即使不是最终写入键，也要有全部补充候选的实测读数。
        snap["samples"] = [r for r in snap["samples"] if r["frame"] != 6+2.25*_STEP]
        with self.assertRaisesRegex(ValueError, "缺少原候选"):
            check_model(snap, adaptive)

    def test_selection_recomputed_on_both_clocks(self):
        # 连续平移与形态在中点无误差，但接收时钟直接取第 6 步的值。
        snap, adaptive = _fixture("SELECT", added_step=6)
        with self.assertRaisesRegex(ValueError, "原中点误差"):
            check_model(snap, adaptive)

    def test_edge_charges_only_new_candidates_and_preserves_independent_grids(self):
        snap, adaptive = _fixture("EDGE", added_step=4.75)
        _, old = _fixture("SELECT")
        self.assertEqual(value_times(adaptive), {})
        self.assertFalse(edge_times(6, 7, old))
        for query in (holdout_times, bridge_times, selection_times):
            self.assertEqual(query(6, 7, old), query(6, 7, adaptive))
        extra = edge_times(6, 7, adaptive)
        self.assertEqual(extra, {6+j*_STEP for j in (2.75, 4.75, 9.25, 11.25)})
        self.assertTrue(extra.isdisjoint(holdout_times(6, 7, adaptive)))
        self.assertTrue(all(t*65536 % 2 != 1 and t*262144 % 2 != 1 for t in extra))
        self.assertEqual(check_model(snap, adaptive)["total"], 429)
        for step in (3, 3.5, 3.125, 7):
            changed = deepcopy(adaptive)
            changed["samples"][0]["frame"] = changed["stats"]["neighbors"]["added"][0] = 6+step*_STEP
            with self.subTest(step=step), self.assertRaises(ValueError):
                check_model(snap, changed)
        snap["samples"] = [r for r in snap["samples"] if r["frame"] != 6+9.25*_STEP]
        with self.assertRaisesRegex(ValueError, "缺少原候选"):
            check_model(snap, adaptive)

    def test_edge_companion_can_be_new_probe_but_not_an_original_key(self):
        _, adaptive = _fixture("EDGE", shifted=True)
        info = adaptive["stats"]["neighbors"]
        # 第 14 步是未进入初选的原候选，只有左端属于中心。换值时须同时在右端补采。
        info["added"].append(info["seed"].pop(0))
        info.update(count=155, total=414)
        self.assertEqual(edge_times(6, 7, adaptive), {6+j*_STEP for j in (2.75, 4.75, 9, 9.25, 9.75, 10.25)})
        for replacement in ([], [[6+4.75*_STEP, 6.]], [[6+9.25*_STEP, 6+7*_STEP]]):
            info["shifts"] = replacement
            with self.subTest(shifts=replacement), self.assertRaises(ValueError):
                edge_times(6, 7, adaptive)

    def test_edge_shift_keeps_truth_at_written_key_and_both_clocks(self):
        snap, adaptive = _fixture("EDGE", shifted=True)
        v = 6+9.25*_STEP
        self.assertEqual(value_times(adaptive), {v: 6+14*_STEP})
        before = deepcopy((snap, adaptive))
        report = check_model(snap, adaptive)
        self.assertEqual(before, (snap, adaptive))
        self.assertEqual(report["guard"]["before"]["peak"]["shape"], 0.)
        for reading in (report["independent"], report["guard"]["after"]):
            self.assertEqual(reading["frames"]["shape"], 6+7*_STEP)
            self.assertAlmostEqual(reading["peak"]["shape"], 2.375*_STEP)
            self.assertAlmostEqual(reading["peak"]["skin_m"], 2.375*_STEP*.01*hypot(1., .625))
        self.assertEqual(report["neighbors"]["peak"]["shape"], 6*_STEP)
        self.assertEqual(report["guard"]["holdout"]["peak"]["shape"], 3*_STEP)
        # 换值键本身不能从残差中消失。仅改其真值，保持插值端点和其它时刻不变。
        row = next(r for r in snap["samples"] if r["frame"] == v)
        row["shape"] += .125
        with self.assertRaisesRegex(ValueError, "复算峰值"):
            check_model(snap, adaptive)

    def test_edge_rejects_stale_budget_and_broken_pairs(self):
        snap, adaptive = _fixture("EDGE", shifted=True)
        u, v, origin = (r["frame"] for r in adaptive["samples"])
        for field, value in (("limit", 2), ("limit", 4), ("limit", 3.0), ("shifts", None),
                             ("shifts", [[v, v]]), ("shifts", [[v, u]]), ("shifts", [[u, origin]]),
                             ("shifts", [[v, origin], [u, origin]]), ("shifts", [[v, float("nan")]])):
            changed = deepcopy(adaptive)
            changed["stats"]["neighbors"][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                check_model(snap, changed)
        for i in (0, 1):
            changed = deepcopy(adaptive)
            changed["stats"]["neighbors"]["added"].pop(i)
            changed["samples"].pop(i)
            changed["stats"]["inserted"] -= 1
            with self.assertRaisesRegex(ValueError, "换值键"):
                check_model(snap, changed)
        changed = deepcopy(adaptive)
        changed["samples"][1].update(shape=.1)
        changed["samples"][2].update(shape=.100001)
        with self.assertRaisesRegex(ValueError, "交接读数"):
            check_model(snap, changed)
        adaptive["options"]["shape"] = 2*_STEP
        adaptive["stats"]["independent"]["within"] = False
        with self.assertRaisesRegex(ValueError, "原中点误差"):
            check_model(snap, adaptive)

    def test_protect_each_midpoint_despite_larger_existing_peak(self):
        # 第一个中点位于第七步，键从 5.25 移至 6 后连续模型仍精确，接收端改取直接键值。
        # 远处已有更大的偏差。即使前后峰值相同，也不能放过第一个中点新增的超限。
        for step in (5.25, 6):
            snap, adaptive = _fixture("PROTECT", added_step=step)
            mid = 6.5+1/256
            next(r for r in snap["samples"] if r["frame"] == mid)["shape"] += .125
            stats = adaptive["stats"]
            old = stats["independent"]
            old["peak"]["shape"], old["frames"]["shape"], old["within"] = .125, mid, False
            guard = stats["neighbors"]["guard"]
            for reading in (guard["before"], guard["after"]):
                reading["peak"]["shape"], reading["within"] = .125, False
                rms = reading["rms"]
                rms["shape"] = hypot(rms["shape"], .125/sqrt(reading["count"]))
            if step == 5.25:
                self.assertFalse(check_model(snap, adaptive)["guard"]["after"]["within"])
            else:
                with self.assertRaisesRegex(ValueError, "原中点误差"):
                    check_model(snap, adaptive)

    def test_protected_rejects_reused_times_and_stale_guards(self):
        snap, adaptive = _fixture("PROTECT")
        report = check_model(snap, adaptive)["guard"]["holdout"]
        self.assertFalse(report["within"])
        self.assertEqual(report["frames"]["shape"], 6+3*_STEP)
        for step in (3, 7, 5.5):
            changed = deepcopy(adaptive)
            changed["samples"][0]["frame"] = changed["stats"]["neighbors"]["added"][0] = 6+step*_STEP
            with self.subTest(step=step), self.assertRaises(ValueError):
                holdout_times(6, 7, changed)
        for key in ("before", "after", "holdout"):
            for metric in ("peak", "rms"):
                changed = deepcopy(adaptive)
                changed["stats"]["neighbors"]["guard"][key][metric]["shape"] += .1
                with self.subTest(key=key, metric=metric), self.assertRaises(ValueError):
                    check_model(snap, changed)
        del adaptive["stats"]["neighbors"]["guard"]
        with self.assertRaises(ValueError):
            check_model(snap, adaptive)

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
