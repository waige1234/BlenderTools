"""只在空白工厂后台执行。对照两个高模，回读切线法线与 AO 数据，检查冲突与恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def asset(scene, name, profile):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, z) for x, z in profile for y in (0, 1)], [],
                     [(i, i+2, i+3, i+1) for i in range(0, len(profile)*2-2, 2)])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(tuple(image.size) == (32, 32), "output dimensions")
        return [round(x*255) for x in image.pixels]
    finally:
        check(not image.users, "external image reference")
        bpy.data.images.remove(image, do_unlink=False)


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 32
    scene.cycles.device = "CPU"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    low = asset(scene, "Low", [(0, 0), (1, 0)])
    high = asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    flat = asset(scene, "Plane", [(0, .4), (1, .4)])
    layer = low.data.uv_layers.new(name="Atlas")
    for loop in low.data.loops:
        layer.uv[loop.index].vector = low.data.vertices[loop.vertex_index].co[:2]
    mat = bpy.data.materials.new("Template")
    low.data.materials.append(mat)
    image = bpy.data.images.new("Original", 32, 32, alpha=False)
    image.pixels[0] = .75
    tree = mat.node_tree
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    tree.nodes.active = node
    bpy.context.view_layer.objects.active = low
    low.select_set(True)
    bpy.context.view_layer.update()

    def snapshot():
        return (state.source(low.session_uid), state.selection(), projection._static(high),
                projection._static(flat), [sorted((v.session_uid, v.users) for v in values) for values in
                (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    def plan(kind, obj, filename, **kwargs):
        before = snapshot()
        p = success(bt.plan_bake_execution(object_uid=low.session_uid, output_dir=str(root),
                                          filenames=[filename], bake_type=kind, source_uids=[obj.session_uid],
                                          cage_extrusion=.5, max_ray_distance=1., timeout=90, **kwargs))
        check(before == snapshot(), "preflight wrote data")
        return json.loads(json.dumps(p, allow_nan=False))

    base = snapshot()
    check(not plan("AO", high, "bad.png", interactive=True)["ready"], "window must be blocked")
    scene.render.bake.use_selected_to_active = True
    check(plan("NORMAL", high, "flag.png")["ready"], "projection overrides the selection setting")
    scene.render.bake.use_selected_to_active = False
    pending = plan("NORMAL", high, "stale.png")
    check(pending["ready"], pending)
    point = high.data.vertices[0]
    saved = tuple(point.co)
    point.co.x += .125
    high.data.update()
    failure(bt.bake(plan=pending, timeout=90), "STALE_PLAN")
    point.co = saved
    high.data.update()
    bpy.context.view_layer.update()
    check(snapshot() == base and not list(root.iterdir()), "stale guard")

    high.location.x = 1.
    failure(bt.bake(plan=pending, timeout=90), "STALE_PLAN")
    high.location.x = 0.
    bpy.context.view_layer.update()
    check(snapshot() == base, "source transform")
    stats = {}
    for kind in ("NORMAL", "AO"):
        samples = []
        for obj in (high, flat):
            name = kind.lower()+"_"+obj.name+".png"
            request = plan(kind, obj, name)
            check(request["ready"], request)
            result = success(bt.bake(plan=request, timeout=120))
            check(result["restored"] and result["delivered"] == [name], result)
            check(snapshot() == base, "originals or IDs changed")
            samples.append(pixels(root/name))
            check(snapshot() == base, "pixel read failed to restore")
            failure(bt.bake(plan=request, timeout=90), "STALE_PLAN")
            check("OUTPUT_OCCUPIED" in plan(kind, obj, name)["blockers"], "occupied destination")
        changed, control = samples
        delta = sum(changed[i:i+3] != control[i:i+3] for i in range(0, len(control), 4))
        center = [changed[(16*32+x)*4:(16*32+x)*4+3] for x in (4, 12, 16, 20, 27)]
        stats[kind] = dict(delta=delta, center=center, reference=control[0:3])
        check(delta > 100, "must observe high geometry")
        if kind == "NORMAL":
            check(all(abs(v-e) < 3 for v, e in zip(control[:3], (128, 128, 255))) and
                  center[1][0] > 200 and center[3][0] < 55 and center[1][2] > 200, stats)
        else:
            check(control[0] > 248 and center[0][0] > 248 and min(p[0] for p in center) < 220 and
                  all(len(set(p)) == 1 for p in center), stats)

    original_invoke = run._invoke

    def external(host, options, interactive):
        check(host.context.scene != scene and len(host.context.selected_objects) == 2, "scene isolation")
        status = original_invoke(host, options, interactive)
        high.data.vertices[0].co.x += .125
        high.data.update()
        return status

    twin = success(bt.plan_bake_execution(
        object_uid=low.session_uid, output_dir=str(root), filenames=["pair.png"],
        bake_type="NORMAL", source_uids=[flat.session_uid, high.session_uid],
        cage_extrusion=.5, max_ray_distance=1., timeout=90))
    check(twin["ready"] and len(twin["report"]["projection"]["sources"]) == 2, "multi-source")
    check(success(bt.bake(plan=twin, timeout=120))["restored"], "pair bake")
    check(pixels(root/"pair.png") == pixels(root/"normal_Plane.png") and snapshot() == base, "nearest hit")
    p = plan("NORMAL", high, "conflict.png")
    with patch.object(run, "_invoke", external):
        reply = bt.bake(plan=p, timeout=120)
    failure(reply, "RESTORE_CONFLICT")
    token = reply["error"]["details"]["recovery"]
    failure(bt.restore_bake(token=token), "RESTORE_CONFLICT")
    check(tuple(high.data.vertices[0].co) != saved and not (root/"conflict.png").exists(), "foreign edit")
    high.data.vertices[0].co = saved
    high.data.update()
    bpy.context.view_layer.update()
    check(success(bt.restore_bake(token=token))["restored"], "recovery")
    failure(bt.restore_bake(token=token), "UNKNOWN_RECOVERY")
    check(snapshot() == base, "restoration")
    with patch.object(run, "_invoke", return_value={"CANCELLED"}):
        aborted = bt.bake(plan=p, timeout=120)
    failure(aborted, "CANCELLED")
    check(snapshot() == base and not (root/"conflict.png").exists(), "cancellation")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), results=stats, restored=True,
                stale=True, conflict=True, occupied=True, nearest_hit=True, simulated_cancel=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _bake_execute as run, _projection as projection
    from blender_phase_one import check, destination, failure, success
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("Projection")
    bpy.context.window.scene = scene
    try:
        report = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
