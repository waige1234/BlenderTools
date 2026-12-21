"""独立工厂后台验收共享网格的单用户副本、焊接及恢复。"""

from collections import Counter
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


TRIANGLES = (((0, 0), (1, 0), (1, 1)), ((0, 0), (1, 1), (0, 1)))
POINTS = TRIANGLES[0] + TRIANGLES[1]


def weight(x, y):
    return (1 + x + 2 * y) / 4


def split(x, y, face):
    return (x / 4 + face / 2, y / 4 + face / 2)


def diagonal(mesh, edge):
    return all(mesh.vertices[i].co.x == mesh.vertices[i].co.y for i in edge.vertices)


def build(path):
    mesh = bpy.data.meshes.new("BT_Triangles")
    mesh.from_pydata([(x, y, 0) for x, y in POINTS], [], [(0, 1, 2), (3, 4, 5)])
    for i in range(2):
        mesh.materials.append(bpy.data.materials.new("BT_Material_" + str(i)))
    mesh.polygons[1].material_index = 1
    for edge in mesh.edges:
        edge.use_seam = diagonal(mesh, edge)
    for name in ("Joined", "Split"):
        layer = mesh.uv_layers.new(name=name)
        for i, (x, y) in enumerate(POINTS):
            layer.uv[i].vector = (x, y) if name == "Joined" else split(x, y, i // 3)
    mesh.uv_layers.active_index = 0
    pin = mesh.uv_layers["Split"].pin_ensure()
    pin.data[1].value = True
    attr = mesh.attributes.new("Thickness", "FLOAT", "POINT")
    for i, point in enumerate(POINTS):
        attr.data[i].value = weight(*point)
    mesh.attributes.active_index = mesh.attributes.find("Thickness")
    mesh.update()
    obj = bpy.data.objects.new("BT_Target", mesh)
    bpy.context.scene.collection.objects.link(obj)
    group = obj.vertex_groups.new(name="Weight")
    for i, xy in enumerate(POINTS):
        group.add([i], weight(*xy), "REPLACE")
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    lift = obj.shape_key_add(name="Lift", from_mix=False)
    mesh.shape_keys.use_relative = True
    lift.relative_key = basis
    for i, xy in enumerate(POINTS):
        lift.data[i].co.z = weight(*xy)
    lift.value = 0.5
    peer = bpy.data.objects.new("BT_Peer", mesh)
    bpy.context.scene.collection.objects.link(peer)
    peer.location.x = 3
    # 另测单用户、无 UV、无形态键的容差内近点。保留点仍在原点。
    empty = bpy.data.meshes.new("BT_PlainData")
    points = [(x, y, 0) for x, y in POINTS]
    points[3] = (0, 0, 0.00001)
    empty.from_pydata(points, [], [(0, 1, 2), (3, 4, 5)])
    plain = bpy.data.objects.new("BT_Plain", empty)
    bpy.context.scene.collection.objects.link(plain)
    view = bpy.context.view_layer
    view.update()
    check(view.objects.active not in (None, obj, peer) and not obj.select_get() and not peer.select_get(),
          "expected inactive, unselected test objects")
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return obj.session_uid, peer.session_uid, plain.session_uid


def target(uid):
    return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)


def state():
    """原件及非目标用严格顺序比较，包含没有对象引用的 Mesh 和 Key。"""
    rows = snapshot()
    rows["detail"] = {m.session_uid: (
        m.name, [(tuple(e.vertices), e.use_seam) for e in m.edges],
        [(tuple(p.vertices), p.material_index) for p in m.polygons],
        [slot.session_uid if slot else None for slot in m.materials],
        m.uv_layers.active_index, [(u.name, [tuple(p.vector) for p in u.uv]) for u in m.uv_layers],
        [[(g.group, g.weight) for g in v.groups] for v in m.vertices],
        m.shape_keys.session_uid if m.shape_keys else None,
    ) for m in bpy.data.meshes}
    rows["keys"] = {k.session_uid: (
        k.name, k.user.session_uid, k.use_relative,
        [(b.name, b.relative_key.name, b.value, [tuple(v.co) for v in b.data]) for b in k.key_blocks],
    ) for k in bpy.data.shape_keys}
    rows["settings"] = {o.session_uid: (
        o.active_shape_key_index, o.show_only_shape_key, [g.name for g in o.vertex_groups],
        [(m.name, m.persistent_uid) for m in o.modifiers],
    ) for o in bpy.data.objects if o.type == "MESH"}
    rows["materials"] = sorted((m.session_uid, m.users) for m in bpy.data.materials)
    rows["extras"] = {m.session_uid: (
        m.attributes.active.name if m.attributes.active else None, m.use_mirror_x,
        [a.value for a in m.attributes["Thickness"].data],
        [p.value for p in m.attributes[".pn.Split"].data],
    ) for m in bpy.data.meshes if "Thickness" in m.attributes}
    return rows


