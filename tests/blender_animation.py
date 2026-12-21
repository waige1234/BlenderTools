"""第四阶段首批。双骨架共享动作，用独立数学对照槽位、原始曲线和约束后的姿势。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
FRAMES = [0, 1, 2, 2.25, 2.5, 2.75, 3, 4, 5, 5.5, 6, 7, 8]
# 源骨架、受约束骨架。每行列出帧、Z 角度数和该键之后的插值。
ROTATIONS = (
    ((1, 30, "BEZIER"), (4, 60, "BEZIER"), (7, 30, "BEZIER")),
    ((1, 0, "LINEAR"), (2, 10, "CONSTANT"), (2.5, 20, "LINEAR"), (7, 65, "LINEAR")),
)
LENGTHS = ((3, 2), (2, 1))


def expected(frame):
    # 源键的横向手柄长度为帧间隔的三分之一，时间线性，纵向为三次缓入缓出。
    t = max(0, 1 - abs(frame - 4)/3)
    source = math.radians(30 + 30 * t*t * (3 - 2*t))
    # [2, 2.5) 保持 10°，2.5 处跳为 20°。动作区间外仍按每帧 10° 延伸。
    target = math.radians(10*(frame - 1) if frame < 2 else 10 if frame < 2.5 else 20 + 10*(frame - 2.5))
    return ((source, -3 + max(0, min(1, (frame - 1)/6))), (target, 2))


def add_curve(bag, path, index, rows, extrapolation):
    curve = bag.fcurves.new(path, index=index)
    curve.extrapolation = extrapolation
    curve.keyframe_points.add(len(rows))
    for key, (frame, value, interpolation) in zip(curve.keyframe_points, rows, strict=True):
        key.co = (frame, value)
        key.interpolation = interpolation
        if interpolation == "BEZIER":
            key.handle_left_type = key.handle_right_type = "FREE"
            key.handle_left = (frame - 1, value)
            key.handle_right = (frame + 1, value)
    curve.update()


def setup():
    ids = [fixture.build(name, lengths)[1] for name, lengths in
           zip(("BT_Long", "BT_Short"), LENGTHS, strict=True)]
    objects = {o.session_uid: o for o in bpy.context.view_layer.objects}
    rigs = [objects[uid] for uid, _ in ids]
    action = bpy.data.actions.new("BT_Slotted")
    handles = [action.slots.new(id_type="OBJECT", name=obj.name).handle for obj in rigs]
    strip = action.layers.new(name="BT_Motion").strips.new(type="KEYFRAME")
    for i, rig in enumerate(rigs):
        root = rig.pose.bones["Root"]
        root.rotation_mode = "XYZ"
        bag = strip.channelbags.new(slot=action.slots[i])
        rows = [(f, math.radians(v), interp) for f, v, interp in ROTATIONS[i]]
        add_curve(bag, root.path_from_id("rotation_euler"), 2, rows, "LINEAR" if i else "CONSTANT")
        # 与旋转独立的控制通道。源沿 X 平移，短骨架固定在 X=2。
        rows = [(f, expected(f)[i][1], "LINEAR") for f in (1, 7)]
        add_curve(bag, root.path_from_id("location"), 0, rows, "CONSTANT")
        binding = rig.animation_data_create()
        binding.action = action
        binding.action_slot = action.slots[i]
        check(binding.action == action and binding.action_slot.handle == handles[i], "slot assignment")
    con = rigs[1].pose.bones["Root"].constraints.new("COPY_ROTATION")
    con.target, con.subtarget = rigs[0], "Root"
    con.owner_space = con.target_space = "POSE"
    con.mix_mode, con.influence = "REPLACE", 0.5
    bpy.context.view_layer.update()
    check(len(set(handles)) == 2 and len(action.slots) == 2 and action.users == 2, "shared action")
    return rigs, action, handles


def state(rigs, action):
    scene = bpy.context.scene
    return dict(scene=snapshot(), dirty=bpy.data.is_dirty, rate=(scene.render.fps, scene.render.fps_base),
                actions=sorted((a.session_uid, a.users) for a in bpy.data.actions),
                owners=[(o.session_uid, o.animation_data.action.session_uid, o.animation_data.action_slot.handle,
                         len(o.animation_data.drivers), len(o.animation_data.nla_tracks)) for o in rigs],
                slots=[(s.handle, s.identifier, s.target_id_type) for s in action.slots],
                curves=[(layer.name, strip.type, bag.slot_handle, c.data_path, c.array_index, c.extrapolation,
                         c.mute, len(c.modifiers), [(tuple(k.co), k.interpolation, k.handle_left_type,
                                                   k.handle_right_type, tuple(k.handle_left), tuple(k.handle_right))
                                                  for k in c.keyframe_points])
                        for layer in action.layers for strip in layer.strips for bag in strip.channelbags
                        for c in bag.fcurves],
                channels=[(p.name, tuple(p.location), tuple(p.rotation_euler), tuple(p.scale),
                           [(c.name, c.influence, c.target.session_uid, c.subtarget, c.target_space, c.owner_space)
                            for c in p.constraints]) for o in rigs for p in o.pose.bones])


def keys(args, index):
    first = success(bt.keyframes(**args, offset=0, limit=2))
    rest = success(bt.keyframes(**args, offset=2, limit=2))
    rows = first["items"] + rest["items"]
    check(first["time_basis"] == "ACTION" and first["total"] == len(ROTATIONS[index])
          and first["next_offset"] == 2 and rest["next_offset"] is None, (first, rest))
    for i, (row, (frame, angle, mode)) in enumerate(zip(rows, ROTATIONS[index], strict=True)):
        value = math.radians(angle)
        check(row["index"] == i and row["frame"] == frame and abs(row["value"] - value) < EPS
              and row["interpolation"] == mode, row)
        if mode == "BEZIER":
            check(row["handle_left_type"] == row["handle_right_type"] == "FREE"
                  and math.dist(row["handle_left"], [frame-1, value]) < EPS
                  and math.dist(row["handle_right"], [frame+1, value]) < EPS, row)
    return [[row[k] for k in ("frame", "value", "interpolation")] for row in rows]


def curves(rigs, action, handles):
    uid = action.session_uid
    path = rigs[0].pose.bones["Root"].path_from_id("rotation_euler")
    all_slots = success(bt.fcurves(action_uid=uid, data_path=path, array_index=2))
    check(all_slots["total"] == 2 and {row["slot_handle"] for row in all_slots["items"]} == set(handles),
          all_slots)
    outputs = []
    largest = 0
    for i, handle in enumerate(handles):
        selector = dict(action_uid=uid, slot_handle=handle)
        args = dict(selector, data_path=path, array_index=2)
        page = success(bt.fcurves(**args, frames=FRAMES, limit=1))
        row, = page["items"]
        check(page["time_basis"] == "ACTION" and page["total"] == 1 and row["slot_handle"] == handle
              and row["data_path"] == path and row["array_index"] == 2 and row["layer_index"] == row["strip_index"] == 0
              and row["keyframe_total"] == len(ROTATIONS[i]) and row["sampled_total"] == row["modifier_total"] == 0
              and row["extrapolation"] == ("LINEAR" if i else "CONSTANT"), page)
        actual = rigs[i].animation_data.action
        bags = actual.layers[0].strips[0].channelbags
        bag = next(b for b in bags if b.slot_handle == handle)
        direct = next(c for c in bag.fcurves if c.data_path == path and c.array_index == 2)
        location = rigs[i].pose.bones["Root"].path_from_id("location")
        control, = success(bt.fcurves(**selector, data_path=location, array_index=0, frames=FRAMES))["items"]
        for f, z, x in zip(FRAMES, row["samples"], control["samples"], strict=True):
            angle, distance = expected(f)[i]
            error = max(abs(z["value"] - angle), abs(x["value"] - distance), abs(z["value"] - direct.evaluate(f)))
            check(z["frame"] == x["frame"] == f and error < EPS, (i, f, z, x, angle, distance, error))
            largest = max(largest, error)
        # 相邻、重叠及重复输入时间均需按请求顺序保留，包含 2.5 帧的跳变点。
        for window in ((2, 3, 4), (4, 5, 6), (5, 4, 3, 4)):
            times = [FRAMES[j] for j in window]
            part, = success(bt.fcurves(**args, frames=times, fields=["samples"]))["items"]
            check(part == {"samples": [row["samples"][j] for j in window]}, ("window", i, times, part))
        outputs.append(dict(handle=handle, extrapolation=row["extrapolation"], keys=keys(args, i),
                            samples=[r["value"] for r in row["samples"]]))
        missing = dict(args, array_index=1)
        check(success(bt.fcurves(**missing))["total"] == 0, "unexpected Y curve")
        failure(bt.keyframes(**missing), "FCURVE_NOT_FOUND")
    return outputs, largest


def bindings(rigs, action, handles):
    uid = action.session_uid
    actions = success(bt.actions(limit=1))
    item, = actions["items"]
    check(actions["total"] == 1 and item["uid"] == uid and item["slot_total"] == item["bag_total"] == 2
          and item["curve_total"] == 4 and item["owner_total"] == 2 and item["frame_range"] == [1, 7], actions)
    active = success(bt.action_bindings(action_uid=uid))
    check(active["total"] == 2 and {(r["kind"], r["owner"]["uid"], r["slot"]["handle"], r["slot_status"])
                                    for r in active["items"]} == {
        ("ACTIVE", obj.session_uid, handle, "BOUND") for obj, handle in zip(rigs, handles, strict=True)
    }, active)
    for i, rig in enumerate(rigs):
        animation = success(bt.animation(uid=rig.session_uid))
        check(animation["action"]["uid"] == uid and animation["slot"]["handle"] == handles[i]
              and animation["owner"]["uid"] == rig.session_uid and animation["slot_status"] == "BOUND"
              and animation["curve_total"] == 2, animation)
        page = success(bt.action_slots(action_uid=uid, offset=i, limit=1))
        row, = page["items"]
        check(page["total"] == 2 and page["next_offset"] == (1 if i == 0 else None)
              and row["index"] == i and row["handle"] == handles[i]
              and row["identifier"] == action.slots[i].identifier and row["target_id_type"] == "OBJECT"
              and row["curve_total"] == 2 and row["owner_total"] == 1, page)


def angle(matrix):
    return math.atan2(matrix[1][0], matrix[0][0])


def playback(rigs, action, handles, outputs):
    scene = bpy.context.scene
    ends, rotations, channels, rows = [], [], [], []
    for j, frame in enumerate(FRAMES):
        # 只在台架显式切帧，原曲线读取和姿势查询本身不能改时间。
        scene.frame_set(int(frame), subframe=frame-int(frame))
        before = state(rigs, action)
        result = []
        a, b = expected(frame)
        for i, (raw, x) in enumerate((a, b)):
            final = raw if i == 0 else (a[0] + raw)/2
            uid = rigs[i].session_uid
            animation = success(bt.animation(uid=uid))
            check(animation["slot"]["handle"] == handles[i] and animation["frame"] == int(frame)
                  and animation["subframe"] == frame-int(frame) and animation["fps"] == scene.render.fps
                  and animation["fps_base"] == scene.render.fps_base, animation)
            root = fixture.pose(uid, "WORLD", "Root")
            child = fixture.pose(uid, "WORLD")
            control = outputs[i]["samples"][j]
            channels.extend([abs(angle(root["evaluated_basis"]) - control), abs(raw - control)])
            rotations.extend([abs(angle(root["matrix"]) - final), abs(angle(child["matrix"]) - final)])
            for name, row, start, end in (("Root", root, 0, LENGTHS[i][0]),
                                          ("Child", child, LENGTHS[i][0], sum(LENGTHS[i]))):
                for field, distance in (("head", start), ("tail", end)):
                    point = [x - distance*math.sin(final), distance*math.cos(final), 0]
                    error = math.dist(row[field], point)
                    check(error < EPS, (frame, i, name, field, point, row[field], raw, final))
                    ends.append(error)
            result.append(dict(curve=control, input=angle(root["evaluated_basis"]),
                               final=angle(child["matrix"]), tail=child["tail"]))
        check(state(rigs, action) == before, ("playback query side effect", frame))
        rows.append(dict(frame=frame, source=result[0], target=result[1]))
    errors = dict(endpoint=max(ends), angle=max(rotations), channel=max(channels))
    check(max(errors.values()) < EPS and abs(rows[0]["target"]["final"] - rows[0]["target"]["curve"]) > 0.1,
          errors)
    return rows, errors


def measure(rigs, action, handles):
    scene = bpy.context.scene
    frame, sub = scene.frame_current, scene.frame_subframe
    fps = scene.render.fps / scene.render.fps_base
    check(abs(fps - 30000/1001) < EPS, fps)
    initial = state(rigs, action)
    bindings(rigs, action, handles)
    outputs, error = curves(rigs, action, handles)
    check(state(rigs, action) == initial, "curve inspection changed sample")
    rows, errors = playback(rigs, action, handles, outputs)
    errors["curve"] = error
    scene.frame_set(frame, subframe=sub)
    check(state(rigs, action) == initial, "return to original sample")
    return dict(fps=fps, slots=outputs, frames=rows, errors=errors, tolerance=EPS)


def scene_key():
    # 文件重开后不能复用会话 UID 或 RNA 对象，按场景、对象名、数据块和变换复核。
    c, d = bpy.context, bpy.data
    s = c.scene
    return (s.name, c.view_layer.name, c.mode, c.active_object.name, s.frame_current, s.frame_subframe,
            s.render.fps, s.render.fps_base, sorted(o.name for o in c.selected_objects),
            sorted((o.name, o.type, o.data.name if o.data else None, tuple(tuple(r) for r in o.matrix_world),
                    sorted(col.name for col in o.users_collection)) for o in d.objects),
            sorted((m.name, len(m.vertices), len(m.edges), len(m.polygons)) for m in d.meshes),
            sorted(a.name for a in d.actions), sorted(r.name for r in d.armatures))


def save(path):
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe save")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"}
          and path.samefile(bpy.data.filepath), "save failed")
    return digest(path)


def reopen(path, fingerprint, expected_scene):
    check(path.is_file() and digest(path) == fingerprint and bpy.ops.wm.open_mainfile.poll(), "unsafe reopen")
    status = bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath) and not bpy.data.is_dirty, "reopen failed")
    bpy.context.view_layer.update()
    check(scene_key() == expected_scene, ("reopened scene differs", scene_key(), expected_scene))


def create_sample(path):
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    rigs, action, handles = setup()
    scene.frame_set(4)
    audit = measure(rigs, action, handles)
    sample = state(rigs, action)
    names = [o.name for o in rigs]
    fingerprint = save(path)
    return audit, names, action.name, sample["slots"], sample["curves"], fingerprint, scene_key()


def remeasure(names, action_name, slots, curve_data):
    d = bpy.data
    rigs = [d.objects[name] for name in names]
    action = d.actions[action_name]
    check(all(o.type == "ARMATURE" and o.data.name == o.name + "_Rest" and o.library is None for o in rigs)
          and action.library is None and action.users == 2, "reloaded identities")
    handles = [o.animation_data.action_slot.handle for o in rigs]
    sample = state(rigs, action)
    check(sample["slots"] == slots and sample["curves"] == curve_data, "reloaded keys or handles changed")
    con, = rigs[1].pose.bones["Root"].constraints
    check(con.type == "COPY_ROTATION" and con.target == rigs[0] and con.subtarget == "Root"
          and con.owner_space == con.target_space == "POSE" and con.influence == 0.5, "reloaded constraint")
    return measure(rigs, action, handles)


def run(folder):
    from animation_guards import exercise_guards

    baseline, sample = folder / "baseline.blend", folder / "animation.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    fingerprint = save(baseline)
    dirty, before, original = bpy.data.is_dirty, snapshot(), scene_key()
    guards = exercise_guards(bt, bpy, check, success, failure)
    check(snapshot() == before and scene_key() == original, "guards restoration")
    audit, names, action_name, slots, curves_before, saved, scene = create_sample(sample)
    reopen(sample, saved, scene)
    repeated = remeasure(names, action_name, slots, curves_before)
    check(repeated == audit, "reloaded slots or evaluated poses differ")
    audit.update(reopened=True, reopen_errors=repeated["errors"], restored=True)
    # 仅重开本次写入的工厂副本，丢弃本台架的临时数据。
    check(sample.samefile(bpy.data.filepath) and digest(sample) == saved, "sample changed")
    reopen(baseline, fingerprint, original)
    check(not bpy.data.armatures and not bpy.data.actions and digest(baseline) == fingerprint,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: fingerprint, sample.name: saved}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_ANIMATION=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_rig as fixture
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt):
        run(destination(__file__))
