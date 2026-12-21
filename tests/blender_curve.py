"""在独立工厂后台验证传统曲线。逐点核对原件、共享对照和实际求值边。"""

import json
from math import dist, fsum, isclose
import os
from pathlib import Path
import sys
from unittest.mock import patch


POLY = [(0, 0, 0), (3, 0, 0), (3, 4, 0)]
MOVED = [(0, 0, 0), (0, 4, 0), (3, 4, 0)]
# 每行按左手柄、控制点、右手柄排列。闭合回程走下方弧线。
BEZIER = [((1, -1, 0), (0, 0, 0), (1, 0, 0)),
          ((2, 0, 0), (3, 0, 0), (2, -1, 0))]
LOCATION = (10, -2, 1)


def target(uid):
    return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)


def build(path):
    def link(name, curve, scale=(1, 1, 1)):
        obj = bpy.data.objects.new(name, curve)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = LOCATION
        obj.scale = scale
        return obj

    def curve(name):
        data = bpy.data.curves.new(name, "CURVE")
        data.dimensions = "3D"
        data.resolution_u = 4
        return data

    bezier = curve("BT_Bezier")
    spline = bezier.splines.new("BEZIER")
    spline.bezier_points.add(1)
    spline.resolution_u = 4
    for point, (left, co, right) in zip(spline.bezier_points, BEZIER, strict=True):
        point.handle_left_type = point.handle_right_type = "FREE"
        point.co = co
        point.handle_left, point.handle_right = left, right
    spline.bezier_points[0].radius = 0.75
    spline.bezier_points[1].tilt = 0.25
    spline.bezier_points[1].select_right_handle = True
    bezier.materials.append(bpy.data.materials.new("BT_CurveMaterial"))
    obj = link("BT_Bezier", bezier, (2, 3, 1))
    peer = link("BT_BezierPeer", bezier)

    poly = curve("BT_Poly")
    line = poly.splines.new("POLY")
    line.points.add(2)
    for point, co in zip(line.points, POLY, strict=True):
        point.co = (*co, 1)
    line.points[1].radius = 0.5
    line.points[1].select = True
    path_obj = link("BT_Poly", poly, (2, 1, 1))
    blank = link("BT_Blank", curve("BT_Blank"))
    auto = link("BT_Auto", bezier.copy())
    p = auto.data.splines[0].bezier_points[0]
    p.handle_left_type = p.handle_right_type = "AUTO"
    keyed = link("BT_Keyed", poly.copy())
    keyed.shape_key_add(name="Basis", from_mix=False)
    keyed.shape_key_add(name="Lift", from_mix=False)
    tube = link("BT_Mixed", bezier.copy())
    tube.data.bevel_depth = 0.125
    tube.data.bevel_resolution = 1
    extra = tube.data.splines.new("POLY")
    extra.points.add(2)
    for p, (x, y, z) in zip(extra.points, POLY, strict=True):
        p.co = (x, y + 5, z, 0.75)
    layer = bpy.context.view_layer
    layer.update()
    for item in layer.objects:
        item.select_set(item == blank)
    layer.objects.active = blank
    layer.update()
    check(not obj.select_get() and not path_obj.select_get() and bezier.users == 2, "baseline owners")
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return [o.session_uid for o in (obj, peer, path_obj, blank, auto, keyed, tube)]


def controls(data):
    def rows(s):
        if s.type == "BEZIER":
            return [(tuple(p.handle_left), tuple(p.co), tuple(p.handle_right), p.handle_left_type,
                     p.handle_right_type, p.select_control_point, p.select_left_handle,
                     p.select_right_handle, p.hide, p.radius, p.tilt) for p in s.bezier_points]
        return [(tuple(p.co), p.select, p.hide, p.radius, p.tilt) for p in s.points]

    return [(s.type, s.use_cyclic_u, s.resolution_u, s.material_index, rows(s)) for s in data.splines]


def state():
    return dict(snapshot(), curves={d.session_uid: (d.users, d.dimensions, d.resolution_u, controls(d),
                                                     [m.session_uid for m in d.materials])
                                    for d in bpy.data.curves},
                keys=sorted((k.session_uid, k.user.session_uid) for k in bpy.data.shape_keys),
                materials=sorted((m.session_uid, m.users) for m in bpy.data.materials))


def bezier_samples(height=0, anchor=0, closed=False):
    # 两端锚点的横坐标相差 3，按三次贝塞尔基函数独立计算每个采样点。
    ts = [i / 4 for i in range(5)]
    points = [(3*t, anchor*(1-t)**3 + 3*(height+anchor)*t*(1-t)**2, 0) for t in ts]
    if closed:
        points.extend((3-3*t, -3*t*(1-t), 0) for t in ts[1:-1])
    return points


