"""第三阶段第六批。独立双骨架、两条同轴复制旋转约束和线性蒙皮的后台验收。"""

import json
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch


A = ("A", "LOCAL", 0.5)
B = ("B", "POSE", 0.5)
INITIAL = (A, B)
BONES = {"A": "Child", "B": "Root"}


def setup():
    source, _ = fixture.build("BT_ConstraintSource", (3, 2))
    source.location = (-3, 1, 2)
    source.rotation_euler.z = math.radians(25)
    for name, angle in (("Root", 20), ("Child", -10)):
        bone = source.pose.bones[name]
        bone.rotation_mode = "XYZ"
        bone.rotation_euler.z = math.radians(angle)
    rig, other, skin, peer = pose.setup()
    # 在建立约束前核准第五批已知的原始输入与蒙皮效果。
    raw = pose.sample(rig, other, skin, peer)
    stack = rig.pose.bones["Child"].constraints
    for name, space, influence in INITIAL:
        con = stack.new("COPY_ROTATION")
        con.name = name
        con.target, con.subtarget = source, BONES[name]
        con.owner_space, con.target_space = "POSE", space
        con.mix_mode, con.influence = "REPLACE", influence
    bpy.context.view_layer.update()
    return (rig, other, skin, peer, source), raw


def expected(stack, child=-10):
    # 两骨静止方向一致。目标子骨 LOCAL 只取自身通道，POSE 叠父骨，WORLD 再叠对象。
    # 同轴旋转均在短弧内。逐项以 0、0.5、1 取原角、中点、目标角。
    targets = {"A": {"LOCAL": child, "POSE": child + 20, "LOCAL_WITH_PARENT": child + 20,
                     "WORLD": child + 20 + 25},
               "B": {"POSE": 20}}
    angle = 90 - 30
    for name, space, influence in stack:
        angle += (targets[name][space] - angle) * influence
    return angle


def controls(rig, other, skin, peer, source):
    check(source.data != rig.data == other.data and rig.data.users == 2 and source.data.users == 1
          and skin.data == peer.data and skin.data.users == 2 and not peer.modifiers
          and skin.modifiers["Bind"].object == rig and weights(skin) == pose.WEIGHTS
          and tuple(tuple(v.co) for v in skin.data.vertices) == pose.BASE, "shared data")
    graph = bpy.context.evaluated_depsgraph_get()
    return dict(scene=snapshot(), control=_points(check, peer, graph),
                other=[fixture.pose(other.session_uid, "WORLD", name) for name in BONES.values()],
                source=[fixture.pose(source.session_uid, "WORLD", name) for name in BONES.values()],
                root=fixture.pose(rig.session_uid, "WORLD", "Root"))


def sample(objects, stack, child=-10):
    rig, other, skin, peer, source = objects
    bpy.context.view_layer.update()
    rows = success(bt.constraints(uid=rig.session_uid, bone="Child"))["items"]
    for i, ((name, space, value), row) in enumerate(zip(stack, rows, strict=True)):
        check(row["index"] == i and row["name"] == name and row["type"] == "COPY_ROTATION"
              and row["target"]["uid"] == source.session_uid and row["subtarget"] == BONES[name]
              and row["owner_space"] == "POSE" and row["target_space"] == space
              and row["settings"]["mix_mode"] == "REPLACE" and not row["mute"]
              and row["influence"] == row["evaluated"]["influence"] == value, row)
    angle = expected(stack, child)
    spaces = {s: fixture.pose(rig.session_uid, s) for s in pose.SPACES}
    points = _points(check, skin, bpy.context.evaluated_depsgraph_get())
    error = pose.errors(spaces, points, angle, 1, 0)
    raw = {k: spaces["POSE"][k] for k in ("rotation_mode", "rotation", "location", "scale", "locks", "matrix_basis")}
    check(raw["rotation_mode"] == "XYZ" and math.dist(raw["rotation"], (0, 0, -math.pi/6)) < pose.EPS
          and raw["locks"]["rotation"] == [True, False, False] and raw["locks"]["scale"] == [False, False, True]
          and raw["location"] == [0, 0, 0] and raw["scale"] == [1, 1, 1], raw)
    return dict(angle=angle, spaces=spaces, errors=error, points=points, stack=rows, raw=raw,
                controls=controls(rig, other, skin, peer, source))


