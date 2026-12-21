"""在双支撑冲突的同一动作上，保留根和旧键，检查四条铰链曲线与独立子帧。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


HOLDOUT = {1+k/32+11/1024 for k in range(256)}
TIMES = sorted(HOLDOUT | {1+k/32 for k in range(257)})


def peaks(measured, frames):
    return [max(math.dist(measured[1][1][i], measured[t][1][i]) for t in frames) for i in (1, 2)]


def root_and_controls(before, after):
    worst = 0.
    for t in TIMES:
        a, b = before[t], after[t]
        check(a[0] == b[0] and a[2:] == b[2:] and a[1][0] == b[1][0], "root, source or peer changed")
        # X 在原键 0,1,0,-1,0 之间线性插值。目标对象旋转后沿世界 Y 移动。
        x = (2-abs(t-3))/2 if t <= 5 else (abs(t-7)-2)/2
        worst = max(worst, math.dist(b[1][0], (7, 1.25*x, 1)))
    check(worst < 2e-6, "wrong root trajectory")
    return worst


def conflict(rigs, args, baseline, state):
    plan = success(bt.plan_adaptive_support(**args, tolerance=.001, max_correction=1.))
    check("MULTI_SUPPORT_CONFLICT" in plan["blockers"] and not plan["ready"], plan)
    failure(bt.model(plan=plan, keep=True), "BLOCKED")
    row = plan["conflicts"][0]
    check(row["frame"] == 2, row)
    def separation(frame):
        _, a, b = baseline[frame][1]
        return [x-y for x, y in zip(a, b, strict=True)]
    radius = math.dist(separation(1), separation(2))/2
    check(abs(radius-row["radius"]) < 2e-6 and radius > .01, row)
    check(transfer.state(rigs) == state, "blocked root plan mutated target")
    return dict(radius=radius, predicted=row["radius"], frame=2, total=plan["conflict_total"])


def plan_for(params):
    from BlenderTools._ik_support import _Local
    probed = set()
    original = _Local.read
    def marked(self, frame):
        probed.add(frame)
        return original(self, frame)
    with patch.object(_Local, "read", marked):
        plan = success(bt.plan_support_ik(**params))
    check(plan["ready"] and plan["protected_keys"] == 25 and plan["root_conflicts"], plan)
    check(probed.isdisjoint(HOLDOUT) and len(probed) == plan["frame_total"], "independent samples")
    check(plan["root_preserved"] and plan["channels"] and plan["channel_total"] == 4, plan)
    check(all(c["array_index"] == 2 and c["data_path"].endswith("rotation_euler")
              for c in plan["channels"]), "wrong channels")
    return plan


def exercise(rigs, params, old, state, baseline, angles, sample=None):
    plan = plan_for(params)
    tol = params["tolerance"]
    check(transfer.state(rigs) == state, "plan changed state")
    preview = success(bt.model(plan=plan))
    check(preview["restored"] and preview["pose_changed"] and state == transfer.state(rigs), "preview")
    kept = success(bt.model(plan=plan, keep=True))
    protected, inserted = ik.protected(rigs, old)
    check(protected == 25 and inserted == kept["inserted_keys"] and kept["root_preserved"], kept)
    actual_angles = {}
    reading = ik.measure(rigs, TIMES, actual_angles)
    change = max(abs(x-y) for t in TIMES for x, y in zip(angles[t], actual_angles[t], strict=True))
    check(abs(change-kept["angle_peak"]) < 2e-6 and change <= params["max_angle"], change)
    check(all(0 < row[1] < math.pi and -math.pi < row[3] < 0 for row in actual_angles.values()),
          "hinge flipped")
    check(all(angles[t] == actual_angles[t] for t in ik.FRAMES), "anchor angles")
    root = root_and_controls(baseline, reading)
    actual = peaks(reading, TIMES)
    check(max(actual) <= tol and max(peaks(reading, ik.FRAMES)) < 2e-6, actual)
    check(all(baseline[t] == reading[t] for t in ik.FRAMES), "old pose changed")
    check(max(abs(p["after"]-e) for p, e in zip(kept["predicted"]["per_support"], actual,
                                               strict=True)) < 3e-6, "prediction mismatch")
    saved = None
    if sample:
        fingerprint = keyframe.save_copy(sample)
        saved = (fingerprint, animation.scene_key(), tuple(o.name for o in rigs), reading, ik.original(rigs))
    success(bt.restore_model(token=kept["recovery"]))
    check(ik.original(rigs) == old and state == transfer.state(rigs) and
          ik.measure(rigs, TIMES) == baseline, "restore")
    return dict(tolerance=tol, inserted=inserted, protected=protected, times=plan["refinement_total"],
                total=plan["item_total"], root_error=root, angle=kept["angle_peak"], measured_angle=change,
                after=actual,
                holdout=peaks(reading, HOLDOUT), original=peaks(reading, ik.FRAMES),
                predicted=kept["predicted"], preview=True, restored=True), saved


def guards(rigs, params, state, baseline):
    from BlenderTools import _changes, _keyframe_edit

    def request(**options):
        return success(bt.plan_support_ik(**dict(params, **options)))

    rejected = []
    def reject(code, **options):
        plan = request(**options)
        check(not plan["ready"] and not plan["inserted_keys"] and code in plan["blockers"], plan)
        failure(bt.model(plan=plan, keep=True), "BLOCKED")
        rejected.append(code)

    approved = request(limit=1)
    second = request(limit=1, offset=1)
    check(approved["change_id"] == second["change_id"] and approved["next_offset"] == 1
          and approved["items"] != second["items"], "pagination")
    reject("KEY_LIMIT", max_keys=1)
    reject("DEPTH_LIMIT", max_depth=1)
    reject("IK_ANGLE_LIMIT", max_angle=.0001)
    reject("IK_CHAIN", supports=[dict(bone="Upper.L", point="TAIL")])
    check(request(mode="MATCH_SOURCE")["status"] == "NO_CHANGE", "aligned source")
    target = rigs[1]
    bone = target.pose.bones["Lower.R"]
    constraint = bone.constraints.new("LIMIT_ROTATION")
    constraint.mute = True
    try:
        reject("PARENT_OR_CONSTRAINT")
    finally:
        bone.constraints.remove(constraint)
    original = target.animation_data.action
    curves = original.layers[0].strips[0].channelbags[0].fcurves
    bone.lock_rotation[2] = True
    try:
        reject("LOCKED_CHANNEL")
        failure(bt.model(plan=approved), "STALE_PLAN")
    finally:
        bone.lock_rotation[2] = False
    curves[1].lock = True
    try:
        reject("LOCKED_CURVE")
    finally:
        curves[1].lock = False
    bone.lock_ik_z = True
    try:
        reject("IK_LOCKED")
    finally:
        bone.lock_ik_z = False
    lower_limit = bone.ik_min_z
    bone.use_ik_limit_z = True
    bone.ik_min_z = -.01
    try:
        reject("IK_JOINT_LIMIT")
    finally:
        bone.ik_min_z = lower_limit
        bone.use_ik_limit_z = False
    key = curves[1].keyframe_points[0]
    value = key.co.y
    key.co.y += .01
    try:
        reject("PROTECTED_ANCHOR")
    finally:
        key.co.y = value
    bpy.context.scene.frame_set(4, subframe=.25)
    check(state == transfer.state(rigs), "guard probes changed state")
    # 根曲线与根通道可锁定。预检和实际修正不应解锁或重写它们。
    root = target.pose.bones["Root"]
    root.lock_location[0] = curves[0].lock = True
    try:
        locked = request()
        check(locked["ready"] and success(bt.model(plan=locked))["restored"], "locked root")
    finally:
        root.lock_location[0] = curves[0].lock = False

    writer, writes = _keyframe_edit.insert_points, []
    def interrupt(curve, planned):
        result = writer(curve, planned)
        writes.append(len(planned))
        if len(writes) == 2:
            raise RuntimeError("second hinge")
        return result

    with patch.object(_keyframe_edit, "insert_points", interrupt):
        result = bt.model(plan=second, keep=True)
    failure(result, "CHANGE_FAILED")
    check(len(writes) == 2 and result["error"]["details"]["restored"] and not _changes._pending
          and transfer.state(rigs) == state, "partial IK insert")
    kept = success(bt.model(plan=second, keep=True))
    check(kept["inserted_keys"] == approved["inserted_keys"], "page scope")
    token = kept["recovery"]
    bone.lock_ik_z = True
    try:
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(bone.lock_ik_z and target.animation_data.action != original, "external IK lock")
    finally:
        bone.lock_ik_z = False
    other = target.animation_data.action.layers[0].strips[0].channelbags[1].fcurves[0].keyframe_points[0]
    value = other.co.y
    other.co.y += .5
    try:
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(other.co.y == value+.5, "external slot changed")
    finally:
        other.co.y = value
    success(bt.restore_model(token=token))
    check(state == transfer.state(rigs) and ik.measure(rigs, TIMES) == baseline, "guard restore")
    return dict(rejected=rejected, pages=True, stale=True, matched=True, locked_root=True,
                interrupted=writes, conflicts=["ik_lock", "other_slot"], restored=True)


def layered(rigs, params, state, baseline):
    first = success(bt.plan_support_ik(**dict(params, tolerance=.004)))
    coarse = success(bt.model(plan=first, keep=True))
    mid_state = transfer.state(rigs)
    middle = ik.measure(rigs, TIMES)
    second = success(bt.plan_support_ik(**dict(params, target_action_uid=coarse["copy_action_uid"])))
    check(second["ready"] and second["protected_keys"] == 25+first["inserted_keys"], "old copy keys")
    fine = success(bt.model(plan=second, keep=True))
    after = ik.measure(rigs, TIMES)
    failure(bt.restore_model(token=coarse["recovery"]), "RESTORE_CONFLICT")
    check(max(peaks(after, TIMES)) < .001 and root_and_controls(baseline, after) < 2e-6, "layered drift")
    success(bt.restore_model(token=fine["recovery"]))
    check(mid_state == transfer.state(rigs) and middle == ik.measure(rigs, TIMES), "intermediate recovery")
    success(bt.restore_model(token=coarse["recovery"]))
    check(state == transfer.state(rigs) and baseline == ik.measure(rigs, TIMES), "original recovery")
    return dict(first=first["inserted_keys"], second=second["inserted_keys"], after=peaks(after, TIMES),
                wrong_order=True, restored=True)


def unreachable():
    # 原键处整圈旋转不改变骨尾。帧 2 根转过半圈，锁定根运动后骨链够不到原支撑点。
    rigs = ik.setup()
    target = rigs[1]
    action = target.animation_data.action
    bag = action.layers[0].strips[0].channelbags[0]
    animation.add_curve(bag, target.pose.bones["Root"].path_from_id("rotation_euler"), 2,
                        [(t, math.tau if t == 3 else 0., "LINEAR") for t in ik.FRAMES], "CONSTANT")
    action.update_tag()
    bpy.context.scene.frame_set(4, subframe=.25)
    state = transfer.state(rigs)
    reading = ik.measure(rigs, (1, 2, 3, 5, 7, 9))
    check(max(peaks(reading, ik.FRAMES)) < 3e-6, "spin anchor changed")
    plan = success(bt.plan_support_ik(**ik.arguments(rigs), max_angle=.3, tolerance=.001))
    check(plan["blockers"] == ["IK_UNREACHABLE"] and plan["inserted_keys"] == 0, plan)
    item = plan["conflicts"][0]
    # 在骨架平面复算首支。半圈后上段头为 (0.5-0.375, -1.5)，骨尾目标仍为 (0.9375, 3.75)。
    gap = (math.hypot(.9375-.125, 3.75+1.5)-3)*1.25
    check(item["frame"] == 2 and abs(gap-item["distance"]) < 3e-6, item)
    failure(bt.model(plan=plan, keep=True), "BLOCKED")
    check(transfer.state(rigs) == state, "unreachable changed state")
    return dict(frame=item["frame"], gap=item["distance"], protected=True)


def local(rigs, args, old, state, baseline):
    plan = success(bt.plan_support_ik(**dict(args, start=3, end=7, supports=args["supports"][:1])))
    check(plan["ready"] and plan["channel_total"] == 2 and not plan["root_conflicts"], plan)
    kept = success(bt.model(plan=plan, keep=True))
    check(ik.protected(rigs, old) == (25, kept["inserted_keys"]), "local protection")
    reading = ik.measure(rigs, TIMES)
    root_and_controls(baseline, reading)
    for t in TIMES:
        check(baseline[t][1][2] == reading[t][1][2], "non-target limb changed")
        if t <= 3 or t >= 7:
            check(baseline[t] == reading[t], "outside support interval")
    peak = max(math.dist(reading[3][1][1], reading[t][1][1]) for t in TIMES if 3 <= t <= 7)
    check(peak <= args["tolerance"], peak)
    success(bt.restore_model(token=kept["recovery"]))
    check(state == transfer.state(rigs) and baseline == ik.measure(rigs, TIMES), "local restore")
    return dict(peak=peak, keys=kept["inserted_keys"], other_unchanged=True, outside=True, restored=True)


def match_source():
    # 源端根行程减半并重算原键。原键仍固定，源的键间滑动则不再与目标相同。
    rigs = ik.setup()
    source = rigs[0].animation_data.action
    for i, curve in enumerate(source.layers[0].strips[0].channelbags[0].fcurves):
        for p, x in zip(curve.keyframe_points, ik.ROOT_X, strict=True):
            p.co.y = ik._keys(x/2)[i-1] if i else x/3
        curve.update()
    source.update_tag()
    bpy.context.scene.frame_set(4, subframe=.25)
    state, old = transfer.state(rigs), ik.original(rigs)
    baseline = ik.measure(rigs, TIMES)

    def extra(samples):
        peak = 0.
        for t in TIMES:
            for i in (1, 2):
                dx, dy, dz = [a-b for a, b in zip(samples[t][0][i], samples[1][0][i], strict=True)]
                a, b, c = samples[1][1][i]
                # 局部骨长比 1.5，目标对象缩放 1.25。先绕 X 转 30°，再绕 Z 转 90°。
                expected = (a+1.875*(dz/2-dy*math.sqrt(3)/2), b+1.875*dx,
                            c+1.875*(dy/2+dz*math.sqrt(3)/2))
                peak = max(peak, math.dist(expected, samples[t][1][i]))
        return peak

    plan = success(bt.plan_support_ik(**ik.arguments(rigs), mode="MATCH_SOURCE", max_angle=.3, tolerance=.001))
    check(plan["ready"], plan)
    kept = success(bt.model(plan=plan, keep=True))
    reading = ik.measure(rigs, TIMES)
    root_and_controls(baseline, reading)
    before, after = extra(baseline), extra(reading)
    drift = peaks(reading, TIMES)
    check(before > .05 and after < .001 and min(drift) > .01, (before, after, drift))
    check(ik.protected(rigs, old) == (25, kept["inserted_keys"]), "source-matching keys")
    success(bt.restore_model(token=kept["recovery"]))
    check(transfer.state(rigs) == state and ik.measure(rigs, TIMES) == baseline, "source-matching restore")
    return dict(before=before, after=after, drift=drift, inserted=kept["inserted_keys"], restored=True)


def run(folder):
    from BlenderTools import _changes

    baseline, sample = folder / "baseline.blend", folder / "ik.blend"
    initial = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    branched = ik.setup(extra=True)
    untouched = transfer.state(branched)
    refused = success(bt.plan_support_ik(**ik.arguments(branched), max_angle=.3, tolerance=.001))
    check(refused["blockers"] == ["IK_BRANCH"] and not refused["items"] and not refused["inserted_keys"],
          refused)
    failure(bt.model(plan=refused, keep=True), "BLOCKED")
    check(transfer.state(branched) == untouched, "implicit follower edit")
    animation.reopen(baseline, initial, factory)
    reach = unreachable()
    animation.reopen(baseline, initial, factory)
    matched = match_source()
    animation.reopen(baseline, initial, factory)
    rigs = ik.setup()
    args, old, state = ik.arguments(rigs), ik.original(rigs), transfer.state(rigs)
    angles = {}
    before = ik.measure(rigs, TIMES, angles)
    check(max(peaks(before, ik.FRAMES)) < 2e-6 and min(peaks(before, TIMES)) > .09, "fixture")
    blocked = conflict(rigs, args, before, state)
    params = dict(args, max_angle=.3, tolerance=.001)
    protection = guards(rigs, params, state, before)
    single = local(rigs, params, old, state, before)
    nested = layered(rigs, params, state, before)
    audit = {}
    for label, tol in (("coarse", .004), ("fine", .001)):
        audit[label], saved = exercise(rigs, dict(params, tolerance=tol), old, state, before, angles,
                                       sample if label == "fine" else None)
    check(not _changes._pending and digest(baseline) == initial, "pending edits or baseline change")
    fingerprint, scene, names, reading, signature = saved
    animation.reopen(sample, fingerprint, scene)
    reloaded = [bpy.data.objects[name] for name in names]
    check(ik.original(reloaded) == signature and ik.measure(reloaded, TIMES) == reading, "saved IK")
    check(ik.protected(reloaded, old) == (25, audit["fine"]["inserted"]), "reopened keys")
    animation.reopen(baseline, initial, factory)
    check(not bpy.data.actions and not bpy.data.armatures and digest(baseline) == initial, "cleanup")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: initial, sample.name: fingerprint}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, audit=audit, reopened=True, restored=True,
                  measured=len(TIMES), holdout=len(HOLDOUT), conflict=blocked, before=peaks(before, TIMES),
                  guards=protection, layers=nested, local=single, unreachable=reach, matched=matched, branch=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        json.dump(result, fp, allow_nan=False)
    print("BT_SUPPORT_IK=" + json.dumps(result, allow_nan=False), flush=True)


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
    import ik_fixture as ik

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(keyframe, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(transfer, create=True, bpy=bpy, check=check, snapshot=snapshot, fixture=fixture,
                           reference=reference, animation=animation, key_values=reference.inputs):
        run(destination(__file__))
