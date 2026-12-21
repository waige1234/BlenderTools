"""第四阶段第二批。双槽动作区间复制与移动，核对曲线、世界骨端、恢复和另存重开。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
SHORT_FRAMES = (1, 1.75, 2, 2.125, 2.25, 2.375, 2.5, 2.625, 2.75, 3, 3.25, 4, 4.25, 4.5, 4.75, 5, 6.75, 7)
LONG_FRAMES = (0.75, 1, 1.25, 4.25, 6.75, 7, 7.25, 9, 10.25, 10.5, 10.75, 12, 13.5, 15, 16.25, 16.5, 16.75)
# 每项独立列出写后键的位置、角度和插值，不用待测的区间规划器生成验收值。
CASES = {
    "half_open": ((1, 0, "LINEAR"), (2, 10, "CONSTANT"), (2.5, 20, "LINEAR"),
                  (4.25, 10, "CONSTANT"), (7, 65, "LINEAR")),
    "open_start": ((1, 0, "LINEAR"), (2, 10, "CONSTANT"), (2.5, 20, "LINEAR"),
                   (4.75, 20, "LINEAR"), (7, 65, "LINEAR")),
    "overlap": ((1, 0, "LINEAR"), (2.25, 10, "CONSTANT"), (2.75, 20, "LINEAR"), (7, 65, "LINEAR")),
    "reuse": ((1, 0, "LINEAR"), (2.5, 10, "CONSTANT"), (3, 20, "LINEAR"), (7, 65, "LINEAR")),
    "double": ((1, 30, "BEZIER"), (4, 60, "BEZIER"), (7, 30, "BEZIER"),
               (10.5, 30, "BEZIER"), (13.5, 60, "BEZIER"), (16.5, 30, "BEZIER")),
}
LOCATION = ((1, -3), (7, -2), (10.5, -3), (16.5, -2))


def expected(case, frame):
    source, target = animation.expected(frame)
    if case == "double":
        if frame > 10.5:
            source = animation.expected(frame-9.5)[0]
        elif frame > 7:
            # 过渡段两侧旋转值相同且手柄水平，平移从 -2 线性接到副本首键 -3。
            source = (math.radians(30), -2 - (frame-7)/3.5)
    elif case:
        keys = CASES[case]
        check(keys[0][0] <= frame <= keys[-1][0], "short sample outside span")
        value = keys[-1][1]
        for (start, left, mode), (end, right, _) in zip(keys, keys[1:]):
            if start <= frame < end:
                value = left if mode == "CONSTANT" else left + (right-left)*(frame-start)/(end-start)
                break
        target = (math.radians(value), 2)
    return source, target


def channels(rig):
    root = rig.pose.bones["Root"]
    return [dict(data_path=root.path_from_id(prop), array_index=i) for prop, i in
            (("rotation_euler", 2), ("location", 0))]


def key_rows(rigs, action, handles, case):
    i = 0 if case == "double" else 1
    selector = dict(action_uid=action.session_uid, slot_handle=handles[i])
    rotation, location = channels(rigs[i])
    page = success(bt.keyframes(**selector, **rotation))
    check(page["total"] == len(CASES[case]), page)
    for row, (frame, angle, mode) in zip(page["items"], CASES[case], strict=True):
        value = math.radians(angle)
        check(row["frame"] == frame and abs(row["value"] - value) < EPS and row["interpolation"] == mode, row)
        if mode == "BEZIER":
            check(row["handle_left_type"] == row["handle_right_type"] == "FREE"
                  and row["handle_left"] == [frame - 1, row["value"]]
                  and row["handle_right"] == [frame + 1, row["value"]], row)
    if case == "double":
        rows = success(bt.keyframes(**selector, **location))["items"]
        for row, (frame, x) in zip(rows, LOCATION, strict=True):
            check((row["frame"], row["value"], row["interpolation"]) == (frame, x, "LINEAR"), row)
    return [r["frame"] for r in page["items"]]


def signature(rigs, action):
    state = animation.state(rigs, action)
    return state["slots"], state["curves"]


def isolation(rigs, original, handles, case, untouched):
    index = 0 if case == "double" else 1
    copy = rigs[index].animation_data.action
    check(copy != original and rigs[1-index].animation_data.action == original and len(bpy.data.actions) == 2
          and original.users == copy.users == 1 and signature(rigs, original) == untouched, "source changed")
    slots, copied = signature(rigs, copy)
    check(slots == untouched[0] and len(copied) == len(untouched[1]), "slot or curve count")
    for old, new in zip(untouched[1], copied, strict=True):
        # 核对整个非目标槽和未编辑的 X 通道，包含所有键及其手柄。
        editable = old[2] == handles[index] and (case == "double" or old[4] == 2)
        check((old[:-1] == new[:-1] and old != new) if editable else old == new, (old, new))
    for i, obj in enumerate(rigs):
        action = copy if i == index else original
        ad = success(bt.animation(uid=obj.session_uid))
        owner, = success(bt.action_bindings(action_uid=action.session_uid))["items"]
        check(ad["action"]["uid"] == action.session_uid and ad["slot"]["handle"] == handles[i]
              and owner["owner"]["uid"] == obj.session_uid and owner["slot"]["handle"] == handles[i]
              and owner["kind"] == "ACTIVE", (ad, owner))
    return copy


def sample(rigs, handles, case, frames):
    scene = bpy.context.scene
    original = scene.frame_current, scene.frame_subframe
    curves = []
    for rig, handle in zip(rigs, handles, strict=True):
        action = rig.animation_data.action
        page = success(bt.fcurves(action_uid=action.session_uid, slot_handle=handle, frames=frames))
        curves.append({(r["data_path"], r["array_index"]): r["samples"] for r in page["items"]})
    rows, endpoint, angle, curve = [], 0, 0, 0
    for j, frame in enumerate(frames):
        scene.frame_set(int(frame), subframe=frame-int(frame))
        source, target = expected(case, frame)
        readings = []
        for i, (raw, x) in enumerate((source, target)):
            final = raw if i == 0 else (source[0]+raw)/2
            z, location = [curves[i][(c["data_path"], c["array_index"])][j] for c in channels(rigs[i])]
            check(z["frame"] == location["frame"] == frame, "wrong action frame")
            curve = max(curve, abs(z["value"]-raw), abs(location["value"]-x))
            page = success(bt.pose_bones(uid=rigs[i].session_uid, space="WORLD", limit=2,
                                        fields=["name", "head", "tail", "matrix", "evaluated_basis"]))
            root, child = page["items"]
            check(root["name"] == "Root" and child["name"] == "Child", page)
            measured = animation.angle(child["matrix"])
            angle = max(angle, abs(animation.angle(root["evaluated_basis"])-raw),
                        abs(animation.angle(root["matrix"])-final), abs(measured-final))
            lengths = animation.LENGTHS[i]
            for point, length in ((root["head"], 0), (root["tail"], lengths[0]),
                                  (child["head"], lengths[0]), (child["tail"], sum(lengths))):
                end = [x - length*math.sin(final), length*math.cos(final), 0]
                endpoint = max(endpoint, math.dist(point, end))
            readings.append(dict(raw=z["value"], angle=measured, tail=child["tail"]))
        check(max(endpoint, angle, curve) < EPS, (case, frame, readings, source, target, endpoint, angle, curve))
        rows.append(dict(frame=frame, source=readings[0], target=readings[1]))
    scene.frame_set(original[0], subframe=original[1])
    check((scene.frame_current, scene.frame_subframe) == original, "time rollback")
    return dict(rows=rows, errors=dict(endpoint=endpoint, angle=angle, curve=curve))


def compare(before, after, case):
    distances, follow, evidence = [], [], []
    focus = (7, 10.25, 10.5, 10.75, 13.5, 16.5) if case == "double" else (2, 2.25, 2.5, 2.75, 3, 4.25, 4.75)
    for a, b in zip(before["rows"], after["rows"], strict=True):
        check(a["frame"] == b["frame"], "sample frame mismatch")
        if case == "double":
            check(a["target"]["raw"] == b["target"]["raw"], "non-target slot changed")
            distances.append(math.dist(a["source"]["tail"], b["source"]["tail"]))
            follow.append(math.dist(a["target"]["tail"], b["target"]["tail"]))
        else:
            check(a["source"] == b["source"], "source rig moved")
            distances.append(math.dist(a["target"]["tail"], b["target"]["tail"]))
        if b["frame"] in focus:
            evidence.append(dict(frame=b["frame"], before=a["target"]["tail"], after=b["target"]["tail"],
                                 source=b["source"]["tail"], angle=b["target"]["angle"]))
    check(max(distances) > EPS and (not follow or max(follow) > EPS), (case, distances, follow))
    return dict(samples=evidence, errors=after["errors"], max_displacement=max(distances),
                max_follower_displacement=max(follow, default=0), frame_total=len(distances))


def receipt(result, request, case):
    # 当前 4.25 帧可与区间内的实际变形不同。检查凭据内的动作时间和世界空间读数。
    spec = request["args"]
    i = 0 if case == "double" else 1
    stop = spec["destination"] + spec["end"] - spec["start"]
    times = list(dict.fromkeys((4.25, spec["start"], spec["end"], spec["destination"], stop)))
    check(result["changed_count"] == sum(c["source_total"] for c in request["channels"])
          and result["source_action_uid"] == spec["action_uid"] and result["protected_verified"]
          and result["pose_changed"] == (case != "double"), result)
    for name, effect in (("before", None), ("after", case)):
        row = result[name]
        check(row["times"] == times and row["frame"] == 4.25 and row["bone_total"] == 2
              and row["bones_truncated"] == (spec["limit"] == 1), row)
        for c, item in zip(row["curves"], spec["channels"], strict=True):
            prop = 0 if item["array_index"] == 2 else 1
            want = [expected(effect, f)[i][prop] for f in times]
            check(all(c[k] == v for k, v in item.items()) and abs(c["channel"] - want[0]) < EPS
                  and all(abs(x-y) < EPS for x, y in zip(c["values"], want, strict=True)), c)
        source, target = expected(effect, 4.25)
        angle = source[0] if not i else (source[0] + target[0])/2
        x = (source, target)[i][1]
        for bone in row["bones"]:
            length = animation.LENGTHS[i][0] if bone["name"] == "Root" else sum(animation.LENGTHS[i])
            check(math.dist(bone["tail"], [x-length*math.sin(angle), length*math.cos(angle), 0]) < EPS, bone)


def save_copy(path):
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe save")
    origin = bpy.data.filepath
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True) == {"FINISHED"}
          and path.is_file() and bpy.data.filepath == origin, "save copy changed file identity")
    return digest(path)


def exercise(path):
    from BlenderTools import _changes
    from keyframe_guards import exercise_guards

    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    rigs, action, handles = animation.setup()
    scene.frame_set(4, subframe=0.25)

    def state():
        current = animation.state(rigs, action)
        current.pop("dirty")  # 写入和预演均可能改变文件脏标记。
        return current

    initial = state()
    untouched = signature(rigs, action)
    guards = exercise_guards(bt, bpy, check, success, failure, rigs, action, handles)
    check(state() == initial and not _changes._pending, "guard restoration")
    baseline = {frames: sample(rigs, handles, None, frames) for frames in (SHORT_FRAMES, LONG_FRAMES)}
    check(state() == initial, "sample baseline")

    def plan(destination, operation="COPY", double=False, **options):
        i = 0 if double else 1
        return success(bt.plan_keyframe_edit(uid=rigs[i].session_uid, action_uid=action.session_uid,
                                             slot_handle=handles[i], channels=channels(rigs[i])[:2 if double else 1],
                                             start=1 if double else 2, end=7 if double else 2.5,
                                             destination=destination, operation=operation, **options))

    blocked = {}
    for label, destination, reason, kind in (
        ("adjacent", 2.5, "KEY_CONFLICT", "EXACT"),
        ("near", 2.50005, "KEY_CONFLICT", "NEAR"),
        ("overlapping", 2.25, "COPY_OVERLAP", None),
        ("occupied", 6.75, "KEY_CONFLICT", "OCCUPIED"),
    ):
        request = plan(destination)
        check(not request["ready"] and request["status"] == "BLOCKED" and reason in request["blockers"], request)
        conflicts = request["channels"][0]["conflicts"]
        if kind:
            check(any(c["kind"] == kind for c in conflicts), request)
        failure(bt.model(plan=request, keep=True), "BLOCKED")
        check(state() == initial and not _changes._pending, "blocked edit side effects")
        blocked[label] = dict(blockers=request["blockers"], conflicts=conflicts)
    effects = {}
    for case, request, counts in (
        ("half_open", plan(4.25, include_end=False), [1]),
        ("open_start", plan(4.25, include_start=False), [1]),
        ("overlap", plan(2.25, "MOVE", limit=1), [2]),
        ("reuse", plan(2.5, "MOVE"), [2]),
        ("double", plan(10.5, double=True), [3, 2]),
    ):
        check(request["ready"] and request["status"] == "READY" and not request["blockers"]
              and [c["source_total"] for c in request["channels"]] == counts
              and request["channels"][0]["after_total"] == len(CASES[case]) and state() == initial, request)
        if case == "overlap":
            change = request["channels"][0]
            check(change["changes_truncated"] and len(change["changes"]) == 1, change)
        preview = success(bt.model(plan=request))
        receipt(preview, request, case)
        check(preview["restored"] and not preview["recovery"] and state() == initial and not _changes._pending,
              "preview leaked action or binding")
        kept = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
        receipt(kept, request, case)
        edited = isolation(rigs, action, handles, case, untouched)
        token = kept["recovery"]
        check(token and not kept["restored"] and kept["copy_action_uid"] == edited.session_uid, kept)
        actual = key_rows(rigs, edited, handles, case)
        frames = LONG_FRAMES if case == "double" else SHORT_FRAMES
        readings = sample(rigs, handles, case, frames)
        effects[case] = dict(compare(baseline[frames], readings, case), keys=actual,
                             source_counts=counts, relation=request["channels"][0]["relation"],
                             pose_changed_at_current_frame=kept["pose_changed"])
        if case == "double":
            check(request["channels"][1]["after_total"] == len(LOCATION), request)
            saved = save_copy(path)
            reload_data = (saved, animation.scene_key(), [o.name for o in rigs], action.name, edited.name,
                           handles, untouched, signature(rigs, edited), readings)
        restored = success(bt.restore_model(token=token))
        check(restored["restored"] and restored["baseline"] == kept["before"]
              and not _changes._pending and state() == initial, ("restore", case))
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        check(sample(rigs, handles, None, frames) == baseline[frames] and state() == initial,
              ("pose restoration", case))
    audit = dict(effects=effects, blocked=blocked, tolerance=EPS, restored=True, preview=True,
                 fps=scene.render.fps / scene.render.fps_base, frame=scene.frame_current, subframe=scene.frame_subframe)
    return audit, guards, reload_data


def remeasure(path, fingerprint, scene, names, original_name, copy_name, handles, untouched, copied, readings):
    animation.reopen(path, fingerprint, scene)
    # 重开后按文件内语义重新定位，不从上一会话复用任何 RNA、UID 或恢复凭据。
    rigs = [bpy.data.objects[name] for name in names]
    check(all(o.type == "ARMATURE" and o.data.name == o.name + "_Rest" and not o.library for o in rigs),
          "reopened rig identity")
    original = bpy.data.actions[original_name]
    edited = isolation(rigs, original, handles, "double", untouched)
    check(edited.name == copy_name and signature(rigs, edited) == copied and not edited.library,
          "reopened copy or handles changed")
    key_rows(rigs, edited, handles, "double")
    repeated = sample(rigs, handles, "double", LONG_FRAMES)
    check(repeated == readings, "reloaded world samples differ")
    return repeated["errors"]


def run(folder):
    baseline, edited = folder / "baseline.blend", folder / "edited.blend"
    check(bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions, "factory only")
    original = animation.save(baseline)
    dirty, factory = bpy.data.is_dirty, animation.scene_key()
    audit, guards, reload_data = exercise(edited)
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
    print("BT_KEYFRAME_EDIT=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_rig as fixture
    import blender_animation as animation
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(animation, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt,
                           fixture=fixture, digest=digest, snapshot=snapshot):
        run(destination(__file__))
