"""第三阶段第三批。独立工厂样例验收精确权重、混合形变、共享隔离及恢复。"""

from contextlib import contextmanager
import json
from math import dist, pi
import os
from pathlib import Path
import sys
from unittest.mock import patch


ROWS = (
    {"A": 1.0}, {"A": 0.75, "B": 0.25, "Mask": 0.5}, {"B": 1.0, "C": 0.0},
    {"B": 0.125, "C": 0.375}, {"A": 0.125, "B": 0.375, "Mask": 0.5}, {"Helper": 1.0},
)
BONES = ("A", "B", "C", "Helper")
GROUPS = BONES + ("Mask",)


def setup():
    c, d = bpy.context, bpy.data
    view = c.view_layer

    def link(name, data):
        obj = d.objects.new(name, data)
        c.scene.collection.objects.link(obj)
        obj.location = ORIGIN
        view.update()
        return obj

    def switch(mode):
        check(c.active_object.session_uid == rid and c.selected_objects == [c.active_object]
              and bpy.ops.object.mode_set.poll(), "mode poll")
        check(bpy.ops.object.mode_set(mode=mode) == {"FINISHED"}, "mode switch")
        view.update()
        check(c.active_object.session_uid == rid and c.active_object.mode == mode, "mode identity")

    rig = link("BT_WeightRig", d.armatures.new("BT_WeightBones"))
    rid, aid = rig.session_uid, rig.data.session_uid
    for obj in list(c.selected_objects):
        obj.select_set(False)
    rig.select_set(True)
    view.objects.active = rig
    switch("EDIT")
    try:
        for j, name in enumerate(BONES):
            bone = c.active_object.data.edit_bones.new(name)
            bone.head, bone.tail = (2*j, 0, 0), (2*j, 2, 0)
            bone.use_deform = name != "Helper"
    finally:
        switch("OBJECT")
    rig = c.active_object
    check(rig.data.session_uid == aid, "wrong rig")
    rig.pose.bones["A"].rotation_mode = "XYZ"
    rig.pose.bones["A"].rotation_euler.z = pi/2
    rig.pose.bones["B"].location = (0, 1, 2)
    rig.pose.bones["C"].location = (0, -1, 0)
    rig.pose.bones["Helper"].location.x = 10
    mesh = d.meshes.new("BT_Shared")
    mesh.from_pydata(BASE, [], [(0, 1, 4, 3), (1, 2, 5, 4)])
    mesh.update()
    skin = link("BT_Edit", mesh)
    for name in GROUPS:
        group = skin.vertex_groups.new(name=name)
        for i, row in enumerate(ROWS):
            if name in row:
                group.add([i], row[name], "REPLACE")
        group.lock_weight = name == "A"
    basis = skin.shape_key_add(name="Basis", from_mix=False)
    key = skin.shape_key_add(name="Offset", from_mix=False)
    key.relative_key, key.vertex_group, key.value = basis, "Mask", 0.5
    for i in (1, 4):
        key.data[i].co = _shape(i, 1)
    mod = skin.modifiers.new("Bind", "ARMATURE")
    mod.object = rig
    mod.use_vertex_groups = True
    mod.use_bone_envelopes = mod.use_deform_preserve_volume = False
    peer = link("BT_Control", mesh)
    check(not skin.select_get() and not peer.select_get() and not peer.modifiers, "selection or control")
    return rig, skin, peer


def expected(index, row):
    # 先按相对键及其遮罩偏移，再按正变形权重比例混合。Helper 和 Mask 不参与骨骼求和。
    x, y, z = _shape(index, 0.5 * row.get("Mask", 0))
    a, b, c = (row.get(k, 0) for k in ("A", "B", "C"))
    total = a + b + c
    if not total:
        return _world((x, y, z))
    return _world((((b + c)*x - a*y)/total, (a*x + b*(y + 1) + c*(y - 1))/total, z + 2*b/total))


