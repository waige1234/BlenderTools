"""第四阶段第四批。只读重定向预检，独立合成三种目标动画，逐帧核对世界根运动与支撑漂移。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
PHI = math.radians(20)
FRAMES = tuple(1 + i/2 for i in range(17))
PROBE = 4.25
MODES = ("source", "direct", "scaled", "compensated")
ORIGINS = ((0, 0, 0), (7, 0, 1), (7, 6, 1), (7, 12, 1))
BONES = (("Root", "Child"), ("Base", "Tip"))


def inputs(i, frame):
    # 每个实测键都使源末端回到 (0, 3, 0)。四分之一帧另查线性插值产生的弦高误差。
    if frame == PROBE:
        return tuple((a+b)/2 for a, b in zip(inputs(i, 4), inputs(i, 4.5), strict=True))
    theta = math.radians(60 * (1 - abs(frame - 5)/4))
    length = 3 if i >= 2 else 2
    return length*math.sin(theta), length*(1-math.cos(theta)), theta - (PHI if i == 3 else 0)


def expected(i, frame):
    x, y, angle = inputs(i, frame)
    length = 1.5 if i else 1
    if i:
        angle += PHI

    def world(u, v):
        a, b, z = ORIGINS[i]
        return [a-v, b+u, z] if i else [u, v, 0]

    return (world(x, y), world(x, y+length),
            world(x - 2*length*math.sin(angle), y + length + 2*length*math.cos(angle)))


def channels(obj, i):
    root, child = (obj.pose.bones[name] for name in BONES[bool(i)])
    loc = root.path_from_id("location")
    return [(loc, 0), (loc, 1), (child.path_from_id("rotation_euler"), 2)]


def setup():
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    uid = fixture.build("BT_Source", (1, 2))[1][0]
    target = fixture.build("BT_Direct", (1.5, 3))[1][0]
    edit = fixture.switch(target, "OBJECT", "EDIT").data.edit_bones
    root, child = edit["Root"], edit["Child"]
    root.name, child.name = BONES[1]
    child.tail = (-3*math.sin(PHI), 1.5+3*math.cos(PHI), 0)
    child.roll = 0
    target = fixture.switch(target, "EDIT", "OBJECT")
    source = next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)
    rigs = [source, target, fixture.link("BT_Scaled", target.data), fixture.link("BT_Compensated", target.data)]
    for i, obj in enumerate(rigs):
        obj.location = ORIGINS[i]
        obj.rotation_euler.z = math.pi/2 if i else 0
        for p in obj.pose.bones:
            p.rotation_mode = "XYZ"
        # 这些是相互独立的验收输入。待测工具不创建动作，也不负责写入目标曲线。
        action = bpy.data.actions.new(obj.name + "_Input")
        slot = action.slots.new(id_type="OBJECT", name=obj.name)
        bag = action.layers.new(name="Motion").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
        for j, (path, index) in enumerate(channels(obj, i)):
            rows = [(f, inputs(i, f)[j], "LINEAR") for f in FRAMES]
            animation.add_curve(bag, path, index, rows, "CONSTANT")
        binding = obj.animation_data_create()
        binding.action = action
        binding.action_slot = slot
    scene.frame_set(1)
    return rigs


def arguments(source, target):
    return dict(source_uid=source.session_uid, target_uid=target.session_uid,
                mapping=[dict(source=a, target=b) for a, b in zip(*BONES, strict=True)],
                root="Root", supports=[dict(bone="Child", point="TAIL")], scale_bone="Child")


def signature(rigs):
    # 另存重开只比较语义值，不沿用旧 UID 或 RNA 引用。
    check(len(bpy.data.armatures) == 2 and rigs[0].data.users == 1 and rigs[1].data.users == 3
          and all(o.data == rigs[1].data for o in rigs[1:]) and len(bpy.data.actions) == 4, "shared identities")
    result = []
    for obj in rigs:
        ad = obj.animation_data
        action = ad.action
        check(not ad.drivers and not ad.nla_tracks and action.name == obj.name + "_Input"
              and action.users == 1 and ad.action_slot == action.slots[0], "independent action")
        rest = [(b.name, b.parent.name if b.parent else None, b.use_connect, tuple(b.head_local),
                 tuple(b.tail_local), tuple(tuple(r) for r in b.matrix_local)) for b in obj.data.bones]
        keys = [(bag.slot_handle, c.data_path, c.array_index, c.extrapolation, c.mute, len(c.modifiers),
                 [(tuple(k.co), k.interpolation, tuple(k.handle_left), tuple(k.handle_right))
                  for k in c.keyframe_points])
                for layer in action.layers for strip in layer.strips for bag in strip.channelbags for c in bag.fcurves]
        result.append((obj.name, obj.data.name, rest, action.name, ad.action_slot.identifier, keys))
    return result


def state(rigs):
    # 把当前帧输入、骨架选择和动作身份也纳入只读对照。
    raw = [(obj.animation_data.action.session_uid, obj.animation_data.action_slot.handle,
            [(p.name, p.rotation_mode, tuple(p.location), tuple(p.rotation_euler), tuple(p.scale),
              p.select, p.hide, len(p.constraints)) for p in obj.pose.bones]) for obj in rigs]
    return snapshot(), signature(rigs), raw, bpy.data.is_dirty


def check_curves(rigs, errors):
    for i, obj in enumerate(rigs):
        ad = obj.animation_data
        args = dict(action_uid=ad.action.session_uid, slot_handle=ad.action_slot.handle)
        times = [*FRAMES, PROBE]
        for j, (path, index) in enumerate(channels(obj, i)):
            selector = dict(args, data_path=path, array_index=index)
            page = success(bt.keyframes(**selector, limit=32))
            check(page["total"] == len(FRAMES), page)
            for f, row in zip(FRAMES, page["items"], strict=True):
                check(row["frame"] == f and row["interpolation"] == "LINEAR", row)
                errors["curve"] = max(errors["curve"], abs(row["value"]-inputs(i, f)[j]))
            curve, = success(bt.fcurves(**selector, frames=times))["items"]
            for f, row in zip(times, curve["samples"], strict=True):
                check(row["frame"] == f, row)
                errors["curve"] = max(errors["curve"], abs(row["value"]-inputs(i, f)[j]))


def plan(args, errors):
    page = success(bt.plan_retarget(**args))
    check(page["ready"] and not page["blockers"] and page["total"] == page["valid_total"] == 2
          and page["mapping_mode"] == "EXPLICIT" and page["scale_method"] == "BONE"
          and page["source_coverage"] == page["target_coverage"] == 1, page)
    check({"REST_ORIENTATION", "SHARED_ARMATURE"} <= set(page["warnings"]), page["warnings"])
    for side in ("source", "target"):
        owner = success(bt.animation(uid=args[side + "_uid"]))
        bound = page[side]["animation"]
        check(bound["slot_status"] == "BOUND" and bound["slot"] == owner["slot"]
              and bound["action"] == owner["action"], bound)
    errors["ratio"] = max(errors["ratio"], abs(page["scale"]-1.5))
    for j, row in enumerate(page["items"]):
        check((row["source"], row["target"]) == (BONES[0][j], BONES[1][j]), row)
        errors["ratio"] = max(errors["ratio"], abs(row["ratio"]-1.5))
        errors["rest_deg"] = max(errors["rest_deg"], abs(row["rest_angle_deg"] - 20*j))
    for j in (0, 1):
        part = success(bt.plan_retarget(**args, offset=j, limit=1))
        check(part["ready"] and part["total"] == 2 and part["scale"] == page["scale"]
              and part["binding_id"] == page["binding_id"] and part["warnings"] == page["warnings"]
              and part["next_offset"] == (1 if j == 0 else None)
              and part["items"][0]["source"] == BONES[0][j], part)
    return page["warnings"]


def bone_sample(obj, i, frame, errors):
    rows = success(bt.pose_bones(uid=obj.session_uid, space="WORLD", limit=2,
                                 fields=["name", "head", "tail", "evaluated_basis"]))["items"]
    root, child = rows
    check((root["name"], child["name"]) == BONES[bool(i)], rows)
    head, joint, tail = expected(i, frame)
    errors["world"] = max(errors["world"], math.dist(root["head"], head), math.dist(root["tail"], joint),
                          math.dist(child["head"], joint), math.dist(child["tail"], tail))
    basis = root["evaluated_basis"]
    x, y, angle = inputs(i, frame)
    errors["channel"] = max(errors["channel"], abs(basis[0][3]-x), abs(basis[1][3]-y),
                            abs(animation.angle(child["evaluated_basis"])-angle))
    return root["head"], child["tail"]


def delta(a, b):
    return [x-y for x, y in zip(a, b, strict=True)]


def comparison(result, i, frame, errors):
    source, target = expected(0, frame), expected(i, frame)
    reference, initial = expected(0, 1), expected(i, 1)
    a, b = delta(source[0], reference[0]), delta(target[0], initial[0])
    aligned = [-1.5*a[1], 1.5*a[0], 0]
    root = result["root"]
    errors["root"] = max(errors["root"], abs(result["world_scale"]-1.5), math.dist(root["source_delta"], a),
                         math.dist(root["target_delta"], b), math.dist(root["expected_delta"], aligned),
                         abs(root["error"]-math.dist(b, aligned)))
    for side, movement in (("source", a), ("target", b)):
        errors["root"] = max(errors["root"], math.hypot(*root[side + "_object_delta"]),
                             math.hypot(*root[side + "_carried_delta"]),
                             math.dist(root[side + "_pose_delta"], movement))
    errors["angle_deg"] = max(errors["angle_deg"], abs(root["angle_error_deg"]))
    point, = result["supports"]
    source_shift, shift = delta(source[2], reference[2]), delta(target[2], initial[2])
    aligned_shift = [-1.5*source_shift[1], 1.5*source_shift[0], 0]
    source_drift, drift = math.hypot(*source_shift), math.hypot(*shift)
    errors["support"] = max(errors["support"], abs(point["source_drift"]-source_drift),
                            abs(point["target_drift"]-drift), abs(point["source_horizontal"]-source_drift),
                            math.dist(point["source_delta"], source_shift), math.dist(point["target_delta"], shift),
                            math.dist(point["expected_delta"], aligned_shift),
                            abs(point["error"] - math.dist(shift, aligned_shift)),
                            abs(point["target_horizontal"]-drift), abs(point["source_dz"]), abs(point["target_dz"]))
    check(point["source_planted"] == (source_drift <= EPS) and point["target_planted"] == (drift <= EPS),
          (i, frame, point, source_drift, drift))
    status = "SOURCE_MOVED" if source_drift > EPS else "TARGET_DRIFT" if drift > EPS else "PLANTED"
    check(point["status"] == status and point["target_sliding"] == (status == "TARGET_DRIFT")
          and not point["target_lifted"] and not point["target_dropped"], point)
    return dict(frame=frame, root_error=root["error"], source_drift=point["source_drift"],
                target_drift=point["target_drift"], status=point["status"])


def summarize(mode, rows):
    peak = max(rows, key=lambda r: r["target_drift"])
    root = max(r["root_error"] for r in rows)
    end = rows[-1]["target_drift"]
    check(end < EPS and all(r["source_drift"] < EPS for r in rows), (mode, rows))
    check((root > EPS) == (mode == "direct"), ("root motion", mode, root))
    if mode == "compensated":
        check(peak["target_drift"] < EPS, (mode, peak))
    else:
        check(peak["frame"] == 5 and peak["target_drift"] > 1, (mode, peak))
    return dict(root_peak=root, drift_peak=peak["target_drift"], peak_frame=peak["frame"],
                end_drift=end, sliding_samples=sum(r["status"] == "TARGET_DRIFT" for r in rows),
                samples=[r for r in rows if r["frame"] in (1, 3.5, 5, 6.5, 9)])


def measure(rigs):
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    check(abs(fps - 30000/1001) < EPS and (scene.frame_current, scene.frame_subframe) == (1, 0), "sample time")
    initial = state(rigs)
    errors = dict.fromkeys(("curve", "channel", "world", "ratio", "rest_deg", "angle_deg", "sample",
                            "root", "support"), 0.0)
    check_curves(rigs, errors)
    options = [arguments(rigs[0], target) for target in rigs[1:]]
    warnings = [plan(args, errors) for args in options]
    check(state(rigs) == initial, "preflight changed scene")
    references, rows, probe = {}, {mode: [] for mode in MODES[1:]}, {}
    for f in (*FRAMES, PROBE):
        # 仅台架显式切帧。所有工具按当前场景时间读取，两次采样之间仅传可序列化的参考值。
        scene.frame_set(int(f), subframe=f-int(f))
        before = state(rigs)
        bones = [bone_sample(obj, i, f, errors) for i, obj in enumerate(rigs)]
        for i, (mode, args) in enumerate(zip(MODES[1:], options, strict=True), 1):
            if mode not in references:
                ref = success(bt.retarget_motion(**args, tolerance=EPS))
                check(ref["comparison"] is None, "implicit reference")
                references[mode] = json.dumps(ref["sample"], allow_nan=False)
            result = success(bt.retarget_motion(**args, tolerance=EPS, reference=json.loads(references[mode])))
            sample = result["sample"]
            check(sample["frame"] == f, (mode, sample))
            for label, j in (("source", 0), ("target", i)):
                point, = sample[label]["supports"]
                errors["sample"] = max(errors["sample"], math.dist(sample[label]["root"], bones[j][0]),
                                       math.dist(point, bones[j][1]))
            values = comparison(result["comparison"], i, f, errors)
            if f == 5:
                values.update(target_root=bones[i][0], target_tail=bones[i][1], source_tail=bones[0][1])
            if f == PROBE:
                probe[mode] = values
            else:
                rows[mode].append(values)
        check(state(rigs) == before, ("motion query changed scene", f))
    scene.frame_set(1)
    check(state(rigs) == initial, "reference frame restoration")
    check(all(v < (0.001 if name.endswith("_deg") else EPS) for name, v in errors.items()), errors)
    return dict(frame_total=len(FRAMES), fps=fps, tolerance=EPS, errors=errors, warnings=warnings,
                modes={k: summarize(k, r) for k, r in rows.items()}, between_keys=probe, read_only=True)


def create_sample(path):
    from retarget_guards import exercise_guards

    rigs = setup()
    before = state(rigs)
    args = arguments(*rigs[:2])
    guards = exercise_guards(bt, bpy, check, success, failure, *rigs[:2], args)
    check(state(rigs)[:-1] == before[:-1], "guards restoration")
    audit = measure(rigs)
    names = [o.name for o in rigs]
    saved = animation.save(path)
    return audit, guards, (saved, animation.scene_key(), names, signature(rigs))


def remeasure(path, saved, scene, names, original):
    animation.reopen(path, saved, scene)
    rigs = [bpy.data.objects[name] for name in names]
    check(all(o.type == "ARMATURE" and not o.library for o in rigs) and signature(rigs) == original,
          "reloaded skeletons or actions changed")
    return measure(rigs)


def run(folder):
    from retarget_guards import exercise_hierarchy

    baseline, sample = folder / "baseline.blend", folder / "retarget.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    original = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    structure = exercise_hierarchy(bt, bpy, check, success, failure)
    animation.reopen(baseline, original, factory)
    check(not bpy.data.armatures and not bpy.data.actions, "temporary hierarchy remains")
    audit, guards, saved = create_sample(sample)
    guards["hierarchy"] = structure
    repeated = remeasure(sample, *saved)
    check(repeated == audit, "reloaded motion differs")
    audit.update(reopened=True, reopen_errors=repeated["errors"])
    check(sample.samefile(bpy.data.filepath) and digest(sample) == saved[0], "motion file changed")
    animation.reopen(baseline, original, factory)
    check(not bpy.data.armatures and not bpy.data.actions and digest(baseline) == original, "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: original, sample.name: saved[0]}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_RETARGET=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_animation as animation
    import blender_rig as fixture
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, digest=digest):
        run(destination(__file__))
