"""第三阶段第五批。仅在独立工厂文件验证局部姿势写入、骨端和线性蒙皮。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


EPS = 2e-5
SPACES = ("LOCAL", "PARENT", "LOCAL_WITH_PARENT", "POSE", "WORLD")
BASE = ((0, 0, 0), (0, 2, 0), (0, 3, 0), (1, 3, 0), (2, 1, 0))
WEIGHTS = [{"Root": 1}, {"Child": 1}, {"Child": 1}, {"Root": 0.25, "Child": 0.75}, {}]
EDIT = dict(rotation=[0, 0, 0], scale=[1, 1.5, 1])


def setup():
    rig, _ = fixture.build("BT_Pose", (2, 1))
    rig.data.bones["Root"].use_deform = True
    other = fixture.link("BT_PoseControl", rig.data)
    root, child = rig.pose.bones["Root"], rig.pose.bones["Child"]
    root.rotation_mode = child.rotation_mode = "XYZ"
    root.location.x = 1
    root.lock_location = (True, False, False)
    root.rotation_euler.z = math.pi / 2
    child.rotation_euler.z = -math.pi / 6
    child.lock_rotation = (True, False, False)
    child.lock_scale = (False, False, True)

    mesh = bpy.data.meshes.new("BT_PoseMesh")
    mesh.from_pydata(BASE, [], [(0, 1, 4), (1, 2, 3, 4)])
    mesh.update()
    skin = fixture.link("BT_PoseSkin", mesh)
    for name in ("Root", "Child"):
        group = skin.vertex_groups.new(name=name)
        for i, row in enumerate(WEIGHTS):
            if name in row:
                group.add([i], row[name], "REPLACE")
    mod = skin.modifiers.new("Bind", "ARMATURE")
    mod.object = rig
    mod.use_vertex_groups = True
    mod.use_bone_envelopes = mod.use_deform_preserve_volume = False
    peer = fixture.link("BT_PoseUnbound", mesh)
    for obj in (rig, skin, peer):
        obj.location = (5, 3, 1)
        obj.rotation_euler.z = math.pi / 2
        obj.scale = (2, 2, 2)
    bpy.context.view_layer.update()
    return rig, other, skin, peer


def world(x, y, z):
    return [5 - 2*y, 3 + 2*x, 1 + 2*z]


def expected_points(angle, stretch, lift):
    # 父骨先平移与转向，子骨绕静止关节 (0,2,0) 伸缩、旋转，按线性权重混合。
    rad = math.radians(angle)
    co, si = math.cos(rad), math.sin(rad)
    points = []
    for (x, y, z), row in zip(BASE, WEIGHTS, strict=True):
        if not row:
            points.append(world(x, y, z))
            continue
        a, b = row.get("Root", 0), row.get("Child", 0)
        dy = (y - 2) * stretch
        points.append(world(a * (1-y) + b * (-1 + co*x - si*dy), a*x + b * (si*x + co*dy), z + lift))
    return points


def errors(spaces, points, angle, stretch, lift):
    check(set(spaces) == set(SPACES), spaces)
    matrix_error = end_error = angle_error = 0
    for space, row in spaces.items():
        want = fixture.expected(space, angle)
        for axis in want[:3]:
            axis[1] *= stretch
        if space in {"POSE", "LOCAL_WITH_PARENT", "WORLD"}:
            want[2][3] += lift * (2 if space == "WORLD" else 1)
        head = [r[3] for r in want[:3]]
        tail = [r[3] + r[1] for r in want[:3]]
        mat = row["matrix"]
        diff = math.atan2(mat[1][0], mat[0][0]) - math.atan2(want[1][0], want[0][0])
        angle_error = max(angle_error, abs(math.remainder(diff, 2 * math.pi)))
        end_error = max(end_error, math.dist(row["head"], head), math.dist(row["tail"], tail))
        matrix_error = max(matrix_error, max(abs(x-y) for a, b in zip(mat, want, strict=True)
                                             for x, y in zip(a, b, strict=True)))
    expected = expected_points(angle, stretch, lift)
    vertex_error = max(math.dist(p, q) for p, q in zip(points, expected, strict=True))
    tip_error = math.dist(points[2], spaces["WORLD"]["tail"])
    result = dict(matrix=matrix_error, end=end_error, angle=angle_error, vertex=vertex_error, tip=tip_error)
    check(max(result.values()) < EPS, (result, spaces, points, expected))
    return result


def sample(rig, other, skin, peer, angle=60, stretch=1, lift=0):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    points = _points(check, skin, graph)
    control = _points(check, peer, graph)
    check(rig.data == other.data and rig.data.users == 2 and skin.data == peer.data and skin.data.users == 2
          and not peer.modifiers and skin.modifiers["Bind"].object == rig and weights(skin) == WEIGHTS
          and tuple(tuple(v.co) for v in skin.data.vertices) == BASE, "raw data changed")
    check(all(math.dist(p, world(*q)) < EPS for p, q in zip(control, BASE, strict=True))
          and fixture.pose(other.session_uid, "WORLD")["tail"] == [0, 3, 0], "shared control moved")
    root, child = rig.pose.bones["Root"], rig.pose.bones["Child"]
    check(tuple(root.location) == (1, 0, lift) and tuple(child.location) == (0, 0, 0)
          and root.rotation_mode == child.rotation_mode == "XYZ" and tuple(root.scale) == (1, 1, 1)
          and math.dist(root.rotation_euler, (0, 0, math.pi/2)) < EPS
          and math.dist(child.rotation_euler, (0, 0, math.radians(angle - 90))) < EPS
          and tuple(child.scale) == (1, stretch, 1) and tuple(root.lock_location) == (True, False, False)
          and tuple(child.lock_rotation) == (True, False, False) and tuple(child.lock_scale) == (False, False, True),
          "raw channels or locks changed")
    spaces = {s: fixture.pose(rig.session_uid, s) for s in SPACES}
    check(math.dist(fixture.pose(rig.session_uid, "WORLD", "Root")["tail"], spaces["WORLD"]["head"]) < EPS,
          "disconnected joint")
    return dict(scene=snapshot(), points=points, spaces=spaces, control=control,
                errors=errors(spaces, points, angle, stretch, lift))


def receipt(result, skin, initial, edited):
    check(result["changed_count"] == 2 and result["geometry_changed"] and result["pose_changed"], result)
    for side, state in zip(("before", "after"), (initial, edited), strict=True):
        row = result[side]
        mesh, = row["skins"]
        check(row["skin_total"] == 1 and mesh["uid"] == skin.session_uid
              and mesh["data_uid"] == skin.data.session_uid
              and not mesh["samples_truncated"] and not row["skins_truncated"]
              and [i["vertex"] for i in mesh["world_samples"]] == list(range(len(BASE))), row)
        for space, reading in state["spaces"].items():
            check(all(row["spaces"][space][k] == reading[k] for k in ("head", "tail", "matrix")), row)
        check(all(math.dist(v["world"], p) < EPS for v, p in zip(mesh["world_samples"], state["points"], strict=True)),
              mesh)
    check(result["before"]["skins"][0]["geometry_id"] != result["after"]["skins"][0]["geometry_id"], result)


def faults(plan):
    from BlenderTools import _pose_edit

    write = _pose_edit._write
    calls = []

    def interrupt(p, change):
        write(p, change)
        calls.append(change)
        if len(calls) == 2:
            raise RuntimeError("interrupted after second assignment")

    with patch.object(_pose_edit, "_write", side_effect=interrupt):
        failed = bt.model(plan=plan, keep=True)
    failure(failed, "CHANGE_FAILED")
    check(len(calls) >= 2 and failed["error"]["details"]["restored"], failed)


def restore(result):
    token = result["recovery"]
    restored = success(bt.restore_model(token=token))
    check(restored["restored"] and restored["baseline"] == result["before"], "baseline mismatch")
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")


def binding_guards(rig, skin, plan, block):
    def identity(mod):
        return mod.persistent_uid, mod.as_pointer(), mod.name, mod.type

    layer = bpy.context.view_layer
    mods = skin.modifiers
    bind = identity(mods["Bind"])
    check(len(mods) == 1 and mods.active == mods["Bind"], "modifier baseline")
    extra = identity(mods.new("BT_Extra", "SMOOTH"))
    layer.update()
    try:
        block("MODIFIER_STACK", plan(**EDIT))
    finally:
        check([identity(m) for m in mods] == [bind, extra], "temporary modifier conflict")
        mods.remove(mods[1])
        if mods.active != mods["Bind"]:
            mods.active = mods["Bind"]
        layer.update()
    for target, prop, before, after, reason in (
        (rig.data, "pose_position", "POSE", "REST", "ARMATURE_STATE"),
        (mods["Bind"], "use_deform_preserve_volume", False, True, "UNSUPPORTED_BINDING"),
    ):
        check(getattr(target, prop) == before, ("unexpected binding", prop))
        setattr(target, prop, after)
        layer.update()
        try:
            block(reason, plan(**EDIT))
        finally:
            check(identity(mods["Bind"]) == bind and getattr(target, prop) == after, ("binding conflict", prop))
            setattr(target, prop, before)
            layer.update()


def conflicts(token, rig, skin, read, edited):
    rig.pose.bones["Child"].scale.y = 1.25
    external = read(90, 1.25)
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(read(90, 1.25) == external, "external scale overwritten")
    rig.pose.bones["Child"].scale.y = 1.5
    check(read(90, 1.5) == edited, "scale cleanup")

    # 第零点仅绑定父骨。改它的单一正权重不会改变归一化后的几何。
    def weight(before, after):
        vertex = skin.data.vertices[0]
        item, = vertex.groups
        check(item.group == skin.vertex_groups["Root"].index and item.weight == before, "weight conflict")
        item.weight = after
        skin.data.update()
        skin.update_tag(refresh={"DATA"})
        bpy.context.view_layer.update()

    weight(1, 0.5)
    try:
        check(weights(skin) == [{"Root": 0.5}] + WEIGHTS[1:]
              and _points(check, skin, bpy.context.evaluated_depsgraph_get()) == edited["points"],
              "unexpected weight effect")
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    finally:
        weight(0.5, 1)
    check(read(90, 1.5) == edited, "weight cleanup")

    scene = bpy.context.scene
    frame, sub = scene.frame_current, scene.frame_subframe
    scene.frame_set(frame + 1, subframe=sub)
    try:
        external = read(90, 1.5)
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(read(90, 1.5) == external, "external frame overwritten")
    finally:
        check((scene.frame_current, scene.frame_subframe) == (frame + 1, sub), "frame conflict")
        scene.frame_set(frame, subframe=sub)
    check(read(90, 1.5) == edited, "frame cleanup")


def exercise(rig, other, skin, peer):
    def plan(bone="Child", limit=10, **channels):
        return success(bt.plan_pose_edit(uid=rig.session_uid, bone=bone, limit=limit, **channels))

    def read(*args):
        return sample(rig, other, skin, peer, *args)

    initial = read()
    dirty = bpy.data.is_dirty
    blockers = {}

    def block(reason, request):
        check(request["status"] == "BLOCKED" and not request["ready"] and reason in request["blockers"], request)
        failure(bt.model(plan=request, keep=True), "POSE_BLOCKED")
        blockers[reason] = request["blockers"]

    block("LOCKED_LOCATION", plan("Root", location=[0, 0, 0]))
    block("LOCKED_ROTATION", plan(rotation=[1, 0, 0], scale=EDIT["scale"]))
    block("LOCKED_SCALE", plan(rotation=EDIT["rotation"], scale=[1, 1, 2]))
    block("CONNECTED_LOCATION", plan(location=[0, 0, 1]))
    noop = plan(rotation=[0, 0, -math.pi/6])
    check(noop["status"] == "NO_CHANGE" and not noop["ready"], noop)
    failure(bt.model(plan=noop), "NO_CHANGE")
    check(read() == initial and dirty == bpy.data.is_dirty, "preflight side effects")
    binding_guards(rig, skin, plan, block)
    check(read() == initial, "binding guard cleanup")
    request = plan(**EDIT)
    check(request["status"] == "READY" and request["ready"] and request["changed_count"] == 2
          and request["skin_total"] == 1 and request["skin_uids"] == [skin.session_uid] and read() == initial,
          request)
    rig.pose.bones["Child"].lock_rotation = (True, False, True)
    bpy.context.view_layer.update()
    failure(bt.model(plan=request), "STALE_PLAN")
    rig.pose.bones["Child"].lock_rotation = (True, False, False)
    bpy.context.view_layer.update()
    check(read() == initial, "stale plan applied")
    preview = success(bt.model(plan=request))
    check(preview["restored"] and not preview["recovery"] and read() == initial, "preview restoration")
    # 第一个点只受父骨影响。实际移动的两个点均不在回传样例中。
    limited = success(bt.model(plan=plan(limit=1, **EDIT)))
    check(limited["geometry_changed"] and limited["restored"] and read() == initial, "limited preview")
    for side in ("before", "after"):
        mesh, = limited[side]["skins"]
        point, = mesh["world_samples"]
        check(mesh["samples_truncated"] and point["vertex"] == 0
              and math.dist(point["world"], initial["points"][0]) < EPS
              and mesh["geometry_id"] == preview[side]["skins"][0]["geometry_id"], mesh)
    faults(request)
    check(read() == initial, "partial assignment leaked")
    kept = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
    edited = read(90, 1.5)
    check(kept["recovery"] and not kept["restored"] and plan(**EDIT)["status"] == "NO_CHANGE"
          and edited["scene"] == initial["scene"] and edited["control"] == initial["control"], "keep effects")
    receipt(preview, skin, initial, edited)
    receipt(kept, skin, initial, edited)
    from BlenderTools import _pose_edit

    assign = _pose_edit._assign

    def interrupt(p, prop, source, target):
        assign(p, prop, source, target)
        if prop == "rotation_euler" and target[2] < 0:
            raise RuntimeError("interrupted during explicit restoration")

    with patch.object(_pose_edit, "_assign", side_effect=interrupt):
        failed = bt.restore_model(token=kept["recovery"])
    failure(failed, "RESTORE_FAILED")
    check(failed["error"]["details"]["preserved"] and read(90, 1.5) == edited, "restore interruption")
    moved = [i for i, (p, q) in enumerate(zip(initial["points"], edited["points"], strict=True))
             if math.dist(p, q) > EPS]
    check(moved == [2, 3], moved)
    conflicts(kept["recovery"], rig, skin, read, edited)
    hook = peer.modifiers.new("BT_BoneHook", "HOOK")
    hook.object, hook.subtarget = rig, "Child"
    identity = hook.persistent_uid, hook.as_pointer()
    bpy.context.view_layer.update()
    try:
        block("EXTERNAL_MODIFIER", plan(scale=[1, 1, 1]))
        failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    finally:
        current, = peer.modifiers
        check(current.type == "HOOK" and (current.persistent_uid, current.as_pointer()) == identity
              and current.object == rig and current.subtarget == "Child", "hook cleanup conflict")
        peer.modifiers.remove(current)
        bpy.context.view_layer.update()
    check(read(90, 1.5) == edited, "hook cleanup")
    nested = success(bt.model(plan=plan("Root", location=[1, 0, 1]), keep=True))
    lifted = read(90, 1.5, 1)
    check(nested["changed_count"] == 1 and nested["pose_changed"] and nested["geometry_changed"]
          and lifted["scene"] == initial["scene"], nested)
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    check(read(90, 1.5, 1) == lifted, "out-of-order restore changed scene")
    repeated = success(bt.model(plan=plan("Root", location=[1, 0, 0]), keep=True))
    check(read(90, 1.5) == edited, "repeated values")
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    check(read(90, 1.5) == edited, "out-of-order restore at equal pose")
    restore(repeated)
    check(read(90, 1.5, 1) == lifted, "repeated pose restore")
    restore(nested)
    check(read(90, 1.5) == edited, "nested restore")
    restore(kept)
    check(read() == initial, "final restore")

    def summary(state):
        return dict(spaces={s: dict(head=r["head"], tail=r["tail"]) for s, r in state["spaces"].items()},
                    points=state["points"], errors=state["errors"])

    return dict(before=summary(initial), after=summary(edited), lifted=summary(lifted), moved=moved,
                tolerance=EPS, blockers=blockers, restored=True, preview=True, limited_preview=True,
                fault_recovered=True,
                restore_fault_preserved=True,
                conflicts=["external_scale", "external_weight", "external_frame", "external_hook",
                           "restore_order", "repeated_values"],
                shared_controls=True)


def run(folder):
    from BlenderTools import _changes
    from pose_guards import exercise_guards

    path = folder / "baseline.blend"
    c, d = bpy.context, bpy.data
    check(c.mode == "OBJECT" and not d.armatures and not d.actions and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "factory only")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"} and path.samefile(d.filepath),
          "save failed")
    fingerprint, dirty, before = digest(path), d.is_dirty, snapshot()
    guards = exercise_guards(bt, bpy, check, success, failure)
    check(snapshot() == before and not d.armatures and not d.actions and not _changes._pending,
          "guards restoration")
    rig, other, skin, peer = setup()
    ids = [obj.session_uid for obj in (rig, other, skin, peer)]
    aid, mid = rig.data.session_uid, skin.data.session_uid
    audit = {}
    for mode in ("OBJECT", "POSE"):
        if mode == "POSE":
            fixture.switch(ids[0], "OBJECT", "POSE")
        objects = {o.session_uid: o for o in c.view_layer.objects}
        audit[mode] = exercise(*(objects[i] for i in ids))
        fixture.active(ids[0], mode)
        check(not _changes._pending, "pending recovery")
    fixture.switch(ids[0], "POSE", "OBJECT")
    for uid in reversed(ids[2:]):
        obj = next(o for o in c.view_layer.objects if o.session_uid == uid)
        check(obj.data.session_uid == mid and obj.users == 1 and list(obj.users_collection) == [c.scene.collection],
              "mesh object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)
    mesh = next(m for m in d.meshes if m.session_uid == mid)
    check(not mesh.users and not d.user_map(subset=[mesh])[mesh], "mesh cleanup conflict")
    d.meshes.remove(mesh, do_unlink=False)
    for uid in reversed(ids[:2]):
        fixture.remove(uid, aid)
    selected = {row[0] for row in before["objects"] if row[1]}
    for obj in c.view_layer.objects:
        if obj.session_uid in selected:
            obj.select_set(True)
        if obj.session_uid == before["context"][-1]:
            c.view_layer.objects.active = obj
    c.view_layer.update()
    check(snapshot() == before and not d.armatures and not d.actions and digest(path) == fingerprint,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=d.is_dirty,
                  audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_POSE_EDIT=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_skin import weights
    from skin_deform import _points
    import blender_rig as fixture
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt):
        run(destination(__file__))