def raw(obj):
    mesh = obj.data
    keys = mesh.shape_keys
    return dict(mesh=mesh.session_uid, users=mesh.users, key=keys.session_uid, owner=keys.user.session_uid,
                weights=weights(obj), active=obj.vertex_groups.active_index, relative=keys.use_relative,
                groups=[(g.name, g.lock_weight) for g in obj.vertex_groups],
                keys=[(k.name, k.relative_key.name if k.relative_key else None, k.vertex_group,
                       k.value, [tuple(v.co) for v in k.data])
                      for k in keys.key_blocks],
                mask=obj.modifiers["Bind"].vertex_group if obj.modifiers else None)


def sample(skin, peer):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    return dict(scene=snapshot(), skin=raw(skin), peer=raw(peer),
                keys=sorted(k.session_uid for k in bpy.data.shape_keys),
                target=_points(check, skin, graph), control=_points(check, peer, graph))


def compare(state, rows):
    actual = state["target"]
    errors = [dist(point, expected(i, row)) for i, (point, row) in enumerate(zip(actual, rows, strict=True))]
    check(max(errors) <= EPS and actual[5] == _world(BASE[5]), (actual, errors))
    check(state["control"] == [_world(_shape(i, 0.25)) for i in range(len(BASE))], state["control"])
    return max(errors)


@contextmanager
def temporary(locate, key, value, owner):
    def assign(new):
        setattr(locate(), key, new)
        if key == "weight":
            owner.data.update()
        owner.update_tag(refresh={"DATA"})
        bpy.context.view_layer.update()
        check(getattr(locate(), key) == new, ("fixture assignment", key, new, getattr(locate(), key)))

    original = getattr(locate(), key)
    check(original != value, ("unchanged test fixture", key, value))
    assign(value)
    try:
        yield original
    finally:
        check(getattr(locate(), key) == value, ("external value lost", key, value, getattr(locate(), key)))
        assign(original)


def guards(plan, skin, peer, initial):
    reasons = {}

    def block(label, request, reason):
        check(request["status"] == "BLOCKED" and not request["ready"] and reason in request["blockers"],
              request)
        failure(bt.model(plan=request), "WEIGHT_BLOCKED")
        reasons[label] = request["blockers"]

    block("locked", plan([1], {"A": 0.5, "B": 0.5}), "LOCKED_GROUP")
    block("missing", plan([1, 2], {"C": 0.5}), "MISSING_ASSIGNMENT")
    block("would_unbind", plan([2], {"B": 0}), "UNBOUND")
    block("unbound", plan([3, 5]), "UNBOUND")
    for noop in (plan([1]), plan([1], {"B": 0.25})):
        check(noop["status"] == "NO_CHANGE" and not noop["ready"], noop)
        failure(bt.model(plan=noop), "NO_CHANGE")
    check(sample(skin, peer) == initial, "preflight changed baseline")
    stale = plan([3, 4])
    def offset():
        return skin.data.shape_keys.key_blocks["Offset"]

    with temporary(offset, "vertex_group", "B", skin):
        block("key_mask", plan([3, 4]), "SHAPE_KEY_MASK")
        failure(bt.model(plan=stale), "STALE_PLAN")
    # 限一条样例，C 在第二条。即使该点没有形态位移也要核对依赖。
    with temporary(offset, "vertex_group", "C", skin):
        hidden = plan([3])
        check(hidden["changes_truncated"] and hidden["change_total"] == 2
              and [c["name"] for c in hidden["changes"]] == ["B"]
              and hidden["shape_mask_hits"] == [{"group": "C", "key": "Offset"}], hidden)
        block("key_mask_beyond_limit", hidden, "SHAPE_KEY_MASK")
    with temporary(lambda: skin.modifiers["Bind"], "vertex_group", "B", skin):
        block("modifier_mask", plan([1], {"B": 0.75}), "MODIFIER_MASK")
    check(sample(skin, peer) == initial, "dependency checks changed data")
    return reasons