def summary(state):
    return dict(angle=state["angle"], errors=state["errors"], points=state["points"],
                spaces={s: r["tail"] for s, r in state["spaces"].items()},
                stack=[[r["name"], r["target_space"], r["influence"]] for r in state["stack"]])


def receipt(result, skin, before, after, name="A", limit=10):
    check(result["pose_changed"] and result["geometry_changed"] and before["raw"] == after["raw"]
          and before["controls"] == after["controls"], "wrong effects")
    for key, state in (("before", before), ("after", after)):
        row = result[key]
        selected = row["selected"]
        observed = next(item for item in state["stack"] if item["name"] == name)
        check(row["stack_total"] == 2 and row["stack_truncated"] == (limit < 2)
              and all(selected[k] == v for k, v in observed.items()), selected)
        source = fixture.pose(observed["target"]["uid"], observed["target_space"], observed["subtarget"])
        check(row["owner_matrix"] == state["spaces"]["POSE"]["matrix"]
              and row["target_matrix"] == source["matrix"], "constraint matrix pair")
        # 独立核对整栈求值与选中项完全复制的差距。满影响也可能被后面的约束覆盖。
        target = expected([(name, observed["target_space"], 1)])
        gap = row["target_gap"]
        check(gap["quantity"] == "ROTATION" and gap["unit"] == "RAD"
              and abs(gap["value"] - math.radians(abs(state["angle"] - target))) < pose.EPS,
              (state["angle"], target, gap))
        for field in ("location", "rotation", "scale"):
            check(row["channels"][field] == state["raw"][field], row["channels"])
        for item, read in zip(row["stack"], state["stack"][:limit], strict=True):
            check(all(item[k] == read[k] for k in ("index", "name", "type", "owner_space", "target_space",
                                                   "influence")), item)
        for space, read in state["spaces"].items():
            check(all(row["spaces"][space][k] == read[k] for k in ("head", "tail", "matrix")), (key, space))
        mesh, = row["skins"]
        check(row["skin_total"] == 1 and mesh["uid"] == skin.session_uid
              and mesh["data_uid"] == skin.data.session_uid, mesh)
        for i, (item, point) in enumerate(zip(mesh["world_samples"], state["points"][:limit], strict=True)):
            check(item["vertex"] == i and math.dist(item["world"], point) < pose.EPS, item)
    moved = [i for i, (a, b) in enumerate(zip(before["points"], after["points"], strict=True))
             if math.dist(a, b) > pose.EPS]
    check(moved == [2, 3], moved)


def conflicts(objects, token, edited, stack):
    rig, _, _, _, source = objects
    original = source.pose.bones["Child"].rotation_euler.z
    changed = math.radians(-15)
    source.pose.bones["Child"].rotation_euler.z = changed
    try:
        external = sample(objects, stack, -15)
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(sample(objects, stack, -15) == external, "source change lost")
    finally:
        check(abs(source.pose.bones["Child"].rotation_euler.z - changed) < pose.EPS, "source cleanup conflict")
        source.pose.bones["Child"].rotation_euler.z = original
    check(sample(objects, stack) == edited, "source cleanup")

    # A 末位且影响 1，遮住 B 的修改。即使最终方向未变，也不能覆盖栈内的外改。
    owner = rig.pose.bones["Child"]
    owner.constraints["B"].influence = 0
    external_stack = (("B", "POSE", 0), stack[1])
    try:
        external = sample(objects, external_stack)
        check(external["angle"] == edited["angle"], "masked influence")
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(sample(objects, external_stack) == external, "stack change lost")
    finally:
        check(owner.constraints["B"].influence == 0, "constraint cleanup conflict")
        owner.constraints["B"].influence = B[2]
    check(sample(objects, stack) == edited, "stack cleanup")


def faults(request, objects, initial):
    from BlenderTools import _constraint_edit as editor
    from BlenderTools._core import QueryError

    write = editor._write
    for prop, code in (("target_space", "TIMEOUT"), ("index", "CHANGE_FAILED")):
        def stop(p, change):
            write(p, change)
            if change["property"] == prop:
                if code == "TIMEOUT":
                    raise QueryError(code, "injected deadline")
                raise RuntimeError("injected after move")

        with patch.object(editor, "_write", stop):
            failed = bt.model(plan=request, keep=True)
        failure(failed, code)
        check(failed["error"]["details"]["restored"] and sample(objects, INITIAL) == initial, failed)

    steps = []
    undo = editor._undo

    def stop_preview(p, change):
        steps.append(change["property"])
        undo(p, change)
        if change["property"] == "target_space":
            raise RuntimeError("interrupted after preview undo")

    with patch.object(editor, "_undo", stop_preview):
        recovered = success(bt.model(plan=request))
    check(recovered["restored"] and recovered["restore_interrupted"] and sample(objects, INITIAL) == initial
          and steps == ["index", "target_space", "influence"], "preview undo did not finish once")