def near(a, b):
    return isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def verify(uid, report, expected, closed=False):
    """不用库内快照计算期望值。独立从求值对象取临时网格，按坐标验证连边。"""
    obj = target(uid)
    graph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(graph)
    check(owner.is_evaluated and owner.original == obj, "evaluated identity")
    mesh = owner.to_mesh(depsgraph=graph)
    check(mesh is not None, "evaluated curve mesh")
    try:
        points = [tuple(v.co) for v in mesh.vertices]
        world = [tuple(owner.matrix_world @ v.co) for v in mesh.vertices]
        edges = [tuple(e.vertices) for e in mesh.edges]
        check(len(mesh.polygons) == report["polygons"] == 0, report)
    finally:
        owner.to_mesh_clear()
    size = len(expected)
    pairs = [(i, (i + 1) % size) for i in range(size if closed else size - 1)]
    check(len(points) == report["vertices"] == size and len(edges) == report["edges"] == len(pairs),
          (points, edges, report))
    order = [min(range(size), key=lambda i: dist(p, expected[i])) for p in points]
    check(sorted(order) == list(range(size)) and all(dist(p, expected[i]) < 1e-6
                                                     for p, i in zip(points, order)), (points, expected))
    check({frozenset((order[a], order[b])) for a, b in edges} == set(map(frozenset, pairs)), edges)
    for coords, prefix in ((points, ""), (world, "world_")):
        length = fsum(dist(coords[a], coords[b]) for a, b in edges)
        check(near(report[prefix+"length"], length), (report, length))
        bounds = report[prefix+"bounds"]
        for key, func in (("min", min), ("max", max)):
            values = [func(axis) for axis in zip(*coords)]
            check(all(near(a, b) for a, b in zip(bounds[key], values, strict=True)), (bounds, values))
    return {key: report[key] for key in ("vertices", "edges", "length", "world_length", "bounds")}


def read_cases(uid, poly, blank, auto, keyed):
    empty = success(bt.curve())
    check(empty["uid"] == blank and not empty["items"] and not empty["total"], empty)
    failure(bt.curve_points(uid=blank), "INDEX_OUT_OF_RANGE")
    summary = success(bt.curve(uid=uid))
    item, = summary["items"]
    check(summary["shared"] and summary["owner_total"] == 2 and item["type"] == "BEZIER"
          and item["points"] == 2 and not item["cyclic"] and item["control_length"] == 3, summary)
    for i in range(2):
        row = success(bt.curve_points(uid=uid, offset=i, limit=1))
        p, = row["items"]
        check(row["total"] == 2 and row["next_offset"] == (1 if not i else None), row)
        check(p["index"] == i and p["handle_left_type"] == p["handle_right_type"] == "FREE"
              and tuple(p["co"]) == BEZIER[i][1] and tuple(p["handle_right"]) == BEZIER[i][2]
              and p["handle_left_used"] == bool(i) and p["handle_right_used"] == (i == 0)
              and near(p["handle_left_length"], dist(*BEZIER[i][:2])), p)
    line = success(bt.curve_points(uid=poly))
    check(line["total"] == 3 and all(p["handle_left"] is None for p in line["items"]), line)
    for obj, args in ((auto, {"handle_right": [1, 1, 0]}), (keyed, {"co": [0, 1, 0]}),
                      (poly, {"handle_left": [0, 1, 0]})):
        plan = success(bt.plan_curve_edit(uid=obj, spline=0, point=0, **args))
        check(plan["status"] == "BLOCKED" and not plan["ready"], plan)
        failure(bt.model(plan=plan), "CURVE_BLOCKED")
    noop = success(bt.plan_curve_edit(uid=poly, spline=0, cyclic=False))
    check(noop["status"] == "NO_CHANGE", noop)
    failure(bt.model(plan=noop), "NO_CHANGE")
    missing = success(bt.curve(uid=blank, fields=["evaluated"]))["evaluated"]
    check(not missing["available"] and missing["vertices"] == missing["edges"] == 0, missing)