def faults(request, skin, peer, initial):
    from BlenderTools import _weight_edit

    write = _weight_edit._write
    calls = []

    def interrupt(mesh, change):
        write(mesh, change)
        calls.append(change)
        if len(calls) == 2:
            raise RuntimeError("second assignment interrupted")

    with patch.object(_weight_edit, "_write", side_effect=interrupt):
        failed = bt.model(plan=request, keep=True)
    failure(failed, "CHANGE_FAILED")
    check(len(calls) == 2 and failed["error"]["details"]["restored"]
          and sample(skin, peer) == initial, "partial write leaked")

    attach = _weight_edit._attach

    def after_attach(obj, copy):
        attach(obj, copy)
        raise RuntimeError("interrupted after attach")

    with patch.object(_weight_edit, "_attach", side_effect=after_attach) as linked:
        failed = bt.model(plan=request, keep=True)
    failure(failed, "CHANGE_FAILED")
    check(linked.call_count == 1 and failed["error"]["details"]["restored"]
          and sample(skin, peer) == initial, "attached copy leaked")


def conflicts(token, rig, skin, peer, edited):
    def member():
        group = skin.vertex_groups["B"]
        return next(g for g in skin.data.vertices[1].groups if g.group == group.index)

    def same(expected, stage, key, original):
        current = sample(skin, peer)
        if current != expected:
            for name, wanted in expected.items():
                actual = current[name]
                if actual != wanted:
                    if isinstance(wanted, dict):
                        sub = next(k for k in wanted if actual[k] != wanted[k])
                        name, wanted, actual = name + "." + sub, wanted[sub], actual[sub]
                    raise AssertionError((stage, key, original, name, wanted, actual))

    # 修改保留副本上的非目标权重、原件上的形态键和锁。改变 Helper 姿势不会改变几何。
    for locate, key, value, owner in (
        (member, "weight", 0.5, skin),
        (lambda: peer.data.shape_keys.key_blocks["Offset"], "value", 0.25, peer),
        (lambda: peer.vertex_groups["B"], "lock_weight", True, peer),
        (lambda: rig.pose.bones["Helper"].location, "x", 12, rig),
    ):
        with temporary(locate, key, value, owner) as original:
            external = sample(skin, peer)
            check((external == edited) == (owner == rig), ("unexpected conflict sample", key, original))
            failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
            same(external, "conflict lost", key, original)
        same(edited, "conflict cleanup", key, original)


def receipt(result, initial, edited, replacements):
    before, after = result["before"], result["after"]
    control = len(BASE) - len(replacements)
    check(before["control_count"] == after["control_count"] == control
          and before["control_id"] == after["control_id"]
          and (before["geometry_id"] != after["geometry_id"]) == result["geometry_changed"], result)
    for row, state in ((before, initial), (after, edited)):
        point, = row["world_samples"]
        check(row["samples_truncated"] == (len(replacements) > 1)
              and point["vertex"] == min(replacements)
              and dist(point["world"], state["target"][point["vertex"]]) <= EPS, row)
    return dict(control_count=control, samples_truncated=after["samples_truncated"])


