"""独立工厂后台建模验收。只在本次创建的合成文件内预演、保留与恢复。"""

import json
from math import fsum, isclose
import os
from pathlib import Path
import sys
from unittest.mock import patch


ORIGIN = (3, -2, 0)
COUNTS = ("vertices", "edges", "polygons")


def box(name, mesh=None, offset=0):
    if mesh is None:
        mesh = bpy.data.meshes.new(name + "_Data")
        mesh.from_pydata([(x, y, z) for z in (0, 2) for x, y in ((0, 0), (2, 0), (2, 2), (0, 2))],
                         [], [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                              (2, 3, 7, 6), (3, 0, 4, 7)])
        mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = [x + offset for x in ORIGIN]
    return obj


def build(path):
    a = box("BT_A")
    b = box("BT_B", a.data)
    single = box("BT_Single")
    cutter = box("BT_Cutter", offset=1)
    # 无修改器的目标保留 UV、形态键和权重，供布尔及倒角后的原始数据对照。
    single.data.uv_layers.new(name="Keep")
    single.shape_key_add(name="Basis")
    shape = single.shape_key_add(name="Shape")
    shape.data[0].co.x += 0.25
    shape.value = 0.0
    single.vertex_groups.new(name="Weight").add([0, 2], 0.75, "REPLACE")
    sample = box("BT_Stack", offset=10)
    for kind in ("ARRAY", "BOOLEAN", "BEVEL", "SOLIDIFY", "MIRROR", "SUBSURF"):
        item = sample.modifiers.new(kind, kind)
        item.show_viewport = False
        if kind == "BOOLEAN":
            item.object = cutter
    for obj, order in ((a, ("ARRAY", "BOOLEAN")), (b, ("BOOLEAN", "ARRAY"))):
        for kind in order:
            if kind == "ARRAY":
                mod = obj.modifiers.new("Array", kind)
                mod.count = 2
                mod.use_merge_vertices = mod.use_relative_offset = False
                mod.use_constant_offset = True
                mod.constant_offset_displace = (4, 0, 0)
            else:
                mod = obj.modifiers.new("Cut", kind)
                mod.operation, mod.solver, mod.object = "DIFFERENCE", "EXACT", cutter
    view = bpy.context.view_layer
    view.update()
    for obj in view.objects:
        obj.select_set(obj == b)
    view.objects.active = b
    view.update()
    check(tuple(single.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices[0].co)
          == (0, 0, 0) and shape.value == 0.0, "shape changed baseline")
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return [o.session_uid for o in (a, b, single, cutter, sample)]


def target(uid):
    return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)


def measure(obj, graph):
    """独立读取求值对象的 Mesh，以首顶点为参考累加有向四面体体积。"""
    evaluated = obj.evaluated_get(graph)
    check(evaluated.is_evaluated and evaluated.original == obj, "evaluated identity")
    mesh = evaluated.data
    points = [evaluated.matrix_world @ v.co for v in mesh.vertices]
    relative = [p - points[0] for p in points]
    triangles = mesh.loop_triangles
    volume = fsum(relative[i].dot(relative[j].cross(relative[k]))
                  for i, j, k in (tri.vertices for tri in triangles)) / 6
    return {"vertices": len(points), "edges": len(mesh.edges), "polygons": len(mesh.polygons),
            "loops": len(mesh.loops), "triangles": len(triangles), "uv_layers": len(mesh.uv_layers),
            "world_bounds": {"min": list(map(min, zip(*points))), "max": list(map(max, zip(*points)))},
            "volume": volume}


def signature(mod):
    base = (mod.name, mod.type, mod.show_viewport, mod.show_render, mod.persistent_uid)
    if mod.type == "ARRAY":
        return base + (mod.count, mod.use_constant_offset, tuple(mod.constant_offset_displace),
                       mod.use_relative_offset, mod.use_merge_vertices)
    if mod.type == "BOOLEAN":
        return base + (mod.operation, mod.solver, mod.object.session_uid)
    if mod.type == "BEVEL":
        return base + (mod.width, mod.segments)
    return base


