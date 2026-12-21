"""独立工厂后台验证多层 UV 岛、跨块统计、固定面角和副本恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


POINTS = [(x, y, 0) for y in range(2) for x in range(4)]
FACES = [(i, i + 1, i + 5, i + 4) for i in range(3)]
CORNERS = [POINTS[i][:2] for face in FACES for i in face]
BASE = [(x / 4, y / 2) for x, y in CORNERS]
OFFSET = [(0.75 + x / 2 - (2.5 if i >= 8 else 0), 0.25 + y / 2)
          for i, (x, y) in enumerate(CORNERS)]
# 与执行实现独立的预期值。围绕首角缩放 (0.5, 2)，转 90 度，再平移 (2.25, 1)。
MOVED = [(3 - y, 1.25 + x / 4) for x, y in CORNERS[:8]] + OFFSET[8:]
SCALED = [(x / 2, y / 2) for x, y in CORNERS]


def target(uid):
    return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)


def build(path):
    def link(name, mesh):
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    mesh = bpy.data.meshes.new("BT_Strip")
    mesh.from_pydata(POINTS, [], FACES)
    plain = link("BT_NoUV", mesh.copy())
    for name, coords in (("Base", BASE), ("Offset", OFFSET)):
        layer = mesh.uv_layers.new(name=name)
        for point, uv in zip(layer.uv, coords, strict=True):
            point.vector = uv
    mesh.uv_layers.active_index = 0
    mesh.uv_layers["Offset"].active_render = True
    mesh.uv_layers["Base"].pin_ensure().data[0].value = True
    mesh.uv_layers["Offset"].pin_ensure().data[8].value = True
    mesh.update()
    edit = link("BT_Edit", mesh.copy())
    mesh.materials.append(bpy.data.materials.new("BT_Material"))
    obj = link("BT_Target", mesh)
    obj.vertex_groups.new(name="Weight").add([0, 4], 0.25, "REPLACE")
    obj.shape_key_add(name="Basis", from_mix=False)
    lift = obj.shape_key_add(name="Lift", from_mix=False)
    lift.data[0].co.z, lift.value = 0.5, 0.5
    peer = link("BT_Peer", mesh)
    mod = obj.modifiers.new("BT_Array", "ARRAY")
    mod.count = 2
    mod.use_merge_vertices = False
    view = bpy.context.view_layer
    view.update()
    for item in view.objects:
        item.select_set(item == edit)
    view.objects.active = edit
    view.update()
    check(not obj.select_get() and not peer.select_get() and mesh.users == 2, "shared controls")
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return [o.session_uid for o in (obj, peer, plain, edit)]


def layers(mesh):
    return {layer.name: [tuple(p.vector) for p in layer.uv] for layer in mesh.uv_layers}


def attributes(mesh):
    return dict(
        uv=layers(mesh),
        settings=[(u.name, u.active, u.active_render, u.active_clone) for u in mesh.uv_layers],
        pins={a.name: [i for i, p in enumerate(a.data) if p.value]
              for a in mesh.attributes if a.name.startswith(".pn.")},
        points=[tuple(v.co) for v in mesh.vertices], faces=[tuple(p.vertices) for p in mesh.polygons],
        edges=sorted((tuple(sorted(e.vertices)), e.use_seam) for e in mesh.edges),
        slots=[m.session_uid if m else None for m in mesh.materials],
        materials=[p.material_index for p in mesh.polygons],
        weights=[[(g.group, g.weight) for g in v.groups] for v in mesh.vertices],
        keys=[(k.name, k.value, [tuple(p.co) for p in k.data]) for k in mesh.shape_keys.key_blocks]
        if mesh.shape_keys else [])


def state():
    return dict(snapshot(), details={m.session_uid: attributes(m) for m in bpy.data.meshes},
                keys={k.session_uid: k.user.session_uid for k in bpy.data.shape_keys},
                materials=sorted((m.session_uid, m.users) for m in bpy.data.materials))


def verify(uid, peer, original, base, offset):
    obj, control = target(uid), target(peer)
    mesh = obj.data
    check(mesh != control.data and mesh.users == control.data.users == 1, "mesh ownership")
    check(mesh.shape_keys != control.data.shape_keys and mesh.shape_keys.user == mesh, "key ownership")
    check(attributes(control.data) == original, "shared original changed")
    check(attributes(mesh) == dict(original, uv={"Base": base, "Offset": offset}), "copy mismatch")
    owner = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check(owner.is_evaluated and owner.original == obj and owner.data.vertices[0].co.z == 0.25,
          "evaluated shape")
    check(layers(owner.data) == {"Base": base * 2, "Offset": offset * 2}, "evaluated UV")


def tiles(row):
    check(row["tiles_complete"] and row["tile_count"] == len(row["tiles"]), row)
    return sorted((t["u"], t["v"], t["udim"]) for t in row["tiles"])


def inspect(uid, moved=False):
    result = success(bt.uv_islands(uid=uid, layer="Offset"))
    a, b = result["items"]
    check(result["total"] == 2 and result["pinned_loops"]["indices"] == [8], result)
    check((a["id"], a["faces"], a["loops"], a["area"]) == (0, 2, 8, 0.5), a)
    check((b["id"], b["faces"], b["loops"], b["area"]) == (2, 1, 4, 0.25), b)
    check(not a["pinned_loops"]["count"] and b["pinned_loops"]["indices"] == [8], result)
    bounds = {"min": [2, 1.25], "max": [3, 1.75]} if moved else {"min": [0.75, 0.25], "max": [1.75, 0.75]}
    expected = [(2, 1, 1013)] if moved else [(0, 0, 1001), (1, 0, 1002)]
    check(a["bounds"] == bounds and tiles(a) == expected and a["cross_tile"] == (not moved), a)
    check(tiles(b) == [(-1, 0, None)] and not b["cross_tile"]
          and tiles(result) == tiles(b) + expected, result)
    check(result["cross_tile_islands"] == result["cross_tile_faces"] == int(not moved), result)
    return dict(bounds=bounds, tiles=result["tiles"], cross_tile_faces=result["cross_tile_faces"],
                islands=[a["id"], b["id"]], pinned=result["pinned_loops"]["indices"])


def read_cases(uid, plain):
    base = success(bt.uv_islands(uid=uid))
    check(base["layer"] == "Base" and base["total"] == 1 and base["pinned_loops"]["indices"] == [0], base)
    for i in (0, 1):
        page = success(bt.uv_islands(uid=uid, layer="Offset", offset=i, limit=1))
        check(page["total"] == 2 and [item["id"] for item in page["items"]] == [i * 2]
              and page["next_offset"] == (1 if not i else None) and page["tile_count"] == 3, page)
    per_tile = []
    for i in range(3):
        summary = success(bt.uv_islands(uid=uid, layer="Offset", tile_offset=i, limit=1, fields=["tiles"]))
        check(summary["tiles_complete"] and summary["tile_count"] == 3
              and summary["next_tile_offset"] == (i + 1 if i < 2 else None), summary)
        t, = summary["tiles"]
        per_tile.append((t["udim"], t["faces"], t["islands"]))
    check(per_tile == [(None, 1, 1), (1001, 1, 1), (1002, 2, 1)], per_tile)
    for source in ("ORIGINAL", "EVALUATED"):
        blank = success(bt.uv_islands(uid=plain, source=source))
        check(blank["layer"] is None and not blank["items"] and blank["total"] == 0, blank)
        failure(bt.uv_islands(uid=plain, layer="Offset", source=source), "UV_LAYER_NOT_FOUND")
    evaluated = success(bt.uv_islands(uid=uid, layer="Offset", source="EVALUATED"))
    check(evaluated["total"] == 4 and evaluated["cross_tile_faces"] == 2
          and evaluated["tile_count"] == 3, evaluated)
    check([(t["faces"], t["islands"]) for t in evaluated["tiles"]] == [(2, 2), (2, 2), (4, 2)],
          evaluated)
    failure(bt.plan_uv_transform(uid=plain, layer="Base", islands=[0]), "UV_LAYER_NOT_FOUND")
    failure(bt.plan_uv_transform(uid=uid, layer="Offset", islands=[1]), "UV_ISLAND_NOT_FOUND")
    return evaluated["total"]


def edit_case(uid):
    """在专用对象的借用 BMesh 修改一角，不刷新原始 Mesh。"""
    check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "edit poll")
    try:
        check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter edit")
        bm = bmesh.from_edit_mesh(target(uid).data)
        check(bm.is_valid and bm.is_wrapped, "edit identity")
        layer = bm.loops.layers.uv["Base"]
        def current():
            return [(tuple(l[layer].uv), l[layer].pin_uv, l.vert.select, l.face.select)
                    for face in bm.faces for l in face.loops]
        initial = current()
        corner = list(bm.faces)[1].loops[0]
        corner[layer].uv.x += 0.125
        try:
            before = current()
            edit = success(bt.uv_islands(uid=uid, source="EDIT", layer="Base"))
            check([r["id"] for r in edit["items"]] == [0, 1] and edit["pinned_loops"]["indices"] == [0], edit)
            failure(bt.uv_islands(uid=uid), "WRONG_MODE")
            failure(bt.plan_uv_transform(uid=uid, layer="Base", islands=[0], translate=[1, 0]), "WRONG_MODE")
            check(current() == before and bpy.context.mode == "EDIT_MESH", "query changed edit mesh")
        finally:
            check(bm.is_valid and corner.is_valid and tuple(corner[layer].uv) == (0.375, 0), "edit conflict")
            corner[layer].uv = initial[4][0]
        check(current() == initial, "edit restoration")
        del corner, layer, bm
    finally:
        check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "mode guard")
        if bpy.context.mode == "EDIT_MESH":
            check(bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave edit")
        bpy.context.view_layer.update()
    return edit["total"]


def exercise(uid, peer, before):
    from BlenderTools import _changes, _core, _mesh_edit

    original = attributes(target(peer).data)
    check(original["uv"] == dict(Base=BASE, Offset=OFFSET)
          and original["pins"] == {".pn.Base": [0], ".pn.Offset": [8]}, original)
    def plan(ids, **kwargs):
        return success(bt.plan_uv_transform(uid=uid, layer="Offset", islands=ids, **kwargs))

    blocked = plan([0, 2], translate=[1, 0], limit=1)
    check(blocked["status"] == "BLOCKED" and blocked["conflicts"]["pinned_loops"]["indices"] == [8], blocked)
    failure(bt.model(plan=blocked), "REPAIR_BLOCKED")
    join = plan([0], translate=[-2.5, 0])
    check(join["status"] == "BLOCKED", join)
    failure(bt.model(plan=join), "REPAIR_BLOCKED")
    noop = plan([0], translate=[0, 0])
    check(noop["status"] == "NO_CHANGE", noop)
    failure(bt.model(plan=noop), "NO_CHANGE")
    request = plan([0], pivot=[0.75, 0.25], scale=[0.5, 2], rotation=90, translate=[2.25, 1])
    check(request["ready"] and request["shared"] and request["changed_loops"] == 8, request)
    check(request["uv_before"]["tile_count"] == 2 and request["uv_after"]["tile_count"] == 1, request)
    check(state() == before, "preflight altered scene")
    preview = success(bt.model(plan=request))
    check(preview["restored"] and preview["changed_loops"] == 8 and state() == before, "preview restoration")
    attach = _mesh_edit._attach
    def interrupt(obj, mesh):
        attach(obj, mesh)
        raise RuntimeError("interrupt after attach")
    with patch.object(_mesh_edit, "_attach", side_effect=interrupt):
        failed = bt.model(plan=request, keep=True)
        failure(failed, "CHANGE_FAILED")
        check(failed["error"]["details"]["restored"] and state() == before, "fault restoration")
    with patch.object(_core, "monotonic", return_value=0) as clock:
        def expire(obj, mesh):
            attach(obj, mesh)
            clock.return_value = 6
        with patch.object(_mesh_edit, "_attach", side_effect=expire):
            failed = bt.model(plan=request, keep=True)
            failure(failed, "TIMEOUT")
            check(failed["error"]["details"]["restored"] and state() == before, "timeout restoration")
    first = success(bt.model(plan=request, keep=True))
    check(first["changed_loops"] == 8 and not first["geometry_changed"] and first["attributes_verified"]
          and first["uv_before"] == request["uv_before"] and first["uv_after"] == request["uv_after"], first)
    verify(uid, peer, original, BASE, MOVED)
    after = inspect(uid, True)
    failure(bt.model(plan=request), "STALE_PLAN")
    # 在另一层整体缩放，固定点恰在枢轴上，不移动。
    nested = success(bt.plan_uv_transform(uid=uid, layer="Base", islands=[0], pivot=[0, 0], scale=[2, 1]))
    check(nested["ready"] and not nested["shared"] and nested["changed_loops"] == 10, nested)
    second = success(bt.model(plan=nested, keep=True))
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    verify(uid, peer, original, SCALED, MOVED)
    check(inspect(uid, True) == after, "other layer changed")
    scaled = success(bt.uv_islands(uid=uid, layer="Base"))
    check(tiles(scaled) == [(0, 0, 1001), (1, 0, 1002)], scaled)
    success(bt.restore_model(token=second["recovery"]))
    verify(uid, peer, original, BASE, MOVED)
    # 外部添加固定点，拒绝使用过期计划或恢复覆盖现场。
    target(uid).data.attributes[".pn.Base"].data[1].value = True
    failure(bt.model(plan=nested), "STALE_PLAN")
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    check(target(uid).data.attributes[".pn.Base"].data[1].value, "external pin lost")
    target(uid).data.attributes[".pn.Base"].data[1].value = False
    bpy.context.view_layer.update()
    success(bt.restore_model(token=first["recovery"]))
    failure(bt.restore_model(token=first["recovery"]), "UNKNOWN_RECOVERY")
    check(state() == before and not _changes._pending, "retained restoration")
    return dict(offset=after, base_tiles=scaled["tiles"],
                changed_loops=[first["changed_loops"], second["changed_loops"]],
                pin_conflict=True, join_blocked=True, pin_pivot_preserved=True, injected_restored=True,
                stale_refused=True, shared_unchanged=True, nested_restored=True, timeout_restored=True)


def run(root):
    path = root / "baseline.blend"
    uid, peer, plain, edit = build(path)
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = state()
    original = inspect(uid)
    evaluated = read_cases(uid, plain)
    check(state() == before and bpy.data.is_dirty == dirty, "read-only state changed")
    effects = exercise(uid, peer, before)
    edited = edit_case(edit)
    check(state() == before and inspect(uid) == original and digest(path) == fingerprint,
          "final restoration")
    check(bpy.data.is_dirty == dirty, "unexpected dirty flag")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  original=original, effects=effects, evaluated_islands=evaluated, edit_islands=edited,
                  shared_owners=2, uv_layers=2, missing_uv_unchanged=True,
                  preview_restored=True, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_UV=" + encoded, flush=True)


if __name__ == "__main__":
    import bmesh
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