def exercise(rig, skin, peer):
    def plan(indices, values=None):
        return success(bt.plan_weight_edit(uid=skin.session_uid, modifier="Bind", armature_uid=rig.session_uid,
                                           indices=indices, operation="SET" if values else "NORMALIZE",
                                           values=values, limit=1))

    initial = sample(skin, peer)
    source = initial["skin"]
    check(source["weights"] == list(ROWS) and source["users"] == 2 and source["mesh"] == source["owner"]
          and source["relative"] and source["groups"] == [(name, name == "A") for name in GROUPS]
          and initial["peer"] == dict(source, mask=None, active=initial["peer"]["active"]), "shared baseline")
    baseline_error = compare(initial, ROWS)
    dirty = bpy.data.is_dirty
    request = plan([4, 3])
    check(request["ready"] and request["changed_count"] == 2 and request["change_total"] == 3
          and request["changes_truncated"] and sample(skin, peer) == initial and bpy.data.is_dirty == dirty,
          request)
    refusals = guards(plan, skin, peer, initial)
    preview = success(bt.model(plan=request))
    check(preview["restored"] and not preview["recovery"] and preview["geometry_changed"]
          and preview["attributes_verified"] and sample(skin, peer) == initial, "preview restoration")
    faults(request, skin, peer, initial)
    effects = {}
    # 每项使用独立的预期写后值，所有组、零记录、非目标点逐项核对。
    for label, wanted, replacements, change_total, moves in (
        ("set", plan([1], {"B": 0.75}), {1: {"B": 0.75}}, 1, [1]),
        ("zero", plan([2], {"B": 0, "C": 1}), {2: {"B": 0.0, "C": 1.0}}, 2, [2]),
        ("proportional", plan([3]), {3: {"B": 0.25, "C": 0.75}}, 2, []),
        ("normalize", request, {3: {"B": 0.25, "C": 0.75}, 4: {"B": 0.875}}, 3, [4]),
    ):
        check(wanted["ready"] and wanted["status"] == "READY", wanted)
        result = success(bt.model(plan=json.loads(json.dumps(wanted)), keep=True))
        token = result["recovery"]
        check(token and not result["restored"] and result["attributes_verified"]
              and result["changed_count"] == len(replacements) and result["change_total"] == change_total
              and result["geometry_changed"] == bool(moves) and result["original_data_uid"] == source["mesh"],
              result)
        edited = sample(skin, peer)
        rows = [dict(old, **replacements.get(i, {})) for i, old in enumerate(ROWS)]
        copy_uid, key_uid = result["copy_data_uid"], edited["skin"]["key"]
        check(copy_uid != source["mesh"] and key_uid not in initial["keys"]
              and edited["keys"] == sorted(initial["keys"] + [key_uid])
              and edited["skin"] == dict(source, users=1, mesh=copy_uid, key=key_uid, owner=copy_uid,
                                         weights=rows)
              and edited["peer"] == dict(initial["peer"], users=1)
              and edited["scene"]["objects"] == initial["scene"]["objects"]
              and edited["scene"]["context"] == initial["scene"]["context"], "unexpected side effects")
        error = compare(edited, rows)
        distances = [dist(p, q) for p, q in zip(initial["target"], edited["target"], strict=True)]
        check([i for i, d in enumerate(distances) if d > EPS] == moves, distances)
        evidence = receipt(result, initial, edited, replacements)
        checked = success(bt.weights(uid=skin.session_uid))
        check(checked["unbound"]["indices"] == [5]
              and checked["sum_anomalies"]["indices"] ==
              [i for i, row in enumerate(rows) if sum(row.get(k, 0) for k in BONES[:3]) not in (0, 1)], checked)
        if label == "normalize":
            check(preview["after"] == result["after"] and plan([3, 4])["status"] == "NO_CHANGE", result)
            conflicts(token, rig, skin, peer, edited)
        restored = success(bt.restore_model(token=token))
        check(restored["restored"] and restored["baseline"] == result["before"]
              and sample(skin, peer) == initial, "recovery mismatch")
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        effects[label] = dict(**evidence, changes=change_total, moved=moves, max_error=error,
                              points=[dict(index=i, before=initial["target"][i], after=edited["target"][i],
                                           distance=distances[i], weights_before=ROWS[i], weights_after=rows[i])
                                      for i in replacements], restored=True)
    return dict(effects=effects, blockers=refusals, baseline_error=baseline_error, tolerance=EPS,
                vertices=len(BASE), shared_unchanged=True, preview_restored=True, partial_write_restored=True,
                attach_restored=True, conflict_checks=["copy_weight", "source_shape", "source_lock", "helper_pose"],
                stale_refused=True)


