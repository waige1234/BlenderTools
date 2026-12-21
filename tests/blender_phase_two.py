"""独立工厂后台验收。由 tools/run_blender_test.py 启动，不打开外部作品。"""

import json
import os
from pathlib import Path
import sys


def create(name, points, faces, edges=()):
    mesh = bpy.data.meshes.new(name + "_Data")
    mesh.from_pydata(points, edges, faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def build(path):
    square = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)]
    box = create("BT_Box", square + [(x, y, 1) for x, y, z in square],
                 [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                  (2, 3, 7, 6), (3, 0, 4, 7)])
    # 三个面共用一条边，另有一条零长线框边、两个孤点和两对重合顶点。
    defect = create("BT_Open", [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1),
                                (3, 0, 0), (3, 0, 0), (0, 0, 0), (10, 0, 0)],
                    [(0, 1, 2), (1, 0, 3), (0, 1, 4)], [(5, 6)])
    # 两个闭合四面体只共用一个顶点，所有边都恰有两个邻面。
    shells = create("BT_Shells", [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1),
                                  (-1, 0, 0), (0, -1, 0), (0, 0, -1)],
                    [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3),
                     (0, 4, 5), (0, 6, 4), (0, 5, 6), (4, 6, 5)])
    obj = create("BT_Sheet", square, [(0, 1, 2), (0, 2, 3)])
    mesh = obj.data
    mesh.materials.append(bpy.data.materials.new("BT_Slot"))
    next(edge for edge in mesh.edges if set(edge.vertices) == {0, 2}).use_seam = True
    # 同一条边有接缝标记，两层的实际面角坐标却分别断开和连续。
    for name, coords in (
        ("Split", [(0, 0), (0.25, 0), (0.25, 0.25), (0.5, 0), (0.75, 0.25), (0.5, 0.25)]),
        ("Joined", [square[i][:2] for i in (0, 1, 2, 0, 2, 3)]),
    ):
        layer = mesh.uv_layers.new(name=name)
        for point, uv in zip(layer.uv, coords, strict=True):
            point.vector = uv
    mesh.uv_layers.active_index = 0
    mesh.update()
    twin = bpy.data.objects.new("BT_Shared", mesh)
    bpy.context.scene.collection.objects.link(twin)
    obj.location, obj.scale = (1, -2, 4), (2, 3, 0.5)
    mod = obj.modifiers.new("BT_Repeat", "ARRAY")
    mod.count = 2
    mod.use_relative_offset = mod.use_merge_vertices = False
    mod.use_constant_offset = True
    mod.constant_offset_displace = (2, 0, 0)
    view = bpy.context.view_layer
    view.update()
    for item in view.objects:
        item.select_set(item == obj)
    view.objects.active = obj
    view.update()
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe destination")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return [x.session_uid for x in (obj, twin, box, defect, shells)]


def audit():
    """记录当前上下文中的注册与 poll 结果，不执行候选建模操作。"""
    rows = {}
    for name in ("mesh.extrude_region_move", "mesh.remove_doubles", "mesh.normals_make_consistent",
                 "mesh.delete", "mesh.mark_seam", "object.modifier_add", "object.modifier_move_to_index",
                 "object.modifier_apply", "curve.subdivide", "uv.unwrap", "uv.pack_islands",
                 "sculpt.brush_stroke", "object.voxel_remesh"):
        group, attr = name.split(".")
        op = getattr(getattr(bpy.ops, group), attr)
        try:
            op.get_rna_type()
        except (KeyError, RuntimeError):
            rows[name] = None
        else:
            rows[name] = op.poll()
    return rows


def state():
    result = snapshot()
    result["detail"] = {
        m.session_uid: (
            sorted((tuple(sorted(e.vertices)), e.use_seam) for e in m.edges),
            [(tuple(f.vertices), f.material_index) for f in m.polygons],
            [slot.session_uid if slot else None for slot in m.materials],
            m.uv_layers.active_index, [(u.name, [tuple(p.vector) for p in u.uv]) for u in m.uv_layers],
        ) for m in bpy.data.meshes
    }
    mod, = bpy.context.active_object.modifiers
    result["array"] = (mod.type, mod.count, mod.show_viewport, mod.use_relative_offset,
                       mod.use_merge_vertices, mod.use_constant_offset, tuple(mod.constant_offset_displace))
    return result


