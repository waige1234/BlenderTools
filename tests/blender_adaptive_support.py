"""自适应修正。用不同速度的弧线与同一组独立子帧验证密度、旧键及恢复。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
# 保留独立的四分之一步错位样本。每次都核对这些时刻未被预检访问。
HOLDOUT = {1 + (k+0.25)/32 for k in range(256)}
TIMES = sorted(HOLDOUT | {1+k/32 for k in range(257)})
# 名称、容差、慢段和快段各自每个原段需要的线性分段数。
CASES = (("loose", 0.02, 1, 1), ("fast_only", 0.004, 1, 2),
         ("medium", 0.001, 2, 4), ("tight", 0.00025, 4, 8))


def angle(t):
    step = 2*(4-abs(t-5))
    return math.radians(3.75*min(4, step) + 11.25*max(0, step-4))


def setup():
    rigs = fixed.setup(1.5, 1)
    for obj, radius in zip(rigs[:2], (2, 3), strict=True):
        action = obj.animation_data.action
        for i, curve in enumerate(action.layers[0].strips[0].channelbags[0].fcurves):
            for p in curve.keyframe_points:
                theta = angle(p.co.x)
                p.co.y = (radius*math.sin(theta), radius*(1-math.cos(theta)),
                          theta - (reference.PHI if obj == rigs[1] else 0))[i]
            curve.update()
        action.update_tag()
    bpy.context.scene.frame_set(4, subframe=0.25)
    return rigs


def divisions(t, slow, fast):
    return fast if 3 <= t < 7 else slow


def expected(t, slow, fast):
    # 实际根位置在插入时刻对应的圆弧弦上插值。旋转仍只由旧键决定。
    n = 2*divisions(t, slow, fast)
    a, b = math.floor(n*t), math.ceil(n*t)
    f = n*t-a
    theta, left, right = angle(t), angle(a/n), angle(b/n)
    x = 3*((1-f)*math.sin(left)+f*math.sin(right))
    y = 3*(1-(1-f)*math.cos(left)-f*math.cos(right))
    return (7-y, x, 1), (7-y-1.5-3*math.cos(theta), x-3*math.sin(theta), 1)


def measure(rigs, slow, fast):
    scene = bpy.context.scene
    state = transfer.state(rigs)
    controls, poses = [], {}
    error = 0.
    try:
        args = reference.arguments(*rigs[:2])
        scene.frame_set(1)
        anchor = success(bt.retarget_motion(**args))["sample"]
        for t in TIMES:
            scene.frame_set(int(t), subframe=t-int(t))
            graph = bpy.context.evaluated_depsgraph_get()
            points = []
            for obj in rigs:
                owner = obj.evaluated_get(graph)
                names = ("Root", "Child") if obj == rigs[0] else ("Base", "Tip")
                a, b = (owner.pose.bones[name] for name in names)
                points.append((tuple(owner.matrix_world @ a.head), tuple(owner.matrix_world @ b.tail)))
            controls.append((points[0], points[2], points[3]))
            poses[t] = points[1]
            root, tip = expected(t, slow, fast)
            error = max(error, math.dist(poses[t][0], root), math.dist(poses[t][1], tip))
            if t in (1, 2.25, 3.25, 4.25, 4.53125, 7, 9):
                reading = success(bt.retarget_motion(**args, reference=anchor))["comparison"]["supports"][0]
                error = max(error, abs(reading["target_drift"]-math.dist(poses[t][1], (2.5, 0, 1))))
    finally:
        scene.frame_set(4, subframe=0.25)
    check(state == transfer.state(rigs) and error < EPS, ("analytic test", error))
    return dict(controls=controls, poses=poses, worst=error)


def peak(reading, times):
    poses = reading["poses"]
    return max(math.dist(poses[t][1], poses[1][1]) for t in times)


def metrics(reading, tol):
    poses = reading["poses"]
    errors = {t: math.dist(poses[t][1], poses[1][1]) for t in TIMES}
    return dict(frame=max(errors, key=errors.get), violations=sum(v > tol for v in errors.values()))


def fixed_comparison(rigs, original, baseline, args, tol, splits):
    """沿用第六批相同容限，整段采用快段所需的等分数，并在同一批时刻实测。"""
    plan = success(bt.plan_support_edit(**args, tolerance=tol, subdivisions=splits))
    check(plan["ready"] and plan["inserted_keys"] == 32*(splits-1), plan)
    state = transfer.state(rigs)
    kept = success(bt.model(plan=plan, keep=True))
    times = {f+i/(2*splits) for f in reference.FRAMES[:-1] for i in range(1, splits)}
    fixed.protected(rigs, original, times)
    # 宽容限时慢段的中点本来就在容差内，固定网格补入原线性插值。
    after = measure(rigs, 1 if splits == 2 else splits, splits)
    check(peak(after, TIMES) <= tol and after["controls"] == baseline["controls"], "fixed comparison")
    success(bt.restore_model(token=kept["recovery"]))
    check(transfer.state(rigs) == state and measure(rigs, 1, 1) == baseline, "fixed recovery")
    return dict(inserted=kept["inserted_keys"], peak=peak(after, TIMES), holdout=peak(after, HOLDOUT),
                subdivisions=splits, restored=True, **metrics(after, tol))


def preflight(args):
    from BlenderTools._adaptive_motion import Motion

    probes = set()
    original = Motion.sample

    def marked(self, frame):
        probes.add(frame)
        return original(self, frame)

    with patch.object(Motion, "sample", marked):
        request = success(bt.plan_adaptive_support(**args, limit=100))
    check(len(probes) == request["frame_total"] and probes.isdisjoint(HOLDOUT), "holdout contaminated")
    return request


def compare(rigs, original, baseline, args, case, path):
    name, tol, slow, fast = case
    state = transfer.state(rigs)
    request = preflight(dict(args, tolerance=tol))
    new = {f+i/(2*n) for f in reference.FRAMES[:-1] for n in [divisions(f, slow, fast)] for i in range(1, n)}
    check(request["protected_keys"] == 51 and not request["replaced_keys"] and not request["blockers"]
          and request["inserted_keys"] == 2*len(new) and request["refinement_total"] == len(new)
          and {r["frame"] for r in request["items"]} == new, (name, request))
    check(transfer.state(rigs) == state, "preflight changed sample")
    saved = None
    if not new:
        check(request["status"] == "NO_CHANGE", request)
        failure(bt.model(plan=request), "NO_CHANGE")
        actual = baseline
    else:
        preview = success(bt.model(plan=request))
        check(preview["restored"] and transfer.state(rigs) == state, "preview")
        kept = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
        check(kept["protected_verified"] and kept["inserted_keys"] == 2*len(new)
              and kept["after"]["support_error"] < EPS and kept["pose_changed"], kept)
        active = fixed.protected(rigs, original, new)
        actual = measure(rigs, slow, fast)
        check(actual["controls"] == baseline["controls"], "source or control changed")
        for t in TIMES:
            if t in reference.FRAMES or (slow == 1 and not 3 <= t <= 7):
                check(actual["poses"][t] == baseline["poses"][t], ("old or quiet", t))
        if path:
            saved = (keyframe.save_copy(path), animation.scene_key(), [o.name for o in rigs],
                     original, new, active, actual, slow, fast)
        restored = success(bt.restore_model(token=kept["recovery"]))
        check(restored["baseline"] == kept["before"] and transfer.state(rigs) == state, "restoration")
        failure(bt.restore_model(token=kept["recovery"]), "UNKNOWN_RECOVERY")
        fixed.protected(rigs, original, set())
        check(measure(rigs, 1, 1) == baseline, "restored trajectories")
    worst = peak(actual, TIMES)
    estimate = request["predicted"]["linear_bound"]
    check(worst <= tol and worst <= estimate+EPS and estimate <= tol
          and abs(worst-request["predicted"]["error"]) < EPS, (name, worst))
    check(peak(actual, reference.FRAMES) < EPS and (not new or peak(actual, new) < EPS), "anchor or new key")
    return dict(tolerance=tol, predicted=request["predicted"]["error"], bound=estimate, peak=worst,
                holdout=peak(actual, HOLDOUT),
                inserted=request["inserted_keys"], times=len(new), old_peak=peak(actual, reference.FRAMES),
                depth=request["depth_used"], probes=request["sample_total"], restored=True, worst=actual["worst"],
                slow=peak(actual, [t for t in TIMES if not 3 <= t <= 7]),
                fast=peak(actual, [t for t in TIMES if 3 <= t <= 7]), **metrics(actual, tol)), saved


def guards(rigs, args):
    from BlenderTools import _changes, _keyframe_edit

    baseline = transfer.state(rigs)
    params = dict(args, tolerance=0.00025)
    approved = success(bt.plan_adaptive_support(**params, limit=1))
    second = success(bt.plan_adaptive_support(**params, offset=1, limit=1))
    check(approved["ready"] and approved["next_offset"] == 1 and second["items"] != approved["items"]
          and approved["change_id"] == second["change_id"] and second["inserted_keys"] == 160, second)
    blocked = []
    for reason, change in (("KEY_LIMIT", dict(max_keys=159)), ("DEPTH_LIMIT", dict(max_depth=2)),
                           ("CORRECTION_LIMIT", dict(max_correction=0.001))):
        plan = success(bt.plan_adaptive_support(**dict(params, **change)))
        check(reason in plan["blockers"] and not plan["ready"] and plan["inserted_keys"] == 0, plan)
        failure(bt.model(plan=plan), "BLOCKED")
        blocked.append(reason)
    dst = rigs[1].animation_data.action
    curve = dst.layers[0].strips[0].channelbags[0].fcurves[0]
    curve.lock = True
    try:
        failure(bt.model(plan=approved), "STALE_PLAN")
    finally:
        curve.lock = False
    matched = success(bt.plan_adaptive_support(**params, mode="MATCH_SOURCE"))
    check(matched["status"] == "NO_CHANGE", matched)
    writer = _keyframe_edit.insert_points
    writes = []

    def interrupted(curve, planned):
        writer(curve, planned)
        writes.append(len(planned))
        raise RuntimeError("after adaptive root insert")

    with patch.object(_keyframe_edit, "insert_points", interrupted):
        result = bt.model(plan=second, keep=True)
    failure(result, "CHANGE_FAILED")
    check(writes == [97] and result["error"]["details"]["restored"] and not _changes._pending
          and transfer.state(rigs) == baseline, "interrupted insert")
    kept = success(bt.model(plan=second, keep=True))
    check(kept["inserted_keys"] == 160, "pagination changed scope")
    key = rigs[1].animation_data.action.layers[0].strips[0].channelbags[1].fcurves[0].keyframe_points[0]
    value = key.co.y
    key.co.y = value+1
    try:
        failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
        check(key.co.y == value+1 and rigs[1].animation_data.action != dst, "external change overwritten")
    finally:
        key.co.y = value
    success(bt.restore_model(token=kept["recovery"]))
    check(transfer.state(rigs) == baseline and not _changes._pending, "guard baseline")
    # 在第一层只加密快段后再次收紧容差。第二次计划也必须保护第一轮新增的键。
    first = success(bt.plan_adaptive_support(**args, tolerance=0.004))
    layer = success(bt.model(plan=first, keep=True))
    saved = transfer.state(rigs)
    next_args = dict(args, target_action_uid=layer["copy_action_uid"], tolerance=0.001)
    tighter = success(bt.plan_adaptive_support(**next_args))
    check(tighter["protected_keys"] == 67 and tighter["inserted_keys"] == 48, tighter)
    refined = success(bt.model(plan=tighter, keep=True))
    check(peak(measure(rigs, 2, 4), TIMES) < 0.001, "second layer")
    failure(bt.restore_model(token=layer["recovery"]), "RESTORE_CONFLICT")
    success(bt.restore_model(token=refined["recovery"]))
    check(saved == transfer.state(rigs) and peak(measure(rigs, 1, 2), TIMES) < 0.004, "first layer")
    success(bt.restore_model(token=layer["recovery"]))
    check(transfer.state(rigs) == baseline and not _changes._pending, "nested baseline")
    return dict(blocked=blocked, pages=True, stale=True, matched=True, conflict=True, restored=True,
                interrupted=writes)


def match_source():
    rigs = fixed.setup(1.5, -1)
    original = tuple(transfer.signature(o.animation_data.action) for o in rigs[:2])
    args = dict(transfer.arguments(*rigs[:2]), start=1, end=9, max_correction=0.05,
                tolerance=0.001, mode="MATCH_SOURCE", limit=100)
    state = transfer.state(rigs)
    scene = bpy.context.scene

    def measure_error():
        inputs = reference.arguments(*rigs[:2])
        scene.frame_set(1)
        start = success(bt.retarget_motion(**inputs))["sample"]
        values = []
        try:
            for frame in fixed.TIMES:
                scene.frame_set(int(frame), subframe=frame-int(frame))
                data = success(bt.retarget_motion(**inputs, reference=start))
                point, = data["comparison"]["supports"]
                values.append((point["error"], point["target_drift"]))
        finally:
            scene.frame_set(4, subframe=0.25)
        return values

    before = measure_error()
    plan = success(bt.plan_adaptive_support(**args))
    check(plan["ready"] and plan["next_offset"] is None, plan)
    kept = success(bt.model(plan=plan, keep=True))
    after = measure_error()
    fixed.protected(rigs, original, {r["frame"] for r in plan["items"]})
    drift = max(r[1] for r in after)
    check(max(before)[0] > 0.01 and max(after)[0] <= args["tolerance"] and drift > 0.006, "matching")
    success(bt.restore_model(token=kept["recovery"]))
    check(state == transfer.state(rigs) and before == measure_error(), "match baseline")
    return dict(before=max(before)[0], after=max(after)[0], drift=drift, keys=kept["inserted_keys"], restored=True)


def run(folder):
    from adaptive_multi import exercise
    from BlenderTools import _changes

    baseline, sample = folder / "baseline.blend", folder / "adaptive.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    initial = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    multi = exercise(bt, bpy, fixture, animation, transfer, reference, check, success, failure)
    check(not _changes._pending, "pending multi-point edit")
    animation.reopen(baseline, initial, factory)
    matched = match_source()
    animation.reopen(baseline, initial, factory)
    rigs = setup()
    args = dict(transfer.arguments(*rigs[:2]), start=1, end=9, max_correction=0.05)
    old = tuple(transfer.signature(o.animation_data.action) for o in rigs[:2])
    protection = guards(rigs, args)
    before = measure(rigs, 1, 1)
    cases, uniform = {}, {}
    for case in CASES:
        label = case[0]
        if case[3] > 1:
            uniform[label] = fixed_comparison(rigs, old, before, args, case[1], case[3])
        cases[label], saved = compare(rigs, old, before, args, case, sample if label == "tight" else None)
    check(not _changes._pending and digest(baseline) == initial, "pending edit or changed factory")
    fingerprint, scene, names, original, times, active, readings, slow, fast = saved
    animation.reopen(sample, fingerprint, scene)
    reopened = [bpy.data.objects[name] for name in names]
    check(fixed.protected(reopened, original, times) == active and measure(reopened, slow, fast) == readings,
          "saved keys or poses changed")
    animation.reopen(baseline, initial, factory)
    check(not bpy.data.actions and not bpy.data.armatures and digest(baseline) == initial, "factory cleanup")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: initial, sample.name: fingerprint}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, guards=protection, audit=cases, reopened=True, restored=True,
                  measured=len(TIMES), holdout=len(HOLDOUT), multi=multi, matched=matched, layered=True,
                  uniform=uniform)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        json.dump(result, fp, allow_nan=False)
    print("BT_ADAPTIVE_SUPPORT=" + json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_animation as animation
    import blender_keyframe_edit as keyframe
    import blender_retarget as reference
    import blender_retarget_transfer as transfer
    import blender_rig as fixture
    import blender_support_edit as fixed
    import BlenderTools as bt

    with patch.multiple(fixed, create=True, bpy=bpy, check=check, transfer=transfer, reference=reference), \
            patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(keyframe, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(transfer, create=True, bpy=bpy, check=check, snapshot=snapshot, fixture=fixture,
                           reference=reference, animation=animation, key_values=reference.inputs):
        run(destination(__file__))