def state():
    result = snapshot()
    graph = bpy.context.evaluated_depsgraph_get()
    result["topology"] = {m.session_uid: (
        [tuple(e.vertices) for e in m.edges], [tuple(p.vertices) for p in m.polygons],
        [(layer.name, [tuple(p.vector) for p in layer.uv]) for layer in m.uv_layers],
    ) for m in bpy.data.meshes}
    result["stacks"] = {o.session_uid: [signature(m) for m in o.modifiers] for o in bpy.data.objects}
    result["active_modifiers"] = {o.session_uid: o.modifiers.active.persistent_uid
                                  if o.modifiers.active else None for o in bpy.data.objects}
    result["keys"] = {k.session_uid: [(b.name, b.value, [tuple(v.co) for v in b.data])
                                      for b in k.key_blocks] for k in bpy.data.shape_keys}
    result["weights"] = {m.session_uid: [[(g.group, g.weight) for g in v.groups] for v in m.vertices]
                         for m in bpy.data.meshes}
    result["evaluated"] = {o.session_uid: measure(o, graph) for o in bpy.context.view_layer.objects
                           if o.type == "MESH"}
    return result


def changed(before, uid):
    """原始网格、上下文、所有非目标均须不变。仅放行指定对象的栈及求值结果。"""
    current = state()
    stack = current["stacks"].pop(uid)
    geometry = current["evaluated"].pop(uid)
    for key in ("stacks", "evaluated", "active_modifiers"):
        current[key][uid] = before[key][uid]
    check(current == before, "unexpected side effects")
    return stack, geometry


def modifiers(uid):
    data = success(bt.modifiers(uid=uid))
    observed = [(r["index"], r["name"], r["type"], r["show_viewport"]) for r in data["items"]]
    direct = [(i, m.name, m.type, m.show_viewport) for i, m in enumerate(target(uid).modifiers)]
    check(data["total"] == len(direct) and observed == direct, data)
    return [r[1] for r in observed]


def expect(geometry, volume, high, low=(0, 0, 0)):
    bounds = {key: [a + b for a, b in zip(ORIGIN, xyz)] for key, xyz in (("min", low), ("max", high))}
    check(geometry["world_bounds"] == bounds, (geometry, bounds))
    check(isclose(geometry["volume"], volume, abs_tol=1e-6), geometry)


def compare(data, before, after):
    for key, direct in (("before", before), ("after", after)):
        for field in (*COUNTS, "world_bounds"):
            check(data[key][field] == direct[field], (key, field, data[key], direct))


def disabled_case(before, a):
    target(a).modifiers["Cut"].show_viewport = False
    try:
        stack, geometry = changed(before, a)
        check(modifiers(a) == ["Array", "Cut"] and not stack[1][2], stack)
        expect(geometry, 16, (6, 2, 2))
        check([geometry[k] for k in COUNTS] == [16, 24, 12], geometry)
        return geometry
    finally:
        target(a).modifiers["Cut"].show_viewport = True
        check(state() == before, "visibility restoration")


def keep(before, uid, plan, operation, operand=None):
    check(state() == before, "planning side effects")
    result = success(bt.model(plan=plan, keep=True))
    try:
        check(result["restored"] is False, result)
        stack, actual = changed(before, uid)
        compare(result, before["evaluated"][uid], actual)
        names = modifiers(uid)
        if operation == "MOVE":
            check(names == ["Cut", "Array"] and stack == before["stacks"][uid][::-1], stack)
        else:
            check(len(names) == 1 and not before["stacks"][uid], names)
            mod, = target(uid).modifiers
            check(mod.show_viewport, names)
            if operation == "BEVEL":
                check(mod.type == "BEVEL" and isclose(mod.width, 0.1, abs_tol=1e-7)
                      and mod.segments == 2, stack)
            else:
                check(mod.type == "BOOLEAN" and mod.operation == operation
                      and mod.object.session_uid == operand, stack)
        return actual
    finally:
        success(bt.restore_model(token=result["recovery"]))
        check(state() == before and modifiers(uid) == [m[0] for m in before["stacks"][uid]],
              (operation, "restoration"))