def edit_state(bm):
    uv = bm.loops.layers.uv
    return (
        [(v.index, tuple(v.co), v.select, v.hide) for v in bm.verts],
        [(e.index, tuple(v.index for v in e.verts), e.select, e.hide, e.seam) for e in bm.edges],
        [(f.index, f.material_index, f.select, f.hide,
          [(l.vert.index, [tuple(l[uv[k]].uv) for k in uv.keys()]) for l in f.loops]) for f in bm.faces],
        uv.active.name, bpy.data.is_dirty, bpy.context.mode,
    )


def bounds(coords):
    axes = list(zip(*coords))
    return {"min": list(map(min, axes)), "max": list(map(max, axes))}


def measure(source, expected, max_x):
    fields = ["vertices", "edges", "polygons", "loops", "triangles", "uv_layers", "slots", "source",
              "bounds", "world_bounds"]
    data = success(bt.mesh(source=source, fields=fields))
    obj = bpy.context.active_object
    if source == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        coords = [v.co.copy() for v in bm.verts]
        direct = [len(coords), len(bm.edges), len(bm.faces), sum(len(f.loops) for f in bm.faces)]
    else:
        if source == "EVALUATED":
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            check(evaluated.is_evaluated and evaluated.original == obj, "evaluated identity")
            obj = evaluated
        m = obj.data
        coords = [v.co.copy() for v in m.vertices]
        direct = [len(coords), len(m.edges), len(m.polygons), len(m.loops)]
    check([data[k] for k in fields[:4]] == direct == expected, (source, data, direct))
    check(data["triangles"] == expected[2], "triangle tessellation")
    check(data["source"] == source and data["uv_layers"] == 2 and data["slots"] == 1, data)
    check(data["bounds"] == bounds(coords), data)
    check(data["world_bounds"] == bounds([obj.matrix_world @ p for p in coords]), data)
    check(data["world_bounds"]["max"][0] == max_x, data)
    topo = success(bt.topology(source=source))
    uv = success(bt.uv(source=source, layer="Split"))
    names = success(bt.uv(source=source, fields=["layer", "layer_names"], limit=1))
    check(names == {"layer": "Split", "layer_names": ["Split"], "uv_layers": 2,
                    "layers_truncated": True}, names)
    basis = "ITERATION" if source == "EDIT" else "MESH"
    check(uv["index_basis"] == topo["index_basis"] == basis, (uv, topo))
    check(topo["isolated_vertices"]["indices"] == ([4] if source == "EDIT" else []), topo)
    copies = 2 if source == "EVALUATED" else 1
    check(topo["boundary_edges"]["count"] == 4 * copies, topo)
    check(topo["isolated_vertices"]["count"] == int(source == "EDIT"), topo)
    check(not topo["winding_conflicts"]["count"] and not topo["invalid_materials"]["count"], topo)
    check(uv["marked_seams"]["count"] == uv["split_edges"]["count"] == copies, uv)
    check(uv["split_vertices"]["count"] == uv["islands"] == 2 * copies, uv)
    check(uv["bounds"] == {"min": [0, 0], "max": [0.75, 0.25]}, uv)
    return dict(data, boundary=topo["boundary_edges"]["count"], islands=uv["islands"],
                splits=uv["split_edges"]["count"], isolated=topo["isolated_vertices"]["count"])


def extra_cases(target, twin, box, defect, shells):
    owners = success(bt.mesh(uid=target))
    check(owners["shared"] and {r["uid"] for r in owners["objects"]["items"]} == {target, twin}, owners)
    other = success(bt.mesh(uid=twin, source="EVALUATED"))
    check(other["vertices"] == 4 and other["polygons"] == 2, other)
    check(other["data_uid"] == owners["data_uid"] and other["shared"] and other["users"] == 2, other)
    joined = success(bt.uv(layer="Joined"))
    check(joined["islands"] == 1 and joined["marked_seams"]["count"] == 1
          and not joined["split_edges"]["count"], joined)
    cube = success(bt.topology(uid=box))
    check(success(bt.mesh(uid=box, fields=["triangles"]))["triangles"] == 12, "box tessellation")
    for field in ("non_manifold_edges", "invalid_normals", "winding_conflicts", "boundary_edges"):
        check(cube[field]["count"] == 0, cube)
    fans = success(bt.topology(uid=shells))
    check(fans["disconnected_vertices"]["indices"] == [0] and not fans["non_manifold_edges"]["count"], fans)
    broken = success(bt.topology(uid=defect, limit=1))
    findings = {"isolated_vertices": 2, "duplicate_vertices": 2, "short_edges": 1,
                "wire_edges": 1, "boundary_edges": 6, "multi_face_edges": 1, "non_manifold_edges": 8}
    for field, count in findings.items():
        issue = broken[field]
        check(issue["count"] == count and len(issue["indices"]) == 1
              and issue["truncated"] == (count > 1), issue)
    for source in ("ORIGINAL", "EVALUATED"):
        missing = success(bt.uv(uid=box, source=source))
        check(missing["layer"] is None and missing["bounds"] is None, missing)
        failure(bt.uv(source=source, layer="Absent"), "UV_LAYER_NOT_FOUND")
    for query in (bt.mesh, bt.topology, bt.uv):
        failure(query(source="EDIT"), "WRONG_MODE")
    return {"closed_boundary": 0, "open": findings, "shared_owners": 2, "joined_islands": 1,
            "disconnected_vertices": fans["disconnected_vertices"]["indices"]}


