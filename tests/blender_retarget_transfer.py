"""第四阶段第五批。工厂双角色样本，检查目标动作隔离、支撑点和键间的实际世界姿势。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
TIMES = tuple(1 + n/4 for n in range(33))
ORIGINS = ((0, 0, 0), (7, 0, 1), (7, 6, 1), (7, 12, 1))


def interpolated(i, frame):
    # 复用上一批的解析键值。键间先插值三个动作通道，再算刚体变换，不能直接插值末端。
    if frame in reference.FRAMES:
        return key_values(i, frame)
    return tuple((a+b)/2 for a, b in zip(key_values(i, frame-0.25), key_values(i, frame+0.25), strict=True))


def bind(obj, action, slot):
    ad = obj.animation_data_create()
    ad.action = action
    ad.action_slot = action.slots[slot]
    check(ad.action == action and ad.action_slot == action.slots[slot], "action slot assignment")


def setup(ratio=1.5):
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    source_uid = fixture.build("BT_Source", (1, 2))[1][0]
    target_uid = fixture.build("BT_Target", (ratio, 2*ratio))[1][0]
    edit = fixture.switch(target_uid, "OBJECT", "EDIT").data.edit_bones
    root, child = edit["Root"], edit["Child"]
    root.name, child.name = reference.BONES[1]
    child.tail = (-2*ratio*math.sin(reference.PHI), ratio+2*ratio*math.cos(reference.PHI), 0)
    child.roll = 0
    target = fixture.switch(target_uid, "EDIT", "OBJECT")
    source = next(o for o in bpy.context.view_layer.objects if o.session_uid == source_uid)
    rigs = [source, target, fixture.link("BT_SameSlot", target.data), fixture.link("BT_OtherSlot", target.data)]
    for i, obj in enumerate(rigs):
        obj.location = ORIGINS[i]
        obj.rotation_euler.z = math.pi/2 if i else 0
        for p in obj.pose.bones:
            p.rotation_mode = "XYZ"
    for i, obj in enumerate((source, target)):
        action = bpy.data.actions.new(obj.name + "_Input")
        for label in (("Destination", "Control") if i else ("Source",)):
            action.slots.new(id_type="OBJECT", name=label)
        strip = action.layers.new(name="Motion").strips.new(type="KEYFRAME")
        for index, slot in enumerate(action.slots):
            bag = strip.channelbags.new(slot=slot)
            for j, (path, component) in enumerate(reference.channels(obj, i)):
                if not i:
                    keys = [(f, key_values(0, f)[j], "LINEAR") for f in reference.FRAMES]
                else:
                    # 目标和同槽对照为中性姿势。第二槽根 X 在 1..9 从 0 变到 1。
                    keys = [(1, 0, "LINEAR"), (9, int(index == 1 and j == 0), "LINEAR")]
                animation.add_curve(bag, path, component, keys, "CONSTANT")
        bind(obj, action, 0)
        if i:
            bind(rigs[2], action, 0)
            bind(rigs[3], action, 1)
    scene.frame_set(5)
    return rigs


def arguments(source, target):
    src, dst = source.animation_data, target.animation_data
    return dict(reference.arguments(source, target), source_action_uid=src.action.session_uid,
                source_slot_handle=src.action_slot.handle, target_action_uid=dst.action.session_uid,
                target_slot_handle=dst.action_slot.handle)


def signature(action):
    # 文件重开时只比较语义值。包括非目标槽所有键的插值、手柄模式和坐标。
    slots = [(s.handle, s.identifier, s.target_id_type) for s in action.slots]
    curves = [(layer.name, strip.type, bag.slot_handle, c.data_path, c.array_index,
               c.extrapolation, c.mute, c.lock, len(c.modifiers),
               [(tuple(k.co), k.interpolation, k.easing, k.type, k.handle_left_type, k.handle_right_type,
                 tuple(k.handle_left), tuple(k.handle_right)) for k in c.keyframe_points])
              for layer in action.layers for strip in layer.strips for bag in strip.channelbags for c in bag.fcurves]
    return slots, curves


def state(rigs):
    raw = [(obj.animation_data.action.session_uid, obj.animation_data.action_slot.handle,
            [(p.name, p.rotation_mode, tuple(p.location), tuple(p.rotation_euler), tuple(p.scale),
              tuple(p.lock_location), tuple(p.lock_rotation), tuple(p.lock_scale), p.select, p.hide)
             for p in obj.pose.bones]) for obj in rigs]
    return snapshot(), raw, sorted((a.session_uid, a.users, signature(a)) for a in bpy.data.actions)


def protected(rigs, original, copied=False):
    source, target, same, other = rigs
    src, dst = source.animation_data.action, same.animation_data.action
    check((signature(src), signature(dst)) == original and src.users == 1 and dst.users == (2 if copied else 3)
          and source.data != target.data == same.data == other.data and target.data.users == 3
          and len(bpy.data.actions) == 2 + int(copied), "source or original target changed")
    active = target.animation_data.action
    check((active != dst) == copied and active != src and other.animation_data.action == dst,
          "unexpected action sharing")
    if copied:
        slots, curves = signature(active)
        check(active.users == 1 and slots == original[1][0] and len(curves) == len(original[1][1]),
              "copy identity or layout")
        for before, after in zip(original[1][1], curves, strict=True):
            if before[2] == dst.slots[1].handle:
                check(before == after, "non-target slot or handles changed")
            else:
                check(before[:-1] == after[:-1] and before != after, "wrong transferred curve")
    owners = {}
    for obj, action, index in zip(rigs, (src, active, dst, dst), (0, 0, 0, 1), strict=True):
        ad = obj.animation_data
        check(ad.action == action and ad.action_slot == action.slots[index] and not ad.drivers
              and not ad.nla_tracks and not obj.parent and not obj.constraints, "unexpected binding")
        check(all(p.rotation_mode == "XYZ" and not p.constraints and not any(p.lock_location)
                  and not any(p.lock_rotation) and not any(p.lock_scale) for p in obj.pose.bones), "pose lock changed")
        owners.setdefault(action.session_uid, set()).add((obj.session_uid, ad.action_slot.handle))
    for uid, bindings in owners.items():
        page = success(bt.action_bindings(action_uid=uid))
        check(page["total"] == len(bindings) and {(b["owner"]["uid"], b["slot"]["handle"])
              for b in page["items"] if b["kind"] == "ACTIVE" and b["slot_status"] == "BOUND"} == bindings, page)
    return active


def curve_check(obj, i, errors, neutral=False):
    ad = obj.animation_data
    for j, (path, index) in enumerate(reference.channels(obj, i)):
        selector = dict(action_uid=ad.action.session_uid, slot_handle=ad.action_slot.handle,
                        data_path=path, array_index=index)
        keys = success(bt.keyframes(**selector, limit=32))
        frames = (1, 9) if neutral else reference.FRAMES
        check(keys["total"] == len(frames), keys)
        for f, key in zip(frames, keys["items"], strict=True):
            check(key["frame"] == f and key["interpolation"] == "LINEAR", key)
            if i and not neutral:
                check(key["handle_left_type"] == key["handle_right_type"] == "VECTOR", key)
            value = 0 if neutral else key_values(i, f)[j]
            errors["curve"] = max(errors["curve"], abs(key["value"]-value))
        row, = success(bt.fcurves(**selector, frames=TIMES))["items"]
        check(row["extrapolation"] == "CONSTANT" and row["modifier_total"] == 0, row)
        for f, item in zip(TIMES, row["samples"], strict=True):
            check(item["frame"] == f, item)
            value = 0 if neutral else interpolated(i, f)[j]
            errors["curve"] = max(errors["curve"], abs(item["value"]-value))


def control(obj, index, frame, errors):
    # 同槽对象应停在原地，异槽对象随自身的根 X 曲线平移。两者共享目标骨架的静止姿势。
    rows = success(bt.pose_bones(uid=obj.session_uid, space="WORLD", fields=["name", "head", "tail"]))["items"]
    root, child = rows
    check((root["name"], child["name"]) == reference.BONES[1], rows)
    origin = ORIGINS[index]
    offset = (frame-1)/8 if index == 3 else 0
    for actual, point in zip((root["head"], root["tail"], child["tail"]), reference.expected(1, 1), strict=True):
        expected = [point[0], point[1] + origin[1] + offset, point[2]]
        errors["control"] = max(errors["control"], math.dist(actual, expected))
    return child["tail"]


def measure(rigs, mode):
    source, target, same, other = rigs
    scene = bpy.context.scene
    check((scene.frame_current, scene.frame_subframe) == (5, 0), "measurement start")
    initial = state(rigs)
    errors = dict.fromkeys(("curve", "channel", "world", "control", "sample", "root", "angle_deg", "support"), 0.)
    curve_check(source, 0, errors)
    curve_check(target, mode or 1, errors, neutral=not mode)
    args = reference.arguments(source, target)
    ref, keys, midpoints, fixed, tails = None, [], [], [], []
    for f in TIMES:
        scene.frame_set(int(f), subframe=f-int(f))
        src = reference.bone_sample(source, 0, f, errors)
        dst = reference.bone_sample(target, mode or 1, f if mode else 1, errors)
        fixed.append((src, control(same, 2, f, errors), control(other, 3, f, errors)))
        tails.append(dst)
        if not mode:
            continue
        # 动作换绑或文件重开后必须从第一个实测时刻重新获取参考样本。
        if ref is None:
            ref = success(bt.retarget_motion(**args, tolerance=EPS))["sample"]
            ref = json.loads(json.dumps(ref, allow_nan=False))
        data = success(bt.retarget_motion(**args, tolerance=EPS, reference=ref))
        for side, pose in (("source", src), ("target", dst)):
            sample = data["sample"][side]
            errors["sample"] = max(errors["sample"], math.dist(pose[0], sample["root"]),
                                   math.dist(pose[1], sample["supports"][0]))
        reading = reference.comparison(data["comparison"], mode, f, errors)
        if f in reference.FRAMES:
            keys.append(reading)
        else:
            check(reading["status"] == "SOURCE_MOVED", (f, reading))
            midpoints.append(reading)
    scene.frame_set(5)
    check(initial == state(rigs), "measurement changed sample")
    check(max(errors.values()) < EPS, errors)
    result = dict(fixed=fixed, tails=tails, errors=errors)
    if mode:
        result["summary"] = dict(reference.summarize(reference.MODES[mode], keys),
                                 source_moved=len(midpoints),
                                 source_mid_peak=max(r["source_drift"] for r in midpoints),
                                 target_mid_peak=max(r["target_drift"] for r in midpoints),
                                 midpoint=midpoints[6], errors=errors, tail_at_peak=tails[16][1])
    return result


def receipt(result, args):
    check(result["protected_verified"] and result["pose_changed"]
          and result["source_action_uid"] == args["source_action_uid"]
          and result["target_action_uid"] == args["target_action_uid"]
          and result["copy_action_uid"] not in (args["source_action_uid"], args["target_action_uid"]),
          "wrong action receipt")


def exercise(path):
    from BlenderTools import _changes
    from transfer_guards import exercise_guards

    rigs = setup()
    source, target = rigs[:2]
    src, dst = source.animation_data.action, target.animation_data.action
    original = signature(src), signature(dst)
    args = arguments(source, target)
    protected(rigs, original)
    before = state(rigs)
    guards = exercise_guards(bt, bpy, check, success, failure, source, target, json.loads(json.dumps(args)))
    check(state(rigs) == before and not _changes._pending, "guard restoration")
    baseline = measure(rigs, 0)
    effects = {}
    for i, options in enumerate((dict(root_scale=1, compensate_rest=False),
                                 dict(compensate_rest=False), {}), 1):
        dirty = bpy.data.is_dirty
        request = success(bt.plan_retarget_transfer(**args, **options))
        check(request["status"] == "READY" and request["ready"] and not request["blockers"]
              and request["frame_total"] == len(reference.FRAMES) and len(request["channels"]) == 3
              and abs(request["root_scale"] - (1 if i == 1 else 1.5)) < EPS
              and request["compensate_rest"] == (i == 3), request)
        check({(c["data_path"], c["array_index"]) for c in request["channels"]}
              == set(reference.channels(target, 1)), "unexpected channel mapping")
        for channel in request["channels"]:
            check(channel["changed"] and channel["original_count"] == 2
                  and channel["planned_count"] == len(reference.FRAMES), channel)
        check(state(rigs) == before and dirty == bpy.data.is_dirty, "plan changed sample")
        preview = success(bt.model(plan=request))
        receipt(preview, args)
        check(preview["restored"] and not preview["recovery"] and state(rigs) == before
              and not _changes._pending, "preview changed binding or data")
        protected(rigs, original)
        kept = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
        receipt(kept, args)
        active = protected(rigs, original, True)
        token = kept["recovery"]
        check(not kept["restored"] and token and active.session_uid == kept["copy_action_uid"], "missing copy")
        readings = measure(rigs, i)
        check(readings["fixed"] == baseline["fixed"] and readings["tails"] != baseline["tails"],
              "control changed or transfer ineffective")
        effects[reference.MODES[i]] = readings["summary"]
        if i == 3:
            saved = keyframe.save_copy(path)
            reload_data = (saved, animation.scene_key(), [o.name for o in rigs], src.name, dst.name, active.name,
                           original, signature(active), readings)
        restored = success(bt.restore_model(token=token))
        check(restored["restored"] and restored["baseline"] == kept["before"] and not _changes._pending,
              "recovery mismatch")
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        protected(rigs, original)
        check(state(rigs) == before and measure(rigs, 0) == baseline, ("animation rollback", reference.MODES[i]))
    return dict(frame_total=len(TIMES), key_total=len(reference.FRAMES), midpoint_total=len(TIMES)//2,
                modes=effects, baseline_errors=baseline["errors"], tolerance=EPS, restored=True,
                preview=True, shared_controls=True), guards, reload_data


def remeasure(path, fingerprint, scene, names, source_name, target_name, copy_name, original, copied, readings):
    animation.reopen(path, fingerprint, scene)
    rigs = [bpy.data.objects[name] for name in names]
    check(all(obj.type == "ARMATURE" and not obj.library for obj in rigs)
          and rigs[0].animation_data.action.name == source_name and rigs[2].animation_data.action.name == target_name,
          "reloaded rig identities")
    active = protected(rigs, original, True)
    check(active.name == copy_name and signature(active) == copied, "reopened action copy")
    repeated = measure(rigs, 3)
    check(repeated == readings, "reopened compensated poses differ")
    return repeated["errors"]


def three_axes():
    """根与子骨滚转角不同。以实际源姿势为参照，检查三轴平移和两级旋转。"""
    uids = [fixture.build(name, lengths)[1][0] for name, lengths in
            (("BT_Raw", (1, 2)), ("BT_Roll", (1.5, 3)))]
    edit = fixture.switch(uids[1], "OBJECT", "EDIT").data.edit_bones
    edit["Root"].roll, edit["Child"].roll = 0.35, -0.17
    target = fixture.switch(uids[1], "EDIT", "OBJECT")
    source = next(o for o in bpy.context.view_layer.objects if o.session_uid == uids[0])
    values = [("Root", "location", (0.8, 0.5, -0.4)), ("Root", "rotation_euler", (0.2, -0.1, 0.3)),
              ("Child", "rotation_euler", (-0.25, 0.15, 0.4))]
    neutral = [(-2, 0, "LINEAR"), (7, 0, "LINEAR")]
    for obj in (source, target):
        act = bpy.data.actions.new(obj.name + "_Action")
        slot = act.slots.new(id_type="OBJECT", name="Bones")
        bag = act.layers.new(name="Motion").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
        for name, prop, axes in values:
            p = obj.pose.bones[name]
            p.rotation_mode = "XYZ"
            path = p.path_from_id(prop)
            for i, x in enumerate(axes):
                if obj == target and name == "Child" and i == 2:
                    continue
                rows = [(1, 0, "LINEAR"), (2, x, "LINEAR"), (3, -x/2, "LINEAR")]
                animation.add_curve(bag, path, i, rows if obj == source else neutral, "CONSTANT")
        bind(obj, act, 0)
    scene = bpy.context.scene
    scene.frame_set(2)
    args = dict(source_uid=uids[0], target_uid=uids[1], root="Root",
                source_action_uid=source.animation_data.action.session_uid,
                source_slot_handle=source.animation_data.action_slot.handle,
                target_action_uid=act.session_uid, target_slot_handle=slot.handle)
    missing = success(bt.plan_retarget_transfer(**args))
    check("MISSING_TARGET_CHANNEL" in missing["blockers"], missing)
    failure(bt.model(plan=missing), "BLOCKED")
    animation.add_curve(bag, target.pose.bones["Child"].path_from_id("rotation_euler"), 2, neutral, "CONSTANT")
    act.update_tag()
    scene.frame_set(2)
    before = state([source, target])
    plan = success(bt.plan_retarget_transfer(**args))
    check(plan["ready"] and plan["replaced_keys"] == 18 and plan["written_keys"] == 27
          and all(row["original_range"] == [-2, 7] for row in plan["channels"]), plan)
    kept = success(bt.model(plan=plan, keep=True))
    peak = orientation = 0
    for frame in (1, 2, 3):
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        a, b = (obj.evaluated_get(graph).pose.bones for obj in (source, target))
        for name in ("Root", "Child"):
            peak = max(peak, (1.5*a[name].head - b[name].head).length, (1.5*a[name].tail - b[name].tail).length)
            delta = a[name].matrix.to_3x3() - b[name].matrix.to_3x3()
            orientation = max(orientation, *(row.length for row in delta))
    check(max(peak, orientation) < EPS, (peak, orientation))
    scene.frame_set(2)
    success(bt.restore_model(token=kept["recovery"]))
    check(state([source, target]) == before, "3D baseline")
    return dict(missing=True, restored=True, endpoint_error=peak, basis_error=orientation)


def run(folder):
    baseline, sample = folder / "baseline.blend", folder / "transfer.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    original = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    axes = three_axes()
    animation.reopen(baseline, original, factory)
    audit, guards, saved = exercise(sample)
    guards["axes"] = axes
    check(baseline.samefile(bpy.data.filepath) and digest(baseline) == original, "factory file changed")
    audit["reopen_errors"] = remeasure(sample, *saved)
    audit["reopened"] = True
    check(sample.samefile(bpy.data.filepath) and digest(sample) == saved[0], "transfer file changed")
    animation.reopen(baseline, original, factory)
    check(not bpy.data.armatures and not bpy.data.actions and digest(baseline) == original, "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: original, sample.name: saved[0]}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_RETARGET_TRANSFER=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_animation as animation
    import blender_keyframe_edit as keyframe
    import blender_retarget as reference
    import blender_rig as fixture
    import BlenderTools as bt

    key_values = reference.inputs
    # 与上一批同时摆放三个目标不同，这里始终在同一对象依次核对三种方案。
    origins = (ORIGINS[0], ORIGINS[1], ORIGINS[1], ORIGINS[1])
    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(keyframe, create=True, bpy=bpy, check=check, digest=digest), \
            patch.multiple(reference, create=True, check=check, bt=bt, success=success, animation=animation,
                           ORIGINS=origins, inputs=interpolated):
        run(destination(__file__))