def isolated(before, uid, peer):
    current = state()
    copy, original = target(uid).data, target(peer).data
    check(copy != original and copy.users == original.users == 1, "mesh users")
    check(copy.session_uid not in before["detail"] and copy.shape_keys.session_uid not in before["keys"],
          "expected independent Mesh and Key")
    check(list(copy.materials) == list(original.materials), "changed material slots")
    # 只允许新增一对 Mesh / Key，目标重新链接，原件的用户数减少一。
    current["detail"].pop(copy.session_uid)
    current["keys"].pop(copy.shape_keys.session_uid)
    current["extras"].pop(copy.session_uid)
    slots = [m.session_uid for m in copy.materials]
    current["materials"] = [(mid, n - slots.count(mid)) for mid, n in current["materials"]]
    current["links"] = [(owner, original.session_uid if owner == uid else data, groups)
                        for owner, data, groups in current["links"]]
    current["meshes"] = [(mid, users + (mid == original.session_uid), *rest)
                         for mid, users, *rest in current["meshes"] if mid != copy.session_uid]
    check(current == before, "unexpected original, peer or context change")


def cycle(corners):
    """允许循环移动面起点，禁止反转绕序。"""
    return min(corners[i:] + corners[:i] for i in range(len(corners)))


def verify(uid, welded=False):
    obj = target(uid)
    mesh = obj.data
    counts = [len(mesh.vertices), len(mesh.edges), len(mesh.polygons), len(mesh.loops)]
    check(counts == ([4, 5, 2, 6] if welded else [6, 6, 2, 6]), counts)
    uses = Counter(loop.edge_index for loop in mesh.loops)
    boundary = sum(uses[e.index] == 1 for e in mesh.edges)
    seams = sum(e.use_seam for e in mesh.edges)
    check(boundary == (4 if welded else 6) and seams == (1 if welded else 2), (boundary, seams))
    for e in mesh.edges:
        check(e.use_seam == diagonal(mesh, e), "seam moved")
        check(uses[e.index] == (2 if welded and e.use_seam else 1), "unexpected edge incidence")

    check([u.name for u in mesh.uv_layers] == ["Joined", "Split"]
          and mesh.uv_layers.active.name == "Joined", "UV layers")
    check(len(mesh.materials) == 2 and mesh.materials[0] != mesh.materials[1], "material slots")
    check(mesh.attributes.active.name == "Thickness", "active attribute")
    pinned = [tuple(mesh.uv_layers["Split"].uv[i].vector)
              for i, v in enumerate(mesh.attributes[".pn.Split"].data) if v.value]
    check(pinned == [(0.25, 0)], "pin lost")
    expected = [(i, cycle([(xy, xy, split(*xy, i)) for xy in face])) for i, face in enumerate(TRIANGLES)]
    observed = []
    for face in mesh.polygons:
        corners = [(tuple(mesh.vertices[mesh.loops[i].vertex_index].co[:2]),
                    tuple(mesh.uv_layers["Joined"].uv[i].vector), tuple(mesh.uv_layers["Split"].uv[i].vector))
                   for i in face.loop_indices]
        observed.append((face.material_index, cycle(corners)))
    check(sorted(observed) == expected, observed)

    points = sorted(set(POINTS) if welded else POINTS)
    check(sorted(tuple(v.co) for v in mesh.vertices) == [(x, y, 0) for x, y in points], "base positions")
    keys = mesh.shape_keys
    basis, lift = keys.key_blocks
    check(keys.user == mesh and keys.use_relative and keys.reference_key == basis
          and basis.name == "Basis" and lift.name == "Lift" and lift.relative_key == basis
          and lift.value == 0.5 and len(basis.data) == len(lift.data) == counts[0], "shape keys")
    check([g.name for g in obj.vertex_groups] == ["Weight"], "vertex groups")
    for i, v in enumerate(mesh.vertices):
        x, y, _ = v.co
        check(mesh.attributes["Thickness"].data[i].value == weight(x, y), "point attribute")
        check([(g.group, g.weight) for g in v.groups] == [(0, weight(x, y))], "weight mismatch")
        check(basis.data[i].co == v.co and tuple(lift.data[i].co) == (x, y, weight(x, y)), "key positions")
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check(evaluated.is_evaluated and evaluated.original == obj, "evaluated identity")
    actual = sorted(tuple(v.co) for v in evaluated.data.vertices)
    check(actual == [(x, y, weight(x, y) * 0.5) for x, y in points], actual)
    return dict(counts=counts, boundary=boundary, seams=seams, evaluated_z=[p[2] for p in actual])


