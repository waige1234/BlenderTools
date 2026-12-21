"""第六批。在独立工厂文件验证保留原键的单点支撑修正与未参与修正的时刻。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
TIMES = tuple(1 + n/16 for n in range(129))


def raw(frame, ratio, sign):
    theta = math.radians(sign*60*(1-abs(frame-5)/4))
    return (2*ratio*math.sin(theta), 2*ratio*(1-math.cos(theta)), theta)


def setup(ratio, sign):
    rigs = transfer.setup(ratio)
    action = rigs[1].animation_data.action
    curves = action.layers[0].strips[0].channelbags[0].fcurves
    for i, c in enumerate(curves):
        c.keyframe_points.add(15)
        for frame, p in zip(reference.FRAMES, c.keyframe_points, strict=True):
            p.co = frame, raw(frame, ratio, sign)[i] - (reference.PHI if i == 2 else 0)
            p.interpolation = "LINEAR"
            if frame == 4:
                p.select_control_point = False
                p.type = "EXTREME"
            if frame == 4.5:
                p.handle_left_type = p.handle_right_type = "FREE"
                p.handle_left = frame - 0.12, p.co.y + 0.03
                p.handle_right = frame + 0.12, p.co.y - 0.02
        c.update()
    action.update_tag()
    bpy.context.scene.frame_set(4, subframe=0.25)
    return rigs


def protected(rigs, original, times):
    source, target, same, other = rigs
    src, active, base, alternate = [o.animation_data.action for o in rigs]
    check(base == alternate and src != base and source.data != target.data == same.data == other.data,
          "original bindings")
    check((transfer.signature(src), transfer.signature(base)) == original and src.users == 1
          and base.users == (2 if times else 3) and len(bpy.data.actions) == (3 if times else 2),
          "original edits or extra user")
    for obj, action, slot in zip(rigs, (src, active, base, base), (0, 0, 0, 1), strict=True):
        check(obj.animation_data.action_slot == action.slots[slot], "slot changed")
    if not times:
        check(active == base, "target not restored")
        return
    check(active != base and active != src and active.users == 1, "copy is not isolated")
    slots, curves = transfer.signature(active)
    check(slots == original[1][0], "slot layout")
    for before, after in zip(original[1][1], curves, strict=True):
        if before[2] == base.slots[1].handle or not before[3].endswith(".location"):
            check(before == after, "unrelated keys changed")
            continue
        check(before[:-1] == after[:-1], "channel settings changed")
        old = [p for p in after[-1] if p[0][0] not in times]
        added = [p for p in after[-1] if p[0][0] in times]
        check(old == before[-1] and len(added) == len(times) and all(p[1] == "LINEAR" for p in added),
              "original keys or handles changed")
    return transfer.signature(active)


def blend(a, b, t):
    return tuple(u*(1-t)+v*t for u, v in zip(a, b, strict=True))


def expected(frame, ratio, sign, mode, splits, start, end):
    # 平面解析解。位置沿弦插值，角度线性变化。未插键的测试时刻也独立重算。
    lo = math.floor(frame*2)/2
    hi = min(9, lo + 0.5)
    original = blend(raw(lo, ratio, sign), raw(hi, ratio, sign), 2*(frame-lo))
    if not mode or not start <= frame <= end:
        return original

    def desired(f):
        base = raw(f, ratio, sign)
        if mode == "PLANT":
            return base
        source = blend(raw(lo, ratio, 1), raw(hi, ratio, 1), 2*(f-lo))
        fixed = raw(f, ratio, 1)
        return tuple(x+y-z for x, y, z in zip(base, source, fixed, strict=True))

    pos = frame*2*splits
    left = math.floor(pos)/(2*splits)
    right = math.ceil(pos)/(2*splits)
    return blend(desired(left), desired(right), pos-math.floor(pos))


def measure(rigs, ratio, sign, mode, splits, start, end):
    source, target, same, other = rigs
    scene = bpy.context.scene
    args = reference.arguments(source, target)
    baseline = transfer.state(rigs)
    fixed, samples, world = [], {}, []
    worst = 0
    try:
        scene.frame_set(start)
        anchor = success(bt.retarget_motion(**args))["sample"]
        for f in TIMES:
            scene.frame_set(int(f), subframe=f-int(f))
            graph = bpy.context.evaluated_depsgraph_get()
            positions = []
            for obj in rigs:
                owner = obj.evaluated_get(graph)
                root, tip = ("Root", "Child") if obj == source else ("Base", "Tip")
                poses = owner.pose.bones
                positions.append((tuple(owner.matrix_world @ poses[root].head),
                                  tuple(owner.matrix_world @ poses[tip].tail)))
            fixed.append((positions[0], positions[2], positions[3]))
            world.append(positions[1])
            x, y, theta = expected(f, ratio, sign, mode, splits, start, end)
            point = (7-y-ratio-2*ratio*math.cos(theta), x-2*ratio*math.sin(theta), 1)
            worst = max(worst, math.dist(point, positions[1][1]), math.dist((7-y, x, 1), positions[1][0]))
            if not start <= f <= end:
                continue
            data = success(bt.retarget_motion(**args, reference=anchor, tolerance=EPS))
            row, = data["comparison"]["supports"]
            samples[f] = {k: row[k] for k in ("source_drift", "target_drift", "error")}
            # 逐点核对向量。反向运动可能让两端漂移等长但方向不同。
            a, b = positions[0][1], positions[1][1]
            aligned = [-ratio*(a[1]-3), ratio*a[0], 0]
            delta = [b[0]-7+3*ratio, b[1], b[2]-1]
            worst = max(worst, math.dist(row["expected_delta"], aligned),
                        math.dist(row["target_delta"], delta), abs(row["error"]-math.dist(aligned, delta)))
    finally:
        scene.frame_set(4, subframe=0.25)
    check(worst < EPS and transfer.state(rigs) == baseline, ("evaluation", worst))
    return dict(fixed=fixed, samples=samples, world=world, worst=worst)


def peaks(reading, times):
    return {k: max(reading["samples"][f][k] for f in times) for k in ("source_drift", "target_drift", "error")}


def exercise(rigs, ratio, sign, args, path=None):
    spec = args["mode"], args["subdivisions"], args["start"], args["end"]
    mode, splits, start, end = spec
    src, dst = rigs[0].animation_data.action, rigs[1].animation_data.action
    original = transfer.signature(src), transfer.signature(dst)
    protected(rigs, original, set())
    state = transfer.state(rigs)
    initial = measure(rigs, ratio, sign, None, splits, start, end)
    request = success(bt.plan_support_edit(**args, limit=100))
    n = 2*(end-start)*(splits-1)
    check(request["ready"] and request["inserted_keys"] == 2*n and request["sample_total"] == n
          and request["protected_keys"] == 51 and request["replaced_keys"] == 0, request)
    times = {f for f in TIMES if start <= f <= end and (2*splits*f).is_integer() and f not in reference.FRAMES}
    check({r["frame"] for r in request["items"]} == times and len(times) == n, "schedule")
    preview = success(bt.model(plan=request))
    check(preview["restored"] and state == transfer.state(rigs), "preview")
    kept = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
    check(kept["pose_changed"] and kept["protected_verified"] and kept["after"]["support_error"] < EPS, kept)
    active = protected(rigs, original, times)
    actual = measure(rigs, ratio, sign, *spec)
    check(actual["fixed"] == initial["fixed"], "source or shared rig moved")
    for f, a, b in zip(TIMES, initial["world"], actual["world"], strict=True):
        if f in reference.FRAMES or not start <= f <= end:
            check(a == b, ("protected time", f))
    metric = "target_drift" if mode == "PLANT" else "error"
    for row in request["items"]:
        f = row["frame"]
        check(abs(row["error"]-initial["samples"][f][metric]) < EPS
              and abs(row["predicted_error"]-actual["samples"][f][metric]) < EPS, row)
    held = [f for f in actual["samples"] if f not in times and f not in reference.FRAMES]
    before, after = peaks(initial, times), peaks(actual, times)
    residual = peaks(actual, held)
    check(before[metric] > 0.001 and after[metric] < EPS and EPS < residual[metric] < before[metric],
          (before, after, residual))
    saved = None
    if path:
        saved = (keyframe.save_copy(path), animation.scene_key(), [o.name for o in rigs],
                 original, times, active, actual, (ratio, sign, *spec))
    restored = success(bt.restore_model(token=kept["recovery"]))
    check(restored["baseline"] == kept["before"] and transfer.state(rigs) == state, "baseline")
    protected(rigs, original, set())
    check(measure(rigs, ratio, sign, None, splits, start, end) == initial, "restored evaluation")
    return dict(mode=mode, ratio=ratio, sign=sign, subdivisions=splits, start=start, end=end, inserted=2*n,
                corrected=n, held=len(held), before=before, after=after, residual=residual,
                worst=max(actual["worst"], initial["worst"]), restored=True), saved


def nested():
    """在第五批传递所得的真实独占动作上再插键，不能跳过上层直接恢复底层。"""
    rigs = transfer.setup()
    source, target = rigs[:2]
    bpy.context.scene.frame_set(4, subframe=0.25)
    start = transfer.state(rigs)
    original = tuple(transfer.signature(o.animation_data.action) for o in (source, target))
    first = success(bt.plan_retarget_transfer(**transfer.arguments(source, target)))
    transfer_result = success(bt.model(plan=first, keep=True))
    intermediate = transfer.state(rigs)
    action = target.animation_data.action
    check(action.users == 1 and action.session_uid == transfer_result["copy_action_uid"], "transfer copy")
    before = measure(rigs, 1.5, 1, None, 2, 1, 9)
    args = dict(transfer.arguments(source, target), start=1, end=9, max_correction=0.05)
    plan = success(bt.plan_support_edit(**args))
    check(plan["ready"] and plan["inserted_keys"] == 32, plan)
    edit = success(bt.model(plan=plan, keep=True))
    check(action.users == 0 and target.animation_data.action.users == 1, "second copy")
    after = measure(rigs, 1.5, 1, "PLANT", 2, 1, 9)
    check(after["fixed"] == before["fixed"], "nested controls")
    mids = [1.25+i*0.5 for i in range(16)]
    initial = peaks(before, mids)["target_drift"]
    final = peaks(after, mids)["target_drift"]
    check(initial > 0.006 and final < EPS, (initial, final))
    kept = transfer.state(rigs)
    failure(bt.restore_model(token=transfer_result["recovery"]), "RESTORE_CONFLICT")
    check(kept == transfer.state(rigs), "out-of-order restore")
    success(bt.restore_model(token=edit["recovery"]))
    check(intermediate == transfer.state(rigs) and before == measure(rigs, 1.5, 1, None, 2, 1, 9),
          "intermediate action or poses not restored")
    success(bt.restore_model(token=transfer_result["recovery"]))
    protected(rigs, original, set())
    check(start == transfer.state(rigs), "original action not restored")
    return dict(before=initial, after=final, order=True, restored=True)


def tilted():
    """独立的对象比例与骨长比。目标的世界漂移含高度分量。"""
    rigs = setup(1.5, 1)
    source, target = rigs[:2]
    source.rotation_euler.y = -0.25
    source.scale = (1.25,) * 3
    target.rotation_euler.x = math.pi/4
    target.scale = (0.75,) * 3
    scene = bpy.context.scene
    scene.frame_set(4, subframe=0.25)

    def read():
        args = reference.arguments(source, target)
        scene.frame_set(1)
        ref = success(bt.retarget_motion(**args))["sample"]
        scene.frame_set(4, subframe=0.25)
        return success(bt.retarget_motion(**args, reference=ref))["comparison"]["supports"][0]

    before = read()
    baseline = transfer.state(rigs)
    args = dict(transfer.arguments(source, target), start=1, end=9, max_correction=0.01)
    matched = success(bt.plan_support_edit(**args, mode="MATCH_SOURCE"))
    check(matched["status"] == "NO_CHANGE" and abs(matched["world_scale"]-0.9) < EPS, matched)
    plan = success(bt.plan_support_edit(**args))
    check(plan["ready"] and abs(plan["bone_scale"]-1.5) < EPS and abs(before["target_dz"]) > 0.001, plan)
    kept = success(bt.model(plan=plan, keep=True))
    after = read()
    check(before["error"] < EPS and after["target_drift"] < EPS
          and after["source_drift"] == before["source_drift"], (before, after))
    success(bt.restore_model(token=kept["recovery"]))
    check(read() == before and transfer.state(rigs) == baseline, "tilted restoration")
    return dict(world_scale=matched["world_scale"], bone_scale=plan["bone_scale"], dz=before["target_dz"],
                before=before["target_drift"], after=after["target_drift"], restored=True)


def run(folder):
    from support_guards import exercise as guards
    from BlenderTools import _changes

    baseline, sample = folder / "baseline.blend", folder / "support.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    original = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    layered = nested()
    animation.reopen(baseline, original, factory)
    vertical = tilted()
    animation.reopen(baseline, original, factory)
    cases = {}
    for ratio, sign in ((1.5, 1), (1, 1), (1.5, -1)):
        rigs = setup(ratio, sign)
        args = dict(transfer.arguments(*rigs[:2]), start=1, end=9, max_correction=0.05,
                    subdivisions=2, mode="PLANT" if sign == 1 else "MATCH_SOURCE")
        if sign == 1:
            matched = success(bt.plan_support_edit(**dict(args, mode="MATCH_SOURCE")))
            check(matched["status"] == "NO_CHANGE" and matched["inserted_keys"] == 0, matched)
            failure(bt.model(plan=matched), "NO_CHANGE")
        if ratio == 1.5 and sign == 1:
            protection = guards(bt, bpy, check, success, failure, *rigs[:2], args)
            cases["plant"], saved = exercise(rigs, ratio, sign, args, sample)
            cases["dense"], _ = exercise(rigs, ratio, sign, dict(args, subdivisions=4))
            cases["local"], _ = exercise(rigs, ratio, sign, dict(args, start=2, end=8))
        else:
            name = "unit" if ratio == 1 else "opposite"
            cases[name], _ = exercise(rigs, ratio, sign, args)
        check(not _changes._pending and digest(baseline) == original, "pending recovery or changed file")
        animation.reopen(baseline, original, factory)
    check(cases["dense"]["residual"]["target_drift"] < cases["plant"]["residual"]["target_drift"]/3,
          "increased density did not reduce drift")
    fingerprint, scene, names, originals, times, active, readings, spec = saved
    animation.reopen(sample, fingerprint, scene)
    rigs = [bpy.data.objects[name] for name in names]
    check(protected(rigs, originals, times) == active, "saved copy keys changed")
    check(measure(rigs, *spec) == readings, "saved poses changed")
    animation.reopen(baseline, original, factory)
    check(not bpy.data.actions and not bpy.data.armatures and digest(baseline) == original, "factory cleanup")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: original, sample.name: fingerprint}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, guards=protection, audit=cases, reopened=True, restored=True,
                  measured=len(TIMES), tolerance=EPS, nested=layered, tilted=vertical)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        json.dump(result, fp, allow_nan=False)
    print("BT_SUPPORT_EDIT=" + json.dumps(result, allow_nan=False), flush=True)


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
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(keyframe, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(transfer, create=True, bpy=bpy, check=check, snapshot=snapshot, fixture=fixture,
                           reference=reference, animation=animation, key_values=reference.inputs):
        run(destination(__file__))