def fault_cases(plan, before):
    from dataclasses import replace

    from BlenderTools import _core, _curve_edit

    attach = _curve_edit._attach
    for code in ("CHANGE_FAILED", "TIMEOUT"):
        with patch.object(_core, "monotonic", return_value=0) as clock:
            def interrupt(obj, data):
                attach(obj, data)
                if code == "CHANGE_FAILED":
                    raise RuntimeError("interrupt after attach")
                clock.return_value = 6

            with patch.object(_curve_edit, "_attach", side_effect=interrupt):
                failed = bt.model(plan=plan, keep=True)
                failure(failed, code)
                check(failed["error"]["details"]["restored"] and state() == before, code)

    def missing(bpy, layer, obj):
        if obj.data.session_uid != plan["data_uid"]:
            return {"available": False}
        return _curve_edit.measure(bpy, layer, obj)

    transaction = replace(_curve_edit._TRANSACTION, measure=missing)
    with patch.object(_curve_edit, "_TRANSACTION", transaction):
        failed = bt.model(plan=plan, keep=True)
        failure(failed, "EVALUATION_UNAVAILABLE")
        check(failed["error"]["details"]["restored"] and state() == before, "missing evaluation")

    # 尚未挂接的副本出现意外内容，不可凭零用户计数直接删除。
    read = _curve_edit.snapshot
    changed = []

    def intervene(data):
        if not data.users:
            data.splines[0].bezier_points[0].radius = 0.375
            changed.append((data.session_uid, data.as_pointer()))
        return read(data)

    with patch.object(_curve_edit, "snapshot", side_effect=intervene):
        failed = bt.model(plan=plan)
        failure(failed, "RESTORE_CONFLICT")
    error = failed["error"]["details"]
    orphan = next(d for d in bpy.data.curves if d.session_uid == error["copy_uid"])
    check(not error["restored"] and changed == [(orphan.session_uid, orphan.as_pointer())]
          and orphan.splines[0].bezier_points[0].radius == 0.375 and not orphan.users
          and not bpy.data.user_map(subset=[orphan])[orphan], "detached copy was lost")
    bpy.data.curves.remove(orphan, do_unlink=False)
    check(state() == before, "fixture cleanup")


def geometry(uid):
    return success(bt.curve(uid=uid, fields=["evaluated"]))["evaluated"]


def exercise_bezier(uid, peer, before):
    plan = success(bt.plan_curve_edit(uid=uid, spline=0, point=0, handle_right=[1, 1, 0]))
    check(plan["ready"] and plan["shared"] and state() == before, plan)
    original = verify(uid, plan["before"], bezier_samples())
    check(near(original["length"], 3) and near(original["world_length"], 6), original)
    ref = controls(target(peer).data)
    preview = success(bt.model(plan=plan))
    check(preview["restored"] and preview["geometry_changed"] and state() == before, preview)
    fault_cases(plan, before)

    kept = success(bt.model(plan=plan, keep=True))
    check(kept["after"] == preview["after"] == geometry(uid) and kept["geometry_changed"], kept)
    check(target(uid).data != target(peer).data and target(uid).data.users == target(peer).data.users == 1,
          "independent curves")
    check(controls(target(peer).data) == ref, "shared original changed")
    verify(peer, geometry(peer), bezier_samples())
    expected = controls(target(peer).data)
    first = expected[0][-1][0]
    expected[0][-1][0] = (*first[:2], (1, 1, 0), *first[3:])
    check(controls(target(uid).data) == expected, "non-target control data changed")
    check(list(target(peer).data.materials) == list(target(uid).data.materials), "material changed")
    edited = verify(uid, kept["after"], bezier_samples(height=1))
    check(edited["length"] > original["length"] and near(edited["bounds"]["max"][1], 0.421875), edited)
    row = success(bt.curve(uid=uid))["items"][0]
    check(row["control_length"] == 3 and row["handle_types"] == {"FREE": 4}, row)
    failure(bt.model(plan=plan), "STALE_PLAN")
    second = success(bt.plan_curve_edit(uid=uid, spline=0, point=0, co=[0, 1, 0]))
    check(not second["shared"] and second["ready"], second)
    nested = success(bt.model(plan=second, keep=True))
    p = target(uid).data.splines[0].bezier_points[0]
    check(tuple(p.co) == (0, 1, 0) and tuple(p.handle_left) == (1, 0, 0)
          and tuple(p.handle_right) == (1, 2, 0), "FREE handle motion")
    moved = verify(uid, nested["after"], bezier_samples(height=1, anchor=1))
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    success(bt.restore_model(token=nested["recovery"]))
    check(geometry(uid) == kept["after"], "nested geometry restoration")

    # 修改不参与当前线段的首入手柄。求值未变，恢复仍须保护原始控制数据。
    def start():
        return target(uid).data.splines[0].bezier_points[0]
    check(tuple(start().handle_left) == (1, -1, 0), "unexpected handle")
    start().handle_left = (1, -2, 0)
    bpy.context.view_layer.update()
    check(geometry(uid) == kept["after"], "unused handle affects open spline")
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    check(tuple(start().handle_left) == (1, -2, 0), "external edit lost")
    start().handle_left = (1, -1, 0)
    bpy.context.view_layer.update()
    success(bt.restore_model(token=kept["recovery"]))
    failure(bt.restore_model(token=kept["recovery"]), "UNKNOWN_RECOVERY")
    check(state() == before and geometry(uid) == plan["before"], "bezier restore")

    closure = success(bt.plan_curve_edit(uid=uid, spline=0, cyclic=True))
    ring = success(bt.model(plan=closure, keep=True))
    closed = verify(uid, ring["after"], bezier_samples(closed=True), True)
    points = success(bt.curve_points(uid=uid))
    check(points["cyclic"] and all(p["handle_left_used"] and p["handle_right_used"]
                                   for p in points["items"]), points)
    check(near(closed["bounds"]["min"][1], -0.75), closed)
    success(bt.restore_model(token=ring["recovery"]))
    check(state() == before and geometry(uid) == plan["before"], "bezier closure restoration")
    return dict(original=original, handle=edited, anchor=moved, closed=closed,
                shared_unchanged=True, unused_handle_conflict=True, stale_refused=True)


