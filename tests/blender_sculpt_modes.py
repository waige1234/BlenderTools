"""独立工厂后台验收雕刻模式、动态拓扑和真实多级细分的只读边界。"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys


LEVELS = dict(total_levels=2, levels=1, sculpt_levels=2, render_levels=2)


def active(ids, mode):
    c = bpy.context
    obj = c.active_object
    check(obj is not None and (obj.session_uid, obj.data.session_uid) == ids
          and obj.mode == c.mode == mode and c.selected_objects == [obj], "active mesh identity")
    return obj


def operator(ids, expected_mode, op, **kwargs):
    active(ids, expected_mode)
    check(op.poll(), "operator poll")
    check(op(**kwargs) == {"FINISHED"}, "operator failed")
    bpy.context.view_layer.update()
    active(ids, expected_mode)


def switch(ids, start, end):
    active(ids, start)
    check(bpy.ops.object.mode_set.poll(), "mode poll")
    check(bpy.ops.object.mode_set(mode=end) == {"FINISHED"}, "mode switch")
    bpy.context.view_layer.update()
    active(ids, end)


def link(name, mesh):
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def remove(ids):
    obj = next(o for o in bpy.context.view_layer.objects if o.session_uid == ids[0])
    check(bpy.context.mode == obj.mode == "OBJECT" and obj.data.session_uid == ids[1]
          and obj.users == 1 and list(obj.users_collection) == [bpy.context.scene.collection],
          "object cleanup conflict")
    bpy.data.objects.remove(obj, do_unlink=True)


@contextmanager
def tetrahedron(name):
    view = bpy.context.view_layer
    before = snapshot()
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(1, 1, 1), (-1, -1, 1), (-1, 1, -1), (1, -1, -1)], [],
                     [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    obj = link(name, mesh)
    ids = obj.session_uid, mesh.session_uid
    for item in list(bpy.context.selected_objects):
        item.select_set(False)
    obj.select_set(True)
    view.objects.active = obj
    view.update()
    active(ids, "OBJECT")
    try:
        yield ids
    finally:
        if bpy.context.mode == "SCULPT":
            if active(ids, "SCULPT").use_dynamic_topology_sculpting:
                operator(ids, "SCULPT", bpy.ops.sculpt.dynamic_topology_toggle)
            switch(ids, "SCULPT", "OBJECT")
        current = active(ids, "OBJECT").data
        check(current.users == 1, "mesh cleanup conflict")
        remove(ids)
        check(current.users == 0 and not bpy.data.user_map(subset=[current])[current], "mesh still used")
        bpy.data.meshes.remove(current, do_unlink=False)
        selected = {row[0] for row in before["objects"] if row[1]}
        for item in view.objects:
            if item.session_uid in selected:
                item.select_set(True)
            if item.session_uid == before["context"][-1]:
                view.objects.active = item
        view.update()
        check(snapshot() == before, "factory scene restoration")


def request(uid):
    return bt.plan_sculpt_edit(uid=uid, attribute="MASK", indices=[0], value=0.5, create=True)


def inspect(ids, dynamic=False):
    """动态拓扑开启时只访问对象状态，不读取底层网格元素。"""
    check(active(ids, "SCULPT").use_dynamic_topology_sculpting == dynamic, "dynamic state")
    dirty = bpy.data.is_dirty
    result = success(bt.sculpt(uid=ids[0]))
    check(result["mode"] == "SCULPT" and result["source"] == "ORIGINAL" and result["data_uid"] == ids[1]
          and result["dyntopo"] == dynamic and result["available"] != dynamic, result)
    if dynamic:
        check("DYNTOPO" in result["blockers"] and result["dyntopo_owner_uids"] == [ids[0]], result)
        check(all(result[k] is None for k in ("vertices", "edges", "polygons", "mask", "face_sets", "hidden")),
              result)
    else:
        check((result["vertices"], result["edges"], result["polygons"]) == (4, 6, 4), result)
    failure(request(ids[0]), "WRONG_MODE")
    check(active(ids, "SCULPT").use_dynamic_topology_sculpting == dynamic and bpy.data.is_dirty == dirty,
          "query changed sculpt state")
    return result


def static_case(ids):
    mesh = active(ids, "OBJECT").data
    expected = {".sculpt_mask": [0, 0.25, 0.5, 0.75], ".sculpt_face_set": [1, 2, 3, 4]}
    for name, kind, domain in ((".sculpt_mask", "FLOAT", "POINT"), (".sculpt_face_set", "INT", "FACE")):
        layer = mesh.attributes.new(name, kind, domain)
        for item, value in zip(layer.data, expected[name], strict=True):
            item.value = value
        mesh.update()
    switch(ids, "OBJECT", "SCULPT")
    result = inspect(ids)
    mask, groups = result["mask"], result["face_sets"]
    check(mask["present"] and mask["mean"] == 0.375 and mask["nonzero"]["indices"] == [1, 2, 3], mask)
    check(groups["present"] and [(r["id"], r["indices"]) for r in groups["items"]] ==
          [(1, [0]), (2, [1]), (3, [2]), (4, [3])], groups)
    switch(ids, "SCULPT", "OBJECT")
    for name, values in expected.items():
        check([p.value for p in active(ids, "OBJECT").data.attributes[name].data] == values, name)
    return dict(mask_mean=mask["mean"], face_sets=groups["total"], wrong_mode=True)


def dynamic_case(ids):
    # 工厂后台须先建立撤销基线，随后只切动态拓扑开关，不执行任何笔刷操作。
    operator(ids, "OBJECT", bpy.ops.ed.undo_push, message="Initialize isolated baseline")
    switch(ids, "OBJECT", "SCULPT")
    states = [inspect(ids)]
    for enabled in (True, False):
        operator(ids, "SCULPT", bpy.ops.sculpt.dynamic_topology_toggle)
        states.append(inspect(ids, enabled))
    switch(ids, "SCULPT", "OBJECT")
    check(not active(ids, "OBJECT").use_dynamic_topology_sculpting, "dynamic exit")
    return dict(enabled=[s["dyntopo"] for s in states], available=[s["available"] for s in states],
                elements_unavailable=True, wrong_mode=True)


def levels(row):
    check({k: row[k] for k in LEVELS} == LEVELS, row)


def owner_conflict(ids):
    """保留后原件的另一使用者新增禁用的零级多级细分，恢复前仍须发现它。"""
    uid, mid = ids
    peer = link("BT_Hold", active(ids, "OBJECT").data).session_uid
    before = snapshot()
    plan = success(request(peer))
    kept = success(bt.model(plan=plan, keep=True))
    stack = active(ids, "OBJECT").modifiers
    added = stack.new("Hold", "MULTIRES")
    added.show_viewport = False
    bpy.context.view_layer.update()
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    check(success(bt.sculpt(uid=peer))["data_uid"] == kept["copy_data_uid"]
          and stack.get("Hold") == added and added.total_levels == 0, "conflict overwritten")
    stack.remove(added)
    bpy.context.view_layer.update()
    success(bt.restore_model(token=kept["recovery"]))
    check(snapshot() == before, "owner conflict recovery")
    remove((peer, mid))


def multires_case(ids):
    uid, mid = ids
    owner_conflict(ids)
    active(ids, "OBJECT").modifiers.new("Multi", "MULTIRES")
    counts = []
    for step in (1, 2):
        operator(ids, "OBJECT", bpy.ops.object.multires_subdivide, modifier="Multi", mode="CATMULL_CLARK")
        check(active(ids, "OBJECT").modifiers["Multi"].total_levels == step, "subdivision")
        counts.append(success(bt.mesh(uid=uid, source="EVALUATED"))["vertices"])
    check(counts == [14, 50], counts)
    active(ids, "OBJECT").modifiers["Multi"].levels = 1
    bpy.context.view_layer.update()
    stack, = success(bt.modifiers(uid=uid))["items"]
    check(stack["type"] == "MULTIRES", stack)
    levels(stack["settings"])
    evaluated = success(bt.mesh(uid=uid, source="EVALUATED"))
    check((evaluated["vertices"], evaluated["polygons"]) == (14, 12), evaluated)
    switch(ids, "OBJECT", "SCULPT")
    base = inspect(ids)
    check("MULTIRES" in base["blockers"] and base["multires_total"] == 1, base)
    levels(base["multires"][0])
    switch(ids, "SCULPT", "OBJECT")
    peer = link("BT_Peer", active(ids, "OBJECT").data).session_uid
    try:
        before = snapshot()
        check(not success(bt.modifiers(uid=peer))["items"], "peer stack")
        for target in (uid, peer):
            state = success(bt.sculpt(uid=target))
            check(state["shared"] and state["multires_owner_uids"] == [uid]
                  and "MULTIRES" in state["blockers"] and state["vertices"] == 4, state)
            plan = success(request(target))
            check(plan["status"] == "BLOCKED" and not plan["ready"] and "MULTIRES" in plan["blockers"], plan)
            failure(bt.model(plan=plan), "SCULPT_BLOCKED")
            check(success(bt.sculpt(uid=target)) == state and snapshot() == before, "blocked plan changed mesh")
        levels(success(bt.modifiers(uid=uid))["items"][0]["settings"])
    finally:
        remove((peer, mid))
    return dict(settings=LEVELS, subdivision_vertices=counts, base_vertices=base["vertices"],
                evaluated_vertices=evaluated["vertices"], owner_blocked=True, peer_blocked=True,
                owner_conflict_preserved=True)


def run(root):
    path = root / "baseline.blend"
    check(bpy.context.mode == "OBJECT" and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "baseline save")
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    with tetrahedron("BT_Static") as ids:
        static = static_case(ids)
    with tetrahedron("BT_Dynamic") as ids:
        dynamic = dynamic_case(ids)
    with tetrahedron("BT_Multires") as ids:
        multires = multires_case(ids)
    check(digest(path) == fingerprint, "baseline changed")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  static=static, dynamic=dynamic, multires=multires, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_SCULPT_MODES=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt

    run(destination(__file__))