def safeguards(before, a, single, cutter, sample):
    from BlenderTools import _changes, _core

    def rejected(reply, code):
        check(not reply["ok"] and reply["error"]["code"] == code, reply)
        return reply["error"]

    first = success(bt.modifiers(uid=sample, limit=3))
    last = success(bt.modifiers(uid=sample, offset=first["next_offset"], limit=3))
    rows = first["items"] + last["items"]
    check(all(row["settings"] and not row["show_viewport"] for row in rows), rows)
    check([row["type"] for row in rows] == [m.type for m in target(sample).modifiers], rows)
    rejected(bt.plan_move(uid=a, modifier="Cut", to_index=1), "NO_CHANGE")
    rejected(bt.plan_move(uid=a, modifier="Cut", to_index=2), "INDEX_OUT_OF_RANGE")
    rejected(bt.plan_move(uid=a, modifier="Missing", to_index=0), "MODIFIER_NOT_FOUND")
    rejected(bt.plan_boolean(uid=cutter, operand_uid=a), "DEPENDENCY_CYCLE")
    rejected(bt.plan_bevel(uid=a, width=0.1, name="Cut"), "NAME_CONFLICT")
    cut = target(a).modifiers["Cut"]
    cut.use_pin_to_last = True
    try:
        rejected(bt.plan_move(uid=a, modifier="Cut", to_index=0), "PINNED")
        rejected(bt.plan_bevel(uid=a, width=0.1), "PINNED")
    finally:
        cut.use_pin_to_last = False
    plan = success(bt.plan_move(uid=a, modifier="Cut", to_index=0))
    check(plan["shared"] and plan["owner_total"] == 2, plan)
    cut.show_render = False
    try:
        rejected(bt.model(plan=plan, keep=True), "STALE_PLAN")
        check(not cut.show_render and modifiers(a) == ["Array", "Cut"], "stale plan wrote")
    finally:
        cut.show_render = True
    check(state() == before, "preflight state")

    # 压过时限发生在实际移动之后，补偿必须跑完。
    move = _changes._write
    with patch.object(_core, "monotonic", return_value=0) as clock:
        def expire(*args):
            move(*args)
            clock.return_value = 6
        with patch.object(_changes, "_write", side_effect=expire):
            error = rejected(bt.model(plan=plan, keep=True), "TIMEOUT")
            check(error["details"]["restored"], error)
    check(state() == before, "timeout restore")

    # 新增并赋值后抛错，须移除本次新增项并还原原活动修改器。
    add = success(bt.plan_bevel(uid=a, width=0.1))
    altered = json.loads(json.dumps(add))
    altered["args"]["width"] = 0.2
    rejected(bt.model(plan=altered), "STALE_PLAN")
    configure = _changes._configure
    def fail(*args):
        configure(*args)
        raise RuntimeError("injected after assignment")
    with patch.object(_changes, "_configure", side_effect=fail):
        error = rejected(bt.model(plan=add, keep=True), "CHANGE_FAILED")
        check(error["details"]["restored"], error)
    check(state() == before, "configuration restore")
    preview = success(bt.model(plan=add))
    check(preview["restored"] and preview["geometry_changed"] and state() == before, preview)

    plan = success(bt.plan_bevel(uid=single, width=0.1))
    check(plan["shape_keys"] == 2 and plan["vertex_groups"] == 1, plan)
    kept = success(bt.call("model", plan=plan, keep=True))
    token = kept["recovery"]
    bevel = target(single).modifiers[-1]
    width = bevel.width
    bevel.width = 0.125
    try:
        rejected(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(target(single).modifiers[-1] == bevel and bevel.width == 0.125, "overwrote external edit")
    finally:
        bevel.width = width
    bevel_profile_tested = bevel.custom_profile is not None
    if bevel_profile_tested:
        profile = bevel.custom_profile
        saved = profile.use_clip
        try:
            profile.use_clip = not saved
            rejected(bt.restore_model(token=token), "RESTORE_CONFLICT")
            check(target(single).modifiers[-1] == bevel, "profile conflict")
        finally:
            profile.use_clip = saved
    # 同名路径的新驱动即使没有改变几何，也不能随修改器一起移除。
    check(target(single).animation_data is None, "unexpected object animation")
    curve = bevel.driver_add("width")
    curve.driver.expression = "0.1"
    try:
        rejected(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(target(single).modifiers[-1] == bevel and curve.is_valid, "driver conflict")
    finally:
        check(bevel.driver_remove("width"), "driver removal")
        animation = target(single).animation_data
        if animation:
            check(not animation.drivers and not animation.nla_tracks and not animation.action, "unexpected animation")
            target(single).animation_data_clear()
    with patch.object(_core, "monotonic", return_value=0) as clock:
        real_measure = _changes.measure
        def late(*args):
            result = real_measure(*args)
            clock.return_value = 6
            return result
        with patch.object(_changes, "measure", side_effect=late):
            error = rejected(bt.restore_model(token=token), "TIMEOUT")
        check(not error["details"]["recovery_started"] and bevel.width == width, error)

    # 在求值返回前模拟非本次操作产生的变换，不能先删除再发现冲突。
    obj = target(single)
    x = obj.location.x
    def intervene(*args):
        result = real_measure(*args)
        obj.location.x = x + 1
        bpy.context.view_layer.update()
        return result
    try:
        with patch.object(_changes, "measure", side_effect=intervene):
            error = rejected(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(not error["details"]["recovery_started"] and obj.modifiers[-1] == bevel, error)
    finally:
        obj.location.x = x
        bpy.context.view_layer.update()
    success(bt.restore_model(token=token))
    rejected(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    check(state() == before and not _changes._pending, "conflict resolution")
    return dict(types=[row["type"] for row in rows], conflict_preserved=True, pinned_refused=True,
                expired_restored=True, injected_restored=True, stale_refused=True, reverse_cycle_refused=True,
                recovery_consumed=True, shared_preview_restored=True, shape_keys=2, vertex_groups=1,
                timeout_before_reverse=True, evaluation_conflict_preserved=True, edited_plan_refused=True,
                driver_conflict_preserved=True, profile_tested=bevel_profile_tested)


def run(root):
    path = root / "baseline.blend"
    a, b, single, cutter, sample = build(path)
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = state()
    check(target(a).data == target(b).data and target(a).data.users == 2, "shared mesh")
    check(modifiers(a) == ["Array", "Cut"] and modifiers(b) == ["Cut", "Array"], "initial stacks")
    check(not modifiers(single) and state() == before and bpy.data.is_dirty == dirty, "read side effects")
    first, second, plain = (before["evaluated"][uid] for uid in (a, b, single))
    # 第一份与切割器有 1 立方单位交集。先切再阵列会在两份上都去掉这一角。
    expect(first, 15, (6, 2, 2))
    expect(second, 14, (6, 2, 2))
    expect(plain, 8, (2, 2, 2))
    check(all(first[k] < second[k] for k in COUNTS), (first, second))
    off = disabled_case(before, a)
    plan = success(bt.plan_move(uid=a, modifier="Cut", to_index=0))
    check(state() == before, "move planning side effects")
    preview = success(bt.model(plan=plan))
    check(preview["restored"] is True and state() == before, "preview restoration")
    compare(preview, first, second)
    moved = keep(before, a, plan, "MOVE")
    check(moved == second, (moved, second))

    boolean = {}
    for operation, volume, low, high in (("DIFFERENCE", 7, 0, 2), ("UNION", 15, 0, 3),
                                         ("INTERSECT", 1, 1, 2)):
        plan = success(bt.plan_boolean(uid=single, operand_uid=cutter, operation=operation))
        actual = keep(before, single, plan, operation, cutter)
        expect(actual, volume, (high,) * 3, (low,) * 3)
        boolean[operation] = actual
    plan = success(bt.plan_bevel(uid=single, width=0.1, segments=2))
    bevel = keep(before, single, plan, "BEVEL")
    check(all(bevel[k] > plain[k] for k in COUNTS) and 0 < bevel["volume"] < plain["volume"], bevel)
    guards = safeguards(before, a, single, cutter, sample)
    check(state() == before and digest(path) == fingerprint, "final restoration or file mismatch")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  array_cut=first, cut_array=second, cut_disabled=off, preview_restored=True, moved=moved,
                  original=plain, boolean=boolean, bevel=bevel, shared_owners=2, restored=True, guards=guards)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_MODELING=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