def edit_case(target, box):
    check(bpy.context.active_object.session_uid == target and bpy.ops.object.mode_set.poll(), "edit poll")
    def bare_object():
        return next(o for o in bpy.context.view_layer.objects if o.session_uid == box)

    check(not bare_object().select_get(), "box selection")
    bare_object().select_set(True)
    try:
        check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter edit")
        edit_poll = audit()
        # 同时编辑另一个没有 UV 的网格，按 UID 读取时不能转向活动网格。
        bare = bmesh.from_edit_mesh(bare_object().data)
        check(len(bare.loops.layers.uv) == 0, "unexpected box UV")
        missing = success(bt.uv(uid=box, source="EDIT"))
        check(missing["layer"] is None and len(bare.loops.layers.uv) == 0, "created UV layer")
        del bare
        bm = bmesh.from_edit_mesh(bpy.context.edit_object.data)
        check(bm.is_wrapped and bm.is_valid, "live edit mesh")
        initial = edit_state(bm)
        # 故意不刷新到 Mesh。编辑顶点的 index 不能当作连续数组序号。
        added = bm.verts.new((5, 0, 1))
        added.index = 127
        try:
            before = edit_state(bm)
            report = measure("EDIT", [5, 5, 2, 6], 11)
            for query in (bt.mesh, bt.topology, bt.uv):
                for source in ("ORIGINAL", "EVALUATED"):
                    failure(query(source=source), "WRONG_MODE")
            failure(bt.uv(source="EDIT", layer="Absent"), "UV_LAYER_NOT_FOUND")
            check(bm.is_valid and added.is_valid and edit_state(bm) == before, "read altered BMesh")
        finally:
            check(bm.is_valid and added.is_valid and tuple(added.co) == (5, 0, 1)
                  and not added.link_edges, "edit restore conflict")
            bm.verts.remove(added)
        check(edit_state(bm) == initial, "local restoration")
        del bm, added
    finally:
        check(bpy.context.active_object.session_uid == target and bpy.ops.object.mode_set.poll(), "mode guard")
        if bpy.context.mode == "EDIT_MESH":
            check(bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave edit")
        bare_object().select_set(False)
        bpy.context.view_layer.update()
    return report, edit_poll


def run(root):
    path = root / "baseline.blend"
    ids = build(path)
    fingerprint = digest(path)
    before, dirty = state(), bpy.data.is_dirty
    object_poll = audit()
    original = measure("ORIGINAL", [4, 5, 2, 6], 3)
    evaluated = measure("EVALUATED", [8, 10, 4, 12], 7)
    result = extra_cases(*ids)
    check(state() == before and bpy.data.is_dirty == dirty, "object-mode query side effects")
    edit, edit_poll = edit_case(ids[0], ids[2])
    check(state() == before and digest(path) == fingerprint, "restore or file mismatch")
    check(measure("ORIGINAL", [4, 5, 2, 6], 3) == original, "original repeat")
    check(measure("EVALUATED", [8, 10, 4, 12], 7) == evaluated and state() == before, "evaluated repeat")
    check(bpy.data.is_dirty == dirty, "unexpected dirty flag")
    result.update(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  operator_poll={"OBJECT": object_poll, "EDIT_MESH": edit_poll},
                  boolean_operations=[i.identifier for i in bpy.types.BooleanModifier.bl_rna.properties[
                      "operation"].enum_items],
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  original=original, evaluated=evaluated, edit=edit, restored=True,
                  edit_indices_unchanged=True, multi_edit=True, missing_uv_unchanged=True, repeat_equal=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_PHASE_TWO=" + encoded, flush=True)


if __name__ == "__main__":
    import bmesh
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