def exercise(before, uid, peer, plan, welded):
    check(plan["ready"] is True and state() == before, plan)
    if welded:
        check(plan["remove_count"] == 2, plan)
        check(plan["expected"] == dict(vertices=4, edges=5, polygons=2, loops=6), plan)
    preview = success(bt.model(plan=plan))
    check(preview["restored"] is True and state() == before, "preview restoration")
    verify(uid)
    verify(peer)
    kept = success(bt.model(plan=plan, keep=True))
    try:
        check(kept["restored"] is False, kept)
        check(kept["attributes_verified"] and kept["removed_vertices"] == (2 if welded else 0), kept)
        check(kept["original_data_uid"] == target(peer).data.session_uid
              and kept["copy_data_uid"] == target(uid).data.session_uid, kept)
        isolated(before, uid, peer)
        report = verify(uid, welded)
        verify(peer)
        if welded:
            after = state()
            for layer, islands in (("Joined", 1), ("Split", 2)):
                uv = success(bt.uv(uid=uid, layer=layer))
                check(uv["marked_seams"]["count"] == 1 and uv["islands"] == islands
                      and uv["split_edges"]["count"] == islands - 1, uv)
            report["islands"] = {"Joined": 1, "Split": 2}
            repeat = success(bt.plan_weld(uid=uid, epsilon=1e-6))
            check(repeat["ready"] is False and repeat["remove_count"] == 0 and state() == after, repeat)
            reject(bt.model(plan=repeat, keep=True), "NO_CHANGE")
            check(state() == after, "redundant weld wrote")
            kept["after"]["vertices"] = -1  # 调用者修改结果不能污染恢复记录。
            report["repeat_remove_count"] = repeat["remove_count"]
        return report
    finally:
        restored = success(bt.restore_model(token=kept["recovery"]))
        check(restored["restored"] is True and state() == before, "retained copy restoration")
        verify(uid)
        verify(peer)


def reject(reply, code):
    check(not reply["ok"] and reply["error"]["code"] == code, reply)
    return reply["error"].get("details", {})


