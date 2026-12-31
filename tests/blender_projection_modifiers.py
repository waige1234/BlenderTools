"""工厂后台。分开切换低模阵列和高模倒角，对照法线及 AO 输出，复核修改器保护。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    low = asset(scene, "Low", [(0, 0), (.5, 0)])
    high = asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    uv = low.data.uv_layers.new(name="Atlas")
    for loop in low.data.loops:
        uv.uv[loop.index].vector = low.data.vertices[loop.vertex_index].co[:2]
    mat = bpy.data.materials.new("Template")
    low.data.materials.append(mat)
    image = bpy.data.images.new("Original", 32, 32, alpha=False)
    image.pixels[0] = .75
    tree = mat.node_tree
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    tree.nodes.active = node
    layer = bpy.context.view_layer
    layer.objects.active = low
    low.select_set(True)
    tile = low.modifiers.new("Tile", "ARRAY")
    tile.count = 2
    tile.offset_u = .5
    weight = high.data.attributes.new("Channel bevel", "FLOAT", "EDGE")
    edge = next(e.index for e in high.data.edges if set(e.vertices) == {4, 5})
    weight.data[edge].value = 1.
    bevel = high.modifiers.new("Soften", "BEVEL")
    bevel.limit_method = "WEIGHT"
    bevel.edge_weight = weight.name
    bevel.width = .12
    bevel.segments = 6
    layer.update()
    args = dict(object_uid=low.session_uid, source_uids=[high.session_uid], output_dir=str(root),
                cage_extrusion=.5, max_ray_distance=1., uv_layer="Atlas", timeout=90)

    def snapshot():
        return (state.source(low.session_uid, evaluated=True), state.selection(),
                state._object(high), high.instance_type, geometry.normals(high.data),
                geometry._input(high), geometry._input(low),
                [sorted((v.session_uid, v.users) for v in values) for values in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    def inspect(name, kind="NORMAL"):
        layer.update()
        before = snapshot()
        p = success(bt.plan_bake_execution(**args, geometry_source="EVALUATED",
                                           filenames=[name], bake_type=kind))
        check(snapshot() == before, "preflight changed originals")
        return json.loads(json.dumps(p, allow_nan=False))

    def blocked(reason):
        plan = inspect("blocked.png")
        check(not plan["ready"] and reason in plan["blockers"], (reason, plan["blockers"]))

    base = snapshot()
    legacy = success(bt.plan_bake_execution(**args, bake_type="NORMAL", filenames=["old.png"]))
    check(not legacy["ready"] and "RENDER_MODIFIERS" in legacy["blockers"], "original mode")
    bevel.show_render = False
    blocked("MODIFIER_VISIBILITY_MISMATCH")
    bevel.show_render = True
    tile.offset_u = 0
    blocked("EVALUATED_UV_OVERLAP")
    tile.offset_u = .75
    blocked("EVALUATED_OUTSIDE_UV")
    tile.offset_u = .5
    tile.offset_object = high
    blocked("EXTERNAL_MODIFIER_INPUT")
    tile.offset_object = None
    level = high.modifiers.new("Levels", "SUBSURF")
    level.levels, level.render_levels = 1, 2
    blocked("SUBDIVISION_LEVEL_MISMATCH")
    high.modifiers.remove(level)
    high.instance_type = "VERTS"
    blocked("PROJECTION_INSTANCES")
    high.instance_type = "NONE"
    layer.update()
    check(snapshot() == base and not list(root.iterdir()), "blocked plans left data")
    pending = inspect("pending.png")
    check(pending["ready"], pending["blockers"])
    targets = pending["report"]["projection"]["evaluated"]
    check(targets[0]["uv"] == "Atlas" and targets[0]["slot_faces"] == [2], targets)
    for obj, row in zip((low, high), targets):
        actual = success(bt.mesh(uid=obj.session_uid, source="EVALUATED", fields=["triangles", "polygons"]))
        check(row["evaluated"]["polygons"] > row["original"]["polygons"]
              and row["evaluated"]["triangles"] == actual["triangles"]
              and row["evaluated"]["polygons"] == actual["polygons"], targets)

    def stale():
        layer.update()
        failure(bt.bake(plan=pending, timeout=120), "STALE_PLAN")
        check(not list(root.iterdir()), "stale plan baked")

    tile.count = 1
    stale()
    tile.count = 2
    bevel.width = .0625
    stale()
    bevel.width = .12
    weight.data[edge].value = .5
    high.data.update()
    stale()
    weight.data[edge].value = 1.
    high.data.update()
    layer.update()
    check(snapshot() == base, "input not restored")

    def bake(kind, variant):
        name = kind.lower()+"_"+variant+".png"
        p = inspect(name, kind)
        check(p["ready"], p["blockers"])
        before = snapshot()
        result = success(bt.bake(plan=p, timeout=120))
        check(result["restored"] and result["delivered"] == [name], result)
        data = pixels(root/name)
        check(snapshot() == before, "source or owned IDs changed")
        return [data[i:i+3] for i in range(0, len(data), 4)]

    stats = {}
    for kind in ("NORMAL", "AO"):
        current = bake(kind, "both")
        bevel.show_render = bevel.show_viewport = False
        sharp = bake(kind, "without_bevel")
        bevel.show_render = bevel.show_viewport = True
        tile.show_render = tile.show_viewport = False
        half = bake(kind, "without_array")
        tile.show_render = tile.show_viewport = True
        layer.update()
        check(snapshot() == base, "control state")
        high_delta = sum(a != b for a, b in zip(current, sharp))
        low_delta = sum(a != b for a, b in zip(current, half))
        center = [current[16*32+x] for x in (4, 11, 15, 16, 20, 27)]
        stats[kind] = dict(high_delta=high_delta, low_delta=low_delta, center=center)
        check(high_delta > 30 and low_delta > 100, stats)
        if kind == "NORMAL":
            check(center[1][0] > 200 and center[4][0] < 60 and center[2][2] > 230, stats)
        else:
            check(min(p[0] for p in center) < 230 and center[0][0] > 248
                  and all(len(set(p)) == 1 for p in center), stats)

    invoke = run._invoke

    def external(host, options, interactive):
        objects = host.context.selected_objects
        check(host.context.scene != scene and len(objects) == 2 and not any(o.modifiers for o in objects),
              "bake must use only frozen geometry")
        status = invoke(host, options, interactive)
        bevel.width = .0625
        return status

    with patch.object(run, "_invoke", external):
        changed = bt.bake(plan=pending, timeout=120)
    failure(changed, "RESTORE_CONFLICT")
    token = changed["error"]["details"]["recovery"]
    failure(bt.restore_bake(token=token, timeout=90), "RESTORE_CONFLICT")
    check(bevel.width == .0625 and not (root/"pending.png").exists(), "foreign edit lost")
    bevel.width = .12
    layer.update()
    check(success(bt.restore_bake(token=token, timeout=90))["restored"], "restore")
    failure(bt.restore_bake(token=token), "UNKNOWN_RECOVERY")
    check(snapshot() == base, "source, target, selection, or temporary IDs remained")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), results=stats, targets=targets,
                stale=True, conflict=True, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _bake_execute as run
    from BlenderTools import _projection_geometry as geometry
    from blender_phase_one import check, destination, failure, success
    import blender_projection as sample
    sample.bpy, sample.check = bpy, check
    asset, pixels = sample.asset, sample.pixels
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("Projection modifiers")
    bpy.context.window.scene = scene
    try:
        report = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
