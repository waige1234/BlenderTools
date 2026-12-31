"""用独立工厂场景复核插入位置、每份几何的选边、固定机位渲染及恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def pixels(before, middle, tail, restored):
    check(before == restored, "restored pixels")

    def changed(a, b, left=0, right=192):
        positions = (4*(192*y+x) for y in range(192) for x in range(left, right))
        return sum(a[i:i+4] != b[i:i+4] for i in positions)

    differences = [changed(middle, tail, x, x+96) for x in (0, 96)]
    check(all(differences) and changed(before, middle) and changed(before, tail), differences)
    return dict(before_middle=changed(before, middle), before_tail=changed(before, tail),
                middle_tail=sum(differences), halves=differences, restored=0)


def safety(target, args):
    def reject(position, code):
        plan = success(bt.plan_bevel(timeout=120, **args, stack_position=position))
        check(not plan["ready"] and code in plan["blockers"], plan)
        failure(bt.model(timeout=120, plan=plan), "BEVEL_BLOCKED")

    failure(bt.plan_bevel(timeout=120, **args, stack_position=3), "INDEX_OUT_OF_RANGE")
    a = target.modifiers["Copies"]
    a.use_merge_vertices = True
    reject(1, "PREFIX_ARRAY")
    a.use_merge_vertices = False
    a.show_render = False
    reject(1, "PREFIX_VISIBILITY_MISMATCH")
    a.show_render = True
    d = target.modifiers["Offset"]
    d.show_render = False
    plan = success(bt.plan_bevel(timeout=120, **args, stack_position=1))
    check(plan["ready"] and "MODIFIER_VISIBILITY_MISMATCH" in plan["render_warnings"], plan)
    reject(2, "PREFIX_VISIBILITY_MISMATCH")
    d.show_render = True
    sub = target.modifiers.new("Surface", "SUBSURF")
    reject(3, "PREFIX_TOPOLOGY")
    target.modifiers.remove(sub)
    target.modifiers.active = target.modifiers["Offset"]
    bpy.context.view_layer.update()


def mirror_trial(target, args):
    # 沿 Y 正向平移工厂立方体，让镜像的两份几何彼此分离。
    target.modifiers.remove(target.modifiers["Offset"])
    target.modifiers.remove(target.modifiers["Copies"])
    for vertex in target.data.vertices:
        vertex.co.y += 2.0
    target.data.update()
    mirror = target.modifiers.new("Reflect", "MIRROR")
    mirror.use_axis = (False, True, False)
    mirror.use_mirror_merge = True
    plan = success(bt.plan_bevel(timeout=120, **args, stack_position=1))
    check("PREFIX_MIRROR" in plan["blockers"], plan)
    mirror.use_mirror_merge = False
    bpy.context.view_layer.update()
    plan = success(bt.plan_bevel(timeout=120, **args, stack_position=1))
    trial = success(bt.model(timeout=120, plan=plan))
    check(trial["restored"] and trial["geometry_changed"] and trial["prefix"]["weighted_edges"] == 2, trial)
    target.modifiers.remove(target.modifiers["Reflect"])
    for vertex in target.data.vertices:
        vertex.co.y -= 2.0
    target.data.update()
    return trial["prefix"]


def run():
    c = bpy.context
    target = c.active_object
    source = target.data
    uid = target.session_uid
    check(c.mode == "OBJECT" and source.users == 1 and not target.modifiers and
          success(bt.mesh(timeout=120, uid=uid))["vertices"] == 8, "factory scene")
    peer = target.copy()
    c.scene.collection.objects.link(peer)
    peer.hide_render = True
    fx.studio(c.scene, source)
    c.scene.camera.location.y = 1.25
    c.scene.camera.data.ortho_scale = 6.0
    a = target.modifiers.new("Copies", "ARRAY")
    a.count = 2
    a.use_relative_offset = False
    a.use_constant_offset = True
    a.constant_offset_displace = (0, 2.5, 0)
    d = target.modifiers.new("Offset", "DISPLACE")
    d.direction = "NORMAL"
    d.strength = 0.4
    d.mid_level = 0.5
    c.view_layer.update()
    edges = [e.index for e in source.edges if all(source.vertices[i].co.x == source.vertices[i].co.z == -1
                                                   for i in e.vertices)]
    check(len(edges) == 1, edges)
    args = dict(uid=uid, width=0.2, edge_indices=edges)
    safety(target, args)
    before = fx.frame(c.scene, "before")
    base = state(), stack(target), active(target), snapshot(source).signature()

    def unchanged():
        check((state(), stack(target), active(target), snapshot(source).signature()) == base, "baseline")
        check(target.data == peer.data == source, "shared source")

    plans = [success(bt.plan_bevel(timeout=120, **args, stack_position=i)) for i in range(3)]
    unchanged()
    check([p["prefix"]["copies"] for p in plans] == [1, 2, 2], plans)
    check(all(not p["prefix"]["verified"] and p["ready"] for p in plans), plans)
    failure(bt.plan_bevel(timeout=120, **dict(args, edge_indices=[len(source.edges)]), stack_position=1), "INDEX_OUT_OF_RANGE")
    target.modifiers["Copies"].count = 3
    failure(bt.model(timeout=120, plan=plans[1], keep=True), "STALE_PLAN")
    target.modifiers["Copies"].count = 2
    c.view_layer.update()
    unchanged()
    for module, function in ((bt._bevel_prefix, "_read"), (bt._bevel_edges, "_insert_at")):
        with patch.object(module, function, side_effect=RuntimeError("test interruption")):
            failed = bt.model(timeout=120, plan=plans[1], keep=True)
        failure(failed, "CHANGE_FAILED")
        check(failed["error"]["details"]["restored"], failed)
        unchanged()

    first = success(bt.model(timeout=120, plan=plans[0]))
    legacy = success(bt.model(timeout=120, plan=success(bt.plan_bevel(timeout=120, **args, stack_position="FIRST"))))
    check(first["restored"] and first["after"] == legacy["after"], "position zero")
    unchanged()
    rows, images = [], []
    for position, name in ((1, "middle"), (2, "tail")):
        plan = plans[position]
        trial = success(bt.model(timeout=120, plan=json.loads(json.dumps(plan))))
        check(trial["restored"] and trial["geometry_changed"], trial)
        unchanged()
        kept = success(bt.model(timeout=120, plan=plan, keep=True))
        token = kept["recovery"]
        check(kept["prefix"]["verified"] and kept["prefix"]["weighted_edges"] == 2 and
              kept["after"] == trial["after"] and kept["downstream_count"] == 2-position, kept)
        actual = stack(target)
        check(actual[position][2] == "BEVEL" and actual[:position]+actual[position+1:] == base[1] and
              active(target) == base[2], "stack or activity")
        check(target.data != source and peer.data == source and snapshot(source).signature() == base[3], "peer")
        for mode in ("ORIGINAL", "EVALUATED"):
            fields = ["short_edges", "degenerate_faces"]
            issues = success(bt.topology(timeout=120, uid=uid, source=mode, fields=fields))
            check(not any(issues[k]["count"] for k in fields), issues)
        images.append(fx.frame(c.scene, name))
        rows.append(dict(position=position, prefix=kept["prefix"],
                         geometry={k: kept["after"][k] for k in ("vertices", "edges", "polygons", "geometry_id")}))
        target.modifiers["Copies"].count = 3
        failure(bt.restore_model(timeout=120, token=token), "RESTORE_CONFLICT")
        check(target.modifiers["Copies"].count == 3, "external modifier")
        target.modifiers["Copies"].count = 2
        target.modifiers.move(position, 0)
        failure(bt.restore_model(timeout=120, token=token), "RESTORE_CONFLICT")
        check(target.modifiers[0].type == "BEVEL", "external order")
        target.modifiers.move(0, position)
        target.modifiers.active = target.modifiers["Offset"]
        c.view_layer.update()
        success(bt.restore_model(timeout=120, token=token))
        unchanged()
    check(rows[0]["geometry"]["geometry_id"] != rows[1]["geometry"]["geometry_id"], rows)
    metrics = pixels(before, *images, fx.frame(c.scene, "restored"))
    mirror = mirror_trial(target, args)
    check(snapshot(source).signature() == base[3] and not target.modifiers and
          target.data == peer.data == source, "cleanup")
    return dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                original_edges=edges, stack=["ARRAY", "DISPLACE"], conflicts=4, interrupted=2,
                before_faces=plans[0]["before"]["polygons"], positions=rows, mirror=mirror,
                topology_clean=True, shared=True, pixels=metrics, restored=True)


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