def exercise_poly(uid, before):
    plan = success(bt.plan_curve_edit(uid=uid, spline=0, point=1, co=MOVED[1]))
    check(plan["ready"] and not plan["shared"] and state() == before, plan)
    original = verify(uid, plan["before"], POLY)
    check(near(original["length"], 7) and near(original["world_length"], 10), original)
    preview = success(bt.model(plan=plan))
    check(preview["restored"] and state() == before, preview)
    kept = success(bt.model(plan=plan, keep=True))
    after = kept["after"]
    moved = verify(uid, after, MOVED)
    check(after == preview["after"] and kept["geometry_changed"] and original == moved
          and plan["before"]["geometry_id"] != after["geometry_id"], "same bounds and length")
    point = target(uid).data.splines[0].points[1]
    check(tuple(point.co) == (*MOVED[1], 1) and point.radius == 0.5 and point.select, "poly attributes")
    closure = success(bt.plan_curve_edit(uid=uid, spline=0, cyclic=True))
    ring = success(bt.model(plan=closure, keep=True))
    closed = verify(uid, ring["after"], MOVED, True)
    check(near(closed["length"], 12) and near(closed["world_length"], 10 + 52**0.5), closed)
    item = success(bt.curve(uid=uid))["items"][0]
    check(item["cyclic"] and item["control_length"] == 12 and item["endpoint_gap"] == 5
          and not item["coincident_endpoints"], item)
    success(bt.restore_model(token=ring["recovery"]))
    check(geometry(uid) == after and not target(uid).data.splines[0].use_cyclic_u, "poly open")
    success(bt.restore_model(token=kept["recovery"]))
    check(state() == before and geometry(uid) == plan["before"], "poly restore")
    return dict(original=original, moved=moved, closed=closed, same_bounds_geometry_changed=True)


def exercise_mixed(uid, before):
    page = success(bt.curve(uid=uid, fields=["items", "evaluated"], offset=1, limit=1))
    check(page["total"] == 2 and page["items"][0]["type"] == "POLY", page)
    first = controls(target(uid).data)[0]
    plan = success(bt.plan_curve_edit(uid=uid, spline=1, point=1, co=[2, 6, 0]))
    check(plan["ready"] and page["evaluated"] == plan["before"], plan)
    kept = success(bt.model(plan=plan, keep=True))
    check(kept["geometry_changed"] and kept["after"] == geometry(uid), kept)
    for table in (kept["before"], kept["after"]):
        check(table["polygons"] > 0 and table["length"] is None and table["world_length"] is None, table)
    data = target(uid).data
    check(controls(data)[0] == first and tuple(data.splines[1].points[1].co) == (2, 6, 0, 0.75),
          "non-target spline or fourth coordinate")
    success(bt.restore_model(token=kept["recovery"]))
    check(state() == before and geometry(uid) == plan["before"], "mixed restoration")
    return dict(polygons=kept["after"]["polygons"], length=kept["after"]["length"],
                other_spline_unchanged=True, weight=0.75, restored=True)


def run(root):
    from BlenderTools import _changes

    path = root / "baseline.blend"
    uid, peer, poly, blank, auto, keyed, tube = build(path)
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = state()
    read_cases(uid, poly, blank, auto, keyed)
    check(state() == before and bpy.data.is_dirty == dirty, "read-only state")
    bezier = exercise_bezier(uid, peer, before)
    line = exercise_poly(poly, before)
    mixed = exercise_mixed(tube, before)
    check(state() == before and not _changes._pending and digest(path) == fingerprint, "final restoration")
    check(bpy.data.is_dirty == dirty, "unexpected dirty flag")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  bezier=bezier, poly=line, blocked=["AUTO", "SHAPE_KEYS", "POLY_HANDLE"],
                  shared_owners=2, injected_restored=True, timeout_restored=True, nested_restored=True,
                  empty_unchanged=True, preview_restored=True, restored=True, mixed=mixed,
                  detached_preserved=True, missing_evaluation_restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_CURVE=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