def interrupted_restore(objects, kept, edited, stack):
    from BlenderTools import _constraint_edit as editor

    undo = editor._undo

    def stop(p, change):
        undo(p, change)
        if change["property"] == "target_space":
            raise RuntimeError("interrupted after reverse move and space")

    with patch.object(editor, "_undo", stop):
        failed = bt.restore_model(token=kept["recovery"])
    failure(failed, "RESTORE_FAILED")
    check(failed["error"]["details"]["preserved"] and sample(objects, stack) == edited, failed)


def exercise(objects, raw):
    rig, _, skin, _, source = objects

    def plan(name="A", limit=10, **changes):
        request = success(bt.plan_constraint_edit(uid=rig.session_uid, bone="Child", constraint=name,
                                                  limit=limit, **changes))
        check(request["ready"] and request["status"] == "READY" and not request["blockers"]
              and request["changed_count"] == len(changes), request)
        return request

    def keep(request, before, stack):
        result = success(bt.model(plan=json.loads(json.dumps(request)), keep=True))
        check(result["recovery"] and not result["restored"]
              and result["changed_count"] == request["changed_count"], result)
        after = sample(objects, stack)
        receipt(result, skin, before, after, request["constraint"])
        return result, after

    initial = sample(objects, INITIAL)
    check(initial["controls"]["control"] == raw["control"] and initial["raw"]["rotation"]
          == raw["spaces"]["POSE"]["rotation"], "unconstrained controls")
    for space, degrees in (("WORLD", 35), ("POSE", 10), ("LOCAL_WITH_PARENT", 10), ("LOCAL", -10)):
        matrix = fixture.pose(source.session_uid, space)["matrix"]
        check(abs(math.atan2(matrix[1][0], matrix[0][0]) - math.radians(degrees)) < pose.EPS, space)
    effects = {}
    combined = (B, ("A", "WORLD", 1))
    for label, changes, stack in (
        ("full", dict(influence=1), (("A", "LOCAL", 1), B)),
        ("pose", dict(target_space="POSE"), (("A", "POSE", 0.5), B)),
        ("with_parent", dict(target_space="LOCAL_WITH_PARENT"), (("A", "LOCAL_WITH_PARENT", 0.5), B)),
        ("world", dict(target_space="WORLD"), (("A", "WORLD", 0.5), B)),
        ("reversed", dict(to_index=1), (B, A)),
        ("combined", dict(influence=1, target_space="WORLD", to_index=1), combined),
    ):
        request = plan(**changes)
        check(sample(objects, INITIAL) == initial, "preflight wrote scene")
        if label == "combined":
            faults(request, objects, initial)
        preview = success(bt.model(plan=request))
        check(preview["restored"] and not preview["recovery"] and sample(objects, INITIAL) == initial,
              "preview restoration")
        kept, edited = keep(request, initial, stack)
        receipt(preview, skin, initial, edited)
        if label == "combined":
            interrupted_restore(objects, kept, edited, stack)
            conflicts(objects, kept["recovery"], edited, stack)
        effects[label] = dict(summary(edited), target_gap=kept["after"]["target_gap"])
        pose.restore(kept)
        check(sample(objects, INITIAL) == initial, ("restore", label))

    zero = (("A", "LOCAL", 0), B)
    both = (zero[0], ("B", "POSE", 0))
    first, one = keep(plan(influence=0), initial, zero)
    # 目标 B 和发生移动的所有顶点都在分页外。
    limited = success(bt.model(plan=plan("B", limit=1, influence=0)))
    check(limited["restored"] and not limited["recovery"] and sample(objects, zero) == one,
          "limited preview restoration")
    second, none = keep(plan("B", influence=0), one, both)
    receipt(limited, skin, one, none, name="B", limit=1)
    # 零影响仍可改配置。必须区分实际写入和末端、全网格没有变化。
    no_effect = success(bt.model(plan=plan(target_space="WORLD"), keep=True))
    check(not no_effect["pose_changed"] and not no_effect["geometry_changed"]
          and no_effect["after"]["selected"]["target_space"] == "WORLD"
          and rig.pose.bones["Child"].constraints["A"].target_space == "WORLD", no_effect)
    pose.restore(no_effect)
    check(sample(objects, both) == none, "zero influence change restoration")
    check(all(math.dist(p, q) < pose.EPS for p, q in zip(none["points"], raw["points"], strict=True))
          and all(math.dist(none["spaces"][s]["tail"], raw["spaces"][s]["tail"]) < pose.EPS
                  for s in pose.SPACES), "zero influence differs from unconstrained input")
    # 单独启用一半 A，核准不受第二项影响时的中间角度。
    third, half = keep(plan(influence=0.5), none, (A, both[1]))
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    check(sample(objects, (A, both[1])) == half, "out-of-order recovery changed scene")
    pose.restore(third)
    check(sample(objects, both) == none, "half influence restore")
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    check(sample(objects, both) == none, "out-of-order recovery changed scene")
    pose.restore(second)
    check(sample(objects, zero) == one, "nested restore")
    pose.restore(first)
    check(sample(objects, INITIAL) == initial, "final restore")
    return dict(initial=summary(initial), zero=summary(one), both_zero=summary(none), half=summary(half), **effects,
                tolerance=pose.EPS, raw_rotation=initial["raw"]["rotation"], moved=[2, 3],
                conflicts=["source_pose", "masked_constraint", "restore_order"], restored=True,
                limited_preview=True, shared_controls=True, timeout_restored=True, move_fault_restored=True,
                restore_fault_preserved=True, preview_undo_recovered=True, zero_effect_verified=True)


