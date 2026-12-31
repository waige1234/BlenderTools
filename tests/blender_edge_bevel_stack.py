"""在工厂后台复核栈首倒角的原始边归属、最终几何、像素差异及恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def compare(before, after, restored):
    check(before == restored, "restored pixels")

    def region(left, right, top, bottom):
        pixels = [4*(192*y+x) for x in range(left, right) for y in range(top, bottom)]
        changed = sum(before[i:i+4] != after[i:i+4] for i in pixels)
        peak = [max(sum(frame[i:i+3])/3 for i in pixels) for frame in (before, after)]
        return dict(total=len(pixels), changed=changed, peak=peak)

    halves = [region(left, left+56, 88, 104) for left in (20, 116)]
    sharp = [region(20, 172, top, top+16) for top in (34, 142)]
    for row in halves:
        check(row["changed"] and row["peak"][1] > row["peak"][0], row)
    check(all(not row["changed"] for row in sharp), sharp)
    check(before[3::4] == after[3::4], "silhouette")
    return dict(targets=halves, sharp=sharp, silhouette_changed=0, restored_changed=0)


def stack_cases(obj, args):
    # 验证次序、外部引用及渲染与视口配置差异。
    def plan():
        return success(bt.plan_bevel(**args))

    obj.modifiers["Copies"].offset_object = bpy.context.scene.camera
    blocked = plan()
    check("EXTERNAL_MODIFIER_INPUT" in blocked["blockers"], blocked)
    failure(bt.model(plan=blocked), "BEVEL_BLOCKED")
    obj.modifiers["Copies"].offset_object = None
    obj.modifiers["Split"].render_levels = 2
    obj.modifiers["Copies"].show_render = False
    warned = plan()
    check(warned["ready"] and set(warned["render_warnings"]) ==
          {"SUBDIVISION_LEVEL_MISMATCH", "MODIFIER_VISIBILITY_MISMATCH"}, warned)
    obj.modifiers["Split"].render_levels = 1
    obj.modifiers["Copies"].show_render = True
    unsafe = obj.modifiers.new("Deform", "ARMATURE")
    check("UNSUPPORTED_MODIFIER" in plan()["blockers"], "unsupported modifier")
    obj.modifiers.remove(unsafe)
    obj.modifiers["Copies"].driver_add("count")
    check("ANIMATED_MODIFIER" in plan()["blockers"], "driver guard")
    obj.modifiers["Copies"].driver_remove("count")
    obj.modifiers["Copies"].count = 2
    obj.modifiers.active = obj.modifiers["Copies"]
    bpy.context.view_layer.update()


def other_stacks(obj, args):
    # 每种独立进行试写和实际求值，恢复到仍有该修改器的原栈。
    obj.modifiers.remove(obj.modifiers["Split"])
    obj.modifiers.remove(obj.modifiers["Copies"])
    results = {}
    for kind in ("MIRROR", "WEIGHTED_NORMAL", "BEVEL", "TRIANGULATE", "EDGE_SPLIT", "DISPLACE", "SOLIDIFY"):
        mod = obj.modifiers.new("Existing", kind)
        if kind == "MIRROR":
            mod.use_axis = (False, True, False)
            mod.use_bisect_axis = (False, True, False)
        if kind == "BEVEL":
            mod.limit_method = "WEIGHT"
            mod.edge_weight = "BT Bevel Edge"
        bpy.context.view_layer.update()
        original = stack(obj), active(obj)
        plan = success(bt.plan_bevel(**args))
        check(plan["ready"], plan)
        if kind == "BEVEL":
            check(plan["change"]["edge_weight"] != "BT Bevel Edge", "reserved weight")
        trial = success(bt.model(plan=plan))
        check(trial["restored"] and trial["geometry_changed"] and (stack(obj), active(obj)) == original, kind)
        if kind == "DISPLACE":
            # 此时局部坐标不会读取外部对象，单靠最终拓扑差异无法识别改动。
            kept = success(bt.model(plan=plan, keep=True))
            obj.modifiers["Existing"].texture_coords_object = bpy.context.scene.camera
            failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
            check(obj.modifiers["Existing"].texture_coords_object == bpy.context.scene.camera, "lost pointer")
            obj.modifiers["Existing"].texture_coords_object = None
            success(bt.restore_model(token=kept["recovery"]))
            check((stack(obj), active(obj)) == original, "displace restore")
        results[kind] = [trial[k]["polygons"] for k in ("before", "after")]
        obj.modifiers.remove(obj.modifiers["Existing"])
    return results


def run():
    c = bpy.context
    target = c.active_object
    source = target.data
    uid = target.session_uid
    check(c.mode == "OBJECT" and source.users == 1 and not target.modifiers and
          success(bt.mesh(uid=uid))["vertices"] == 8, "factory scene")
    peer = target.copy()
    c.scene.collection.objects.link(peer)
    peer.hide_render = True
    fx.studio(c.scene, source)
    c.scene.camera.location.y = 1.25
    c.scene.camera.data.ortho_scale = 5.0
    array = target.modifiers.new("Copies", "ARRAY")
    array.count = 2
    array.use_relative_offset = False
    array.use_constant_offset = True
    array.constant_offset_displace = (0, 2.5, 0)
    split = target.modifiers.new("Split", "SUBSURF")
    split.subdivision_type = "SIMPLE"
    split.levels = split.render_levels = 1
    c.view_layer.update()
    edges = [e.index for e in source.edges if all(source.vertices[i].co.x == source.vertices[i].co.z == -1
                                                   for i in e.vertices)]
    check(len(edges) == 1, edges)
    args = dict(uid=uid, width=0.2, edge_indices=edges)
    check("EXISTING_MODIFIERS" in success(bt.plan_bevel(**args))["blockers"], "implicit stack")
    args.update(stack_position="FIRST")
    stack_cases(target, args)
    before = fx.frame(c.scene, "before")
    base = state(), stack(target), active(target), snapshot(source).signature()
    plan = success(bt.plan_bevel(**args))
    check(plan["ready"] and not plan["render_warnings"] and plan["shared"] and
          plan["change"]["to_index"] == 0 and plan["stack_size"] == 2, plan)
    check(plan["before"]["edges"] > len(source.edges), "index guard fixture")
    failure(bt.plan_bevel(**dict(args, edge_indices=[len(source.edges)])), "INDEX_OUT_OF_RANGE")
    target.modifiers["Copies"].count = 3
    failure(bt.model(plan=plan, keep=True), "STALE_PLAN")
    target.modifiers["Copies"].count = 2
    c.view_layer.update()

    def unchanged():
        check((state(), stack(target), active(target), snapshot(source).signature()) == base, "baseline")
        check(target.data == peer.data == source, "shared source")

    unchanged()
    for module, fn in ((bt._changes, "_configure"), (bt._bevel_edges, "_insert_first")):
        # 配置失败时新项还在栈尾，插入后失败时已移到栈首。
        original = getattr(module, fn)

        def interrupt(*a):
            if fn == "_insert_first":
                original(*a)
            raise RuntimeError("test interruption")

        with patch.object(module, fn, side_effect=interrupt):
            failed = bt.model(plan=plan, keep=True)
        failure(failed, "CHANGE_FAILED")
        check(failed["error"]["details"]["restored"], failed)
        unchanged()
    trial = success(bt.model(plan=json.loads(json.dumps(plan))))
    check(trial["restored"] and trial["geometry_changed"], trial)
    unchanged()
    kept = success(bt.model(plan=plan, keep=True))
    token = kept["recovery"]
    check(kept["downstream_count"] == 2 and kept["after"] == trial["after"] and
          kept["stack_position"] == "FIRST" and kept["attributes_verified"], kept)
    check(stack(target)[1:] == base[1] and active(target) == base[2], "original stack")
    check(target.data != source and peer.data == source and snapshot(source).signature() == base[3], "peer")
    check([m.type for m in target.modifiers] == ["BEVEL", "ARRAY", "SUBSURF"], "order")
    check(success(bt.modifiers(uid=uid))["active_index"] == 1, "activity")
    topology = {}
    for mode in ("ORIGINAL", "EVALUATED"):
        fields = ["short_edges", "degenerate_faces"]
        readings = success(bt.topology(uid=uid, source=mode, fields=fields))
        topology[mode] = {k: readings[k]["count"] for k in fields}
        check(not any(topology[mode].values()), topology)
    after = fx.frame(c.scene, "bevel")
    target.modifiers["Copies"].count = 3
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.modifiers["Copies"].count == 3, "external modifier")
    target.modifiers["Copies"].count = 2
    target.modifiers.move(1, 2)
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.modifiers[2].name == "Copies", "external order")
    target.modifiers.move(2, 1)
    target.modifiers.active = target.modifiers["Split"]
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.modifiers.active.name == "Split", "external activity")
    target.modifiers.active = target.modifiers["Copies"]
    source.edges[0].use_seam = True
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(source.edges[0].use_seam and target.data != source, "external original")
    source.edges[0].use_seam = False
    c.view_layer.update()
    success(bt.restore_model(token=token))
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    unchanged()
    restored = fx.frame(c.scene, "restored")
    pixels = compare(before, after, restored)
    extra = other_stacks(target, args)
    check(not target.modifiers and target.data == peer.data == source and snapshot(source).signature() == base[3],
          "cleanup")
    return dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                edge=edges, stack=["ARRAY", "SUBSURF"], conflicts=5, interrupted=2, topology=topology,
                evaluated=[{k: kept[phase][k] for k in ("vertices", "edges", "polygons", "triangles")}
                           for phase in ("before", "after")],
                extra=extra, shared=True, pixels=pixels, restored=True)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
    import bpy
    import BlenderTools as bt
    import blender_edge_bevel as fx
    from BlenderTools._mesh_data import snapshot
    from BlenderTools._plans import active, stack
    from blender_phase_one import check, destination, failure, snapshot as state, success
    fx.check, fx.success, fx.bpy, fx.bt = check, success, bpy, bt
    fx.root = root = destination(__file__)
    result = run()
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    print(result)