def single_user(rig):
    """没有形态键的单用户网格。两次保留期间，原件和第一份副本会先后降到零用户。"""
    c, d = bpy.context, bpy.data
    before = snapshot()
    mesh = d.meshes.new("BT_WeightsOnly")
    mesh.from_pydata([(1, 0, 0)], [], [])
    mesh.update()
    obj = d.objects.new("BT_Single", mesh)
    c.scene.collection.objects.link(obj)
    uid, mesh_uid = obj.session_uid, mesh.session_uid
    obj.location = ORIGIN
    for name in ("A", "B"):
        group = obj.vertex_groups.new(name=name)
        group.add([0], 0.25, "REPLACE")
        group.lock_weight = name == "A"
    mod = obj.modifiers.new("Bind", "ARMATURE")
    mod.object = rig
    mod.use_vertex_groups = True
    mod.use_bone_envelopes = mod.use_deform_preserve_volume = False
    c.view_layer.update()

    def position(b):
        check(obj.data.shape_keys is None and obj.data.users == 1 and obj.vertex_groups["A"].lock_weight
              and weights(obj) == [{"A": 0.25, "B": b}], "single user weight mismatch")
        point, = _points(check, obj, c.evaluated_depsgraph_get())
        check(dist(point, _world((b / (0.25 + b), 1, 2*b / (0.25 + b)))) <= EPS, point)
        return point

    def keep(**kwargs):
        plan = success(bt.plan_weight_edit(uid=uid, modifier="Bind", armature_uid=rig.session_uid,
                                          indices=[0], **kwargs))
        check(plan["ready"] and not plan["shared"] and plan["shape_keys"] == 0, plan)
        return success(bt.model(plan=plan, keep=True))

    baseline = position(0.25)
    one = keep(operation="SET", values={"B": 0.5})
    partial = position(0.5)
    two = keep(operation="NORMALIZE")
    final = position(0.75)
    check(mesh.users == 0 and one["copy_data_uid"] == two["original_data_uid"], "identity chain")
    failure(bt.restore_model(token=one["recovery"]), "RESTORE_CONFLICT")
    check(position(0.75) == final, "wrong order changed data")
    success(bt.restore_model(token=two["recovery"]))
    check(position(0.5) == partial and obj.data.session_uid == one["copy_data_uid"], "intermediate")
    success(bt.restore_model(token=one["recovery"]))
    check(position(0.25) == baseline and obj.data == mesh and mesh.session_uid == mesh_uid
          and obj.session_uid == uid and obj.users == 1 and list(obj.users_collection) == [c.scene.collection],
          "single user cleanup conflict")
    d.objects.remove(obj, do_unlink=True)
    check(mesh.users == 0 and not d.user_map(subset=[mesh])[mesh], "mesh acquired user")
    d.meshes.remove(mesh, do_unlink=False)
    c.view_layer.update()
    check(snapshot() == before, "single user restoration")
    return dict(baseline=baseline, partial=partial, final=final, restored=True, order_checked=True)


def run(folder):
    from BlenderTools import _changes

    path = folder / "baseline.blend"
    c, d = bpy.context, bpy.data
    check(c.mode == "OBJECT" and not d.armatures and not d.shape_keys and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "factory only")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"} and path.samefile(d.filepath),
          "save failed")
    fingerprint, dirty, before = digest(path), d.is_dirty, snapshot()
    rig, skin, peer = setup()
    mesh, arm = skin.data, rig.data
    objects = [(obj, obj.session_uid) for obj in (peer, skin, rig)]
    blocks = [(seq, data, data.session_uid) for seq, data in ((d.meshes, mesh), (d.armatures, arm))]
    audit = exercise(rig, skin, peer)
    audit["single"] = single_user(rig)
    check(not _changes._pending and c.mode == "OBJECT" and skin.data == peer.data == mesh
          and mesh.users == 2 and rig.data == arm and arm.users == 1, "pending recovery")
    for obj, uid in objects:
        check(obj.session_uid == uid and obj.users == 1 and list(obj.users_collection) == [c.scene.collection],
              "object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)
    for blocks_list, data, uid in blocks:
        check(data.session_uid == uid and not data.users and not d.user_map(subset=[data])[data],
              "data cleanup conflict")
        blocks_list.remove(data, do_unlink=False)
    selected = {row[0] for row in before["objects"] if row[1]}
    for obj in c.view_layer.objects:
        if obj.session_uid in selected:
            obj.select_set(True)
        if obj.session_uid == before["context"][-1]:
            c.view_layer.objects.active = obj
    c.view_layer.update()
    check(snapshot() == before and not d.armatures and not d.shape_keys and digest(path) == fingerprint,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=d.is_dirty,
                  audit=audit, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_WEIGHT_EDIT=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_skin import weights
    from skin_deform import BASE, EPS, ORIGIN, _shape, _world, _points
    import BlenderTools as bt

    run(destination(__file__))
