"""第四阶段第三批。独立双轨线性样本，检查时间映射、逐层贡献、约束跟随和可恢复条带编辑。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
BASE = dict(scale=1, repeat=1, use_reverse=False, mute=False, influence=1)
COMBINED = dict(scale=2, repeat=2, use_reverse=True, influence=0.5)
CURRENT = 15.25
FRAMES = sorted({*range(11, 32), 13.75, 14.25, CURRENT, 17.75, 18.25, 21.75, 22.25, 29.75, 30.25})


def setup():
    from animation_guards import _curve

    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    long_id = fixture.build("BT_Long", (3, 2))[1][0]
    follow, _ = fixture.build("BT_Follower", (2, 1))
    rig = next(o for o in bpy.context.view_layer.objects if o.session_uid == long_id)
    control = fixture.link("BT_Control", follow.data)
    path = rig.pose.bones["Root"].path_from_id("location")
    action = bpy.data.actions.new("BT_NLA")
    first = _curve(action, "OBJECT", "Base", path, 5, start=1)
    second = _curve(action, "OBJECT", "Ramp", path, 4)
    check(first != second, "independent slots")

    def clip(track, name, start, slot, scale):
        track.name = name
        item = track.strips.new(name, start, action)
        item.action_slot = action.slots[slot]
        item.extrapolation = "NOTHING"
        item.action_frame_end, item.action_frame_start = 5, 1
        item.frame_start, item.frame_end = start, start + 4
        item.scale = scale
        check(item.frame_start == start and item.frame_end == start + 4*scale, "strip span")
        return item

    tracks = rig.animation_data_create().nla_tracks
    bottom = tracks.new()
    clip(bottom, "Base", 10, 0, 8).blend_type = "REPLACE"
    add = clip(tracks.new(prev=bottom), "Ramp", 14, 1, 1)
    add.blend_type = "ADD"
    add.influence = 1
    add.use_animated_influence = True
    influence, = add.fcurves
    key, = influence.keyframe_points
    check(influence.data_path == "influence", "unexpected control")
    key.co.y, key.interpolation = 1, "CONSTANT"
    influence.extrapolation = "CONSTANT"
    influence.update()
    clip(control.animation_data_create().nla_tracks.new(), "Control", 10, 1, 8).blend_type = "REPLACE"
    con = follow.pose.bones["Root"].constraints.new("COPY_LOCATION")
    con.target, con.subtarget = rig, "Root"
    con.owner_space = con.target_space = "POSE"
    con.influence = 0.5
    scene.frame_set(15, subframe=0.25)
    check(add.influence == influence.keyframe_points[0].co.y == 1, "initial influence")
    return (rig, follow, control), action


def mapping(frame, config):
    # 叠加条带从 14 开始，动作 1..5，线性位移 0..4。内部整周期从下一轮起点开始。
    duration = 4 * config["scale"]
    end = 14 + duration * config["repeat"]
    if not 14 <= frame <= end:
        return None, None
    cycle = min(math.floor((frame - 14)/duration), math.ceil(config["repeat"]) - 1)
    local = (frame - 14)/config["scale"] - 4*cycle
    return (5 - local if config["use_reverse"] else 1 + local), cycle


def expected(frame, config):
    # 底轨在 10..42 提供 1..5。共享对照对象在同一时间段读取 0..4，完全不依赖叠加条带。
    base = 1 + (frame - 10)/8
    local, _ = mapping(frame, config)
    weight = 0 if config["mute"] or local is None else config["influence"]
    location = base + weight * (local - 1) if weight else base
    return location, location/2, base - 1


def protected(rigs, action):
    rig, follow, control = rigs
    check(rig.data != follow.data == control.data and follow.data.users == 2
          and not control.pose.bones["Root"].constraints,
          "shared control changed")
    con, = follow.pose.bones["Root"].constraints
    check(con.type == "COPY_LOCATION" and con.target == rig and con.subtarget == "Root"
          and con.owner_space == con.target_space == "POSE" and con.influence == 0.5, "follower binding")
    check(len(rig.animation_data.nla_tracks) == 2 and len(control.animation_data.nla_tracks) == 1
          and not rig.animation_data.action and not control.animation_data.action, "unexpected animation")
    for obj, slot in ((rig, 0), (control, 1)):
        strip, = obj.animation_data.nla_tracks[0].strips
        check(strip.action == action and strip.action_slot == action.slots[slot] and strip.scale == 8
              and strip.repeat == 1 and strip.extrapolation == "NOTHING" and strip.blend_type == "REPLACE"
              and strip.frame_start == 10 and strip.frame_end == 42 and not strip.mute, "base track changed")
    info, = success(bt.actions(uid=action.session_uid))["items"]
    check(info["owner_total"] == 2 and info["binding_total"] == 3 and info["curve_total"] == 2, info)
    return ([(s.identifier, s.handle, s.target_id_type) for s in action.slots],
            [(b.slot_handle, c.data_path, c.array_index, c.extrapolation,
              [(tuple(k.co), k.interpolation, tuple(k.handle_left), tuple(k.handle_right))
               for k in c.keyframe_points]) for b in action.layers[0].strips[0].channelbags for c in b.fcurves])


def selected(row, config):
    check(all(row[k] == value for k, value in config.items()) and row["frame_start"] == 14
          and row["frame_end"] == 14 + 4*config["scale"]*config["repeat"], (row, config))


def strip_state(rig, action, config):
    item, = rig.animation_data.nla_tracks[1].strips
    key, = item.fcurves[0].keyframe_points
    check(item.action == action and item.action_slot == action.slots[1] and item.extrapolation == "NOTHING"
          and item.blend_type == "ADD" and item.use_animated_influence and key.co.y == config["influence"]
          and key.interpolation == "CONSTANT", "overlay identity or control key")
    row, = success(bt.nla_strips(uid=rig.session_uid, track_index=1))["items"]
    selected(row, config)
    return row, tuple(key.co), tuple(key.handle_left), tuple(key.handle_right)


def time_check(selector, config):
    rows = success(bt.nla_time(**selector, frames=FRAMES))["items"]
    for f, row in zip(FRAMES, rows, strict=True):
        local, cycle = mapping(f, config)
        check(row["scene_frame"] == f and row["action_frame"] == local and row["cycle"] == cycle, (config, f, row))
    # 3 是动作正中；重复时反查有两个解。额外核准两个端点，不能把内部边界算两次。
    for local in (1, 3, 5):
        times = [f for f in FRAMES if mapping(f, config)[0] == local]
        result = success(bt.nla_time(**selector, action_frame=local, limit=1))["inverse"]
        check(result["total"] == len(times) and result["items"] == times[:1], (config, local, times, result))
        if len(times) > 1:
            rest = success(bt.nla_time(**selector, action_frame=local, offset=1))["inverse"]
            check(rest["items"] == times[1:], rest)
    return [r["scene_frame"] for r in rows if r["action_frame"] == 3]


def contributions(rig, config):
    args = dict(uid=rig.session_uid, data_path=rig.pose.bones["Root"].path_from_id("location"), array_index=0)
    page = success(bt.nla_contributions(**args, frames=FRAMES))
    check(page["current_frame"] == CURRENT and abs(page["actual"] - expected(CURRENT, config)[0]) < EPS, page)
    for f, row in zip(FRAMES, page["items"], strict=True):
        local, _ = mapping(f, config)
        base = 1 + (f - 10)/8
        value = expected(f, config)[0]
        layers = [(base, 1, base, 0, base)]
        if local is not None and not config["mute"] and config["influence"]:
            layers.append((local, config["influence"], local-1, base, value))
        check(row["scene_frame"] == f and row["supported"] and not row["reasons"]
              and abs(row["predicted"] - value) < EPS and row["layer_total"] == len(layers), row)
        for i, (item, ref) in enumerate(zip(row["layers"], layers, strict=True)):
            fields = ("action_frame", "weight", "value", "before", "after")
            check(item["track_index"] == i and item["strip_index"] == 0
                  and all(abs(item[k] - v) < EPS for k, v in zip(fields, ref, strict=True))
                  and abs(item["delta"] - (ref[-1] - ref[-2])) < EPS, (f, item, ref))
    limited = success(bt.nla_contributions(**args, frames=[CURRENT], limit=1))["items"][0]
    check(len(limited["layers"]) == 1 and abs(limited["predicted"] - page["actual"]) < EPS, limited)
    return [row["predicted"] for row in page["items"]]


def sample(rigs, action, config, untouched):
    rig = rigs[0]
    scene = bpy.context.scene
    check(scene.frame_current == 15 and scene.frame_subframe == 0.25, "sample time")
    before = snapshot(), bpy.data.is_dirty
    strip = strip_state(rig, action, config)
    inverse = time_check(dict(uid=rig.session_uid, track_index=1, strip_index=0), config)
    predicted = contributions(rig, config)
    check((snapshot(), bpy.data.is_dirty) == before and strip_state(rig, action, config) == strip,
          "query changed time, scene or strip")
    errors = dict(prediction=0, endpoint=0, follower=0, control=0)
    samples = []
    for f, value in zip(FRAMES, predicted, strict=True):
        # 只有台架显式切换场景帧。分别读取两套骨架及共享槽对照的实际结果。
        scene.frame_set(int(f), subframe=f-int(f))
        measured = []
        for obj, x, lengths, key in zip(rigs, expected(f, config), ((3, 5), (2, 3), (2, 3)),
                                        ("endpoint", "follower", "control"), strict=True):
            page = success(bt.pose_bones(uid=obj.session_uid, space="WORLD", limit=2,
                                        fields=["name", "head", "tail"]))
            root, child = page["items"]
            check(root["name"] == "Root" and child["name"] == "Child", page)
            for point, y in ((root["head"], 0), (root["tail"], lengths[0]),
                             (child["head"], lengths[0]), (child["tail"], lengths[1])):
                errors[key] = max(errors[key], math.dist(point, [x, y, 0]))
            measured.append(child["tail"][0])
        errors["prediction"] = max(errors["prediction"], abs(measured[0] - value))
        check(max(errors.values()) < EPS, (config, f, expected(f, config), measured, errors))
        samples.append(measured)
    scene.frame_set(15, subframe=0.25)
    check(snapshot() == before[0] and strip_state(rig, action, config) == strip
          and protected(rigs, action) == untouched, "playback changed sample")
    return dict(samples=samples, errors=errors, inverse=inverse)


def receipt(result, start, end):
    for side, config in (("before", start), ("after", end)):
        row = result[side]
        selected(row["selected"], config)
        root, child = row["bones"]
        x = expected(CURRENT, config)[0]
        check(root["name"] == "Root" and child["name"] == "Child"
              and math.dist(root["tail"], [x, 3, 0]) < EPS and math.dist(child["tail"], [x, 5, 0]) < EPS, row)
    check(result["pose_changed"] == (expected(CURRENT, start) != expected(CURRENT, end)), result)


def save_copy(path):
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe save")
    origin = bpy.data.filepath
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True) == {"FINISHED"}
          and path.is_file() and bpy.data.filepath == origin, "save copy changed file identity")
    return digest(path)


def summary(sampled, first):
    # 每行只报告选定帧及三个骨端的世界 X，全部 XYZ 和帧参与误差统计。
    focus = (13.75, 14, CURRENT, 18, 18.25, 20, 22, 30, 30.25)
    rows = [[f, *r] for f, r in zip(FRAMES, sampled["samples"], strict=True) if f in focus]
    changes = [abs(a[0]-b[0]) for a, b in zip(sampled["samples"], first["samples"], strict=True)]
    return dict(world_x=rows, max_displacement=max(changes), errors=sampled["errors"], inverse=sampled["inverse"])


def exercise(path):
    from BlenderTools import _changes

    rigs, action = setup()
    rig = rigs[0]
    untouched = protected(rigs, action)
    initial = sample(rigs, action, BASE, untouched)
    before = snapshot(), strip_state(rig, action, BASE)

    def plan(changes):
        request = success(bt.plan_nla_edit(uid=rig.session_uid, track_index=1, strip_index=0,
                                           action_uid=action.session_uid, slot_handle=action.slots[1].handle,
                                           **changes))
        check(request["ready"] and request["status"] == "READY" and not request["blockers"], request)
        return request

    def keep(request, start, end):
        result = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
        receipt(result, start, end)
        check(result["recovery"] and not result["restored"], "missing recovery")
        return result, sample(rigs, action, end, untouched)

    def restore(result):
        token = result["recovery"]
        restored = success(bt.restore_model(token=token))
        check(restored["restored"] and restored["baseline"] == result["before"], "recovery mismatch")
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")

    effects = {}
    for name, changes in (
        ("scale", dict(scale=2)), ("repeat", dict(repeat=2)), ("fractional", dict(repeat=1.5)),
        ("reverse", dict(use_reverse=True)), ("mute", dict(mute=True)), ("zero", dict(influence=0)),
        ("half", dict(influence=0.5)), ("combined", COMBINED),
    ):
        end = dict(BASE, **changes)
        request = plan(changes)
        check((snapshot(), strip_state(rig, action, BASE)) == before, "preflight changed sample")
        preview = success(bt.model(plan=request))
        receipt(preview, BASE, end)
        check(preview["restored"] and not preview["recovery"] and not _changes._pending
              and (snapshot(), strip_state(rig, action, BASE)) == before, "preview restoration")
        kept, readings = keep(request, BASE, end)
        effects[name] = summary(readings, initial)
        check(effects[name]["max_displacement"] > EPS, (name, readings))
        if name == "half":
            nested, full = keep(plan(dict(influence=1)), end, BASE)
            check(full == initial, "restored influence differs from original")
            effects["full"] = summary(full, readings)
            failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
            restore(nested)
            check(sample(rigs, action, end, untouched) == readings, "nested recovery")
        if name == "combined":
            saved = save_copy(path)
            reload_data = (saved, animation.scene_key(), [o.name for o in rigs], action.name, untouched, readings)
        restore(kept)
        check(not _changes._pending and (snapshot(), strip_state(rig, action, BASE)) == before
              and sample(rigs, action, BASE, untouched) == initial, ("baseline recovery", name))
    return dict(frame_total=len(FRAMES), current=CURRENT, initial=summary(initial, initial), effects=effects,
                preview=True, restored=True, tolerance=EPS), reload_data


def remeasure(path, fingerprint, scene, names, action_name, untouched, expected_readings):
    animation.reopen(path, fingerprint, scene)
    rigs = [bpy.data.objects[name] for name in names]
    action = bpy.data.actions[action_name]
    check(all(o.type == "ARMATURE" and not o.library for o in rigs) and not action.library, "reopen identity")
    measured = sample(rigs, action, dict(BASE, **COMBINED), untouched)
    check(measured == expected_readings, "reloaded NLA effects differ")
    return measured["errors"]


def run(folder):
    from nla_guards import exercise_guards

    baseline, edited = folder / "baseline.blend", folder / "nla.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    original = animation.save(baseline)
    dirty, factory, before = bpy.data.is_dirty, animation.scene_key(), snapshot()
    guards = exercise_guards(bt, bpy, check, success, failure)
    check(snapshot() == before and animation.scene_key() == factory, "guard restoration")
    audit, reload_data = exercise(edited)
    check(baseline.samefile(bpy.data.filepath) and digest(baseline) == original, "factory file changed")
    audit["reopen_errors"] = remeasure(edited, *reload_data)
    audit["reopened"] = True
    check(edited.samefile(bpy.data.filepath) and digest(edited) == reload_data[0], "edited file changed")
    animation.reopen(baseline, original, factory)
    check(not bpy.data.armatures and not bpy.data.actions and digest(baseline) == original, "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={baseline.name: original, edited.name: reload_data[0]}, dirty_before=dirty,
                  dirty_after=bpy.data.is_dirty, audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_NLA_EDIT=" + encoded, flush=True)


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