def protection(before, uid, peer, plain):
    from BlenderTools import _changes, _core, _mesh_edit

    plan = success(bt.plan_weld(uid=uid, limit=1))
    check(plan["pairs_truncated"] and len(plan["pairs"]) == 1 and plan["candidate_count"] == 2, plan)
    # 先只做独立副本，以下冲突都在目标副本内制造，原件不写入。
    solo = success(bt.model(plan=success(bt.plan_single_user(uid=uid)), keep=True))
    obj = target(uid)
    data = obj.data
    check(not success(bt.plan_single_user(uid=uid))["ready"], "redundant split")
    reject(bt.model(plan=plan), "STALE_PLAN")
    clean = success(bt.plan_weld(uid=uid))
    seam = [e.index for e in data.edges if diagonal(data, e)][1]
    obj.vertex_groups[0].add([3], 0.875, "REPLACE")
    data.shape_keys.key_blocks["Lift"].data[4].co.z += 0.25
    data.attributes["uv_seam"].data[seam].value = False
    data.attributes["Thickness"].data[3].value = 42
    blocked = success(bt.plan_weld(uid=uid))
    reasons = sorted(blocked["conflicts"])
    check(set(reasons) == {"weight_vertices", "shape_vertices", "seam_edges", "attribute_vertices"}
          and blocked["status"] == "BLOCKED" and not blocked["ready"] and not blocked["remove_count"], blocked)
    reject(bt.model(plan=blocked), "REPAIR_BLOCKED")
    reject(bt.model(plan=clean, keep=True), "STALE_PLAN")
    check(obj.data == data and obj.vertex_groups[0].weight(3) == 0.875 and not data.edges[seam].use_seam,
          "blocked plan wrote")
    # 重新取当前网格的属性元素，不跨写入和求值保存旧边的 RNA 引用。
    obj.vertex_groups[0].add([3], weight(*POINTS[3]), "REPLACE")
    data.shape_keys.key_blocks["Lift"].data[4].co.z = weight(*POINTS[4])
    data.attributes["uv_seam"].data[seam].value = True
    check(data.edges[seam].use_seam, "seam not restored")
    data.attributes["Thickness"].data[3].value = weight(*POINTS[3])
    bpy.context.view_layer.update()
    verify(uid)

    # 串联两次保留操作，先恢复上一步必须失败，仍能反序恢复。
    welded = success(bt.model(plan=clean, keep=True))
    reject(bt.restore_model(token=solo["recovery"]), "RESTORE_CONFLICT")
    verify(uid, True)
    success(bt.restore_model(token=welded["recovery"]))
    check(target(uid).data == data, "wrong mesh restored")
    old = data.uv_layers["Split"].uv[0].vector.x
    data.uv_layers["Split"].uv[0].vector.x += 0.125
    reject(bt.restore_model(token=solo["recovery"]), "RESTORE_CONFLICT")
    check(obj.data == data and data.uv_layers["Split"].uv[0].vector.x == old + 0.125, "UV edit lost")
    data.uv_layers["Split"].uv[0].vector.x = old
    mat = data.polygons[0].material_index
    data.polygons[0].material_index = 1
    reject(bt.restore_model(token=solo["recovery"]), "RESTORE_CONFLICT")
    data.polygons[0].material_index = mat
    original = target(peer).data
    target(peer).data = data
    reject(bt.restore_model(token=solo["recovery"]), "RESTORE_CONFLICT")
    check(target(peer).data == data and data.users == 2, "additional owner lost")
    target(peer).data = original
    bpy.context.view_layer.update()
    success(bt.restore_model(token=solo["recovery"]))
    reject(bt.restore_model(token=solo["recovery"]), "UNKNOWN_RECOVERY")
    check(state() == before, "nested restoration")

    # 分别模拟挂接前、挂接后、写后时限和回调改回原件并编辑副本。
    with patch.object(_mesh_edit, "_prepare_copy", side_effect=RuntimeError("before attach")):
        check(reject(bt.model(plan=plan), "CHANGE_FAILED")["restored"], "before attach")
    check(state() == before, "orphan before attach")
    attach = _mesh_edit._attach
    def interrupt(target_obj, new_mesh):
        attach(target_obj, new_mesh)
        raise RuntimeError("after attach")
    with patch.object(_mesh_edit, "_attach", side_effect=interrupt):
        check(reject(bt.model(plan=plan), "CHANGE_FAILED")["restored"], "after attach")
    check(state() == before, "orphan after attach")
    with patch.object(_core, "monotonic", return_value=0) as clock:
        def expire(target_obj, new_mesh):
            attach(target_obj, new_mesh)
            clock.return_value = 6
        with patch.object(_mesh_edit, "_attach", side_effect=expire):
            check(reject(bt.model(plan=plan, keep=True), "TIMEOUT")["restored"], "expired")
    check(state() == before, "orphan after timeout")
    detached = []
    def intervene(target_obj, new_mesh):
        attach(target_obj, new_mesh)
        target_obj.data = original
        new_mesh.use_mirror_x = not new_mesh.use_mirror_x
        detached.append((new_mesh.session_uid, new_mesh.as_pointer(), new_mesh.use_mirror_x))
    with patch.object(_mesh_edit, "_attach", side_effect=intervene):
        details = reject(bt.model(plan=plan), "RESTORE_CONFLICT")
    orphan = next(m for m in bpy.data.meshes if m.session_uid == details["copy_uid"])
    check(detached == [(orphan.session_uid, orphan.as_pointer(), orphan.use_mirror_x)] and not orphan.users
          and not details["restored"] and obj.data == original, "overwrote detached copy")
    check(not bpy.data.user_map(subset=[orphan])[orphan], "unexpected reference")
    bpy.data.meshes.remove(orphan, do_unlink=False)
    check(state() == before, "detached fixture cleanup")

    near = success(bt.plan_weld(uid=plain, epsilon=0.0001))
    check(near["ready"] and not near["shared"] and near["remove_count"] == 2, near)
    kept = success(bt.model(plan=near, keep=True))
    fixed = target(plain).data
    check(len(fixed.vertices) == 4 and not fixed.uv_layers and not fixed.shape_keys
          and all(v.co.z == 0 for v in fixed.vertices), "plain mesh / kept coordinates")
    success(bt.restore_model(token=kept["recovery"]))
    check(state() == before and not _changes._pending, "plain mesh restore")
    return dict(blocked=reasons, extra_owner_preserved=True, detached_edit_preserved=True,
                timeout_restored=True, injected_restored=True, nested_restore=True,
                uv_conflict=True, material_conflict=True, plain_near=True, stale_refused=True)


def run(root):
    path = root / "baseline.blend"
    uid, peer, plain = build(path)
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = state()
    check(target(uid).data == target(peer).data and target(uid).data.users == 2, "shared baseline")
    original = verify(uid)
    check(verify(peer) == original, "peer baseline")
    single = exercise(before, uid, peer, success(bt.plan_single_user(uid=uid)), False)
    weld = exercise(before, uid, peer, success(bt.plan_weld(uid=uid, epsilon=1e-6)), True)
    guards = protection(before, uid, peer, plain)
    check(single == original and state() == before and digest(path) == fingerprint, "final restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  original=original, single_user=single, weld=weld, shared_owners=2, uv_layers=2,
                  shape_value=0.5, preview_restored=True, restored=True, guards=guards,
                  material_slots=2, vertex_groups=1, pinned_corners=1, active_attribute="Thickness")
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_REPAIR=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