def cleanup(ids, aid, mid, sid, before):
    c, d = bpy.context, bpy.data
    objects = {o.session_uid: o for o in c.view_layer.objects}
    rig, other, skin, peer, source = (objects[i] for i in ids)
    check(rig.data.session_uid == other.data.session_uid == aid and source.data.session_uid == sid
          and skin.data.session_uid == peer.data.session_uid == mid, "cleanup identity")
    stack = rig.pose.bones["Child"].constraints
    check([(x.name, x.type, x.target, x.subtarget, x.target_space, x.influence) for x in stack]
          == [(n, "COPY_ROTATION", source, BONES[n], s, v) for n, s, v in INITIAL], "stack cleanup conflict")
    for name, _, _ in reversed(INITIAL):
        stack.remove(stack[name])
    c.view_layer.update()
    for obj in (peer, skin):
        check(obj.users == 1 and list(obj.users_collection) == [c.scene.collection], "mesh object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)
    mesh = next(m for m in d.meshes if m.session_uid == mid)
    check(not mesh.users and not d.user_map(subset=[mesh])[mesh], "mesh cleanup conflict")
    d.meshes.remove(mesh, do_unlink=False)
    fixture.select(objects[before["context"][-1]])
    for uid in reversed(ids[:2]):
        fixture.remove(uid, aid)
    fixture.remove(ids[-1], sid)
    c.view_layer.update()


def run(folder):
    from BlenderTools import _changes
    from constraint_guards import exercise_guards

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
    created, raw = setup()
    ids = [obj.session_uid for obj in created]
    aid, mid, sid = (created[i].data.session_uid for i in (0, 2, 4))
    audit = {}
    for mode in ("OBJECT", "POSE"):
        if mode == "POSE":
            fixture.switch(ids[0], "OBJECT", "POSE")
        objects = {o.session_uid: o for o in c.view_layer.objects}
        audit[mode] = exercise(tuple(objects[i] for i in ids), raw)
        fixture.active(ids[0], mode)
        check(not _changes._pending, "pending recovery")
    fixture.switch(ids[0], "POSE", "OBJECT")
    cleanup(ids, aid, mid, sid, before)
    check(snapshot() == before and not d.armatures and not d.actions and digest(path) == fingerprint,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=d.is_dirty,
                  audit=audit, guards=guards, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_CONSTRAINT_EDIT=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_skin import weights
    from skin_deform import _points
    import blender_rig as fixture
    import blender_pose_edit as pose
    import BlenderTools as bt

    with patch.multiple(fixture, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt), \
            patch.multiple(pose, create=True, bpy=bpy, check=check, success=success, failure=failure, bt=bt,
                           fixture=fixture, weights=weights, _points=_points, snapshot=snapshot):
        run(destination(__file__))
