"""独立工厂后台。两件共图，逐像素检查发光、法线、遮蔽和冲突恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def material(name, image, rgb):
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (*rgb, 1.)
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    tree.nodes.active = node
    return mat


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Shared", 32, 32, alpha=False)
    image.pixels[0] = .75
    a = sample.asset(scene, "Left", [(0, 0), (.5, 0)])
    b = sample.asset(scene, "Right", [(.5, 0), (1, 0)])
    high = sample.asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    for obj, color in [(a, (1., 0., 0.)), (b, (0., 1., 0.))]:
        obj.data.materials.append(material(obj.name, image, color))
        uv = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y = obj.data.vertices[loop.vertex_index].co[:2]
            uv.uv[loop.index].vector = (x*.875 + (.125 if obj == b else 0.), y)
    layer = bpy.context.view_layer
    layer.objects.active = a
    a.select_set(True)
    layer.update()
    ids = [a.session_uid, b.session_uid]

    def snapshot():
        return ([state.source(uid, evaluated=True) for uid in ids], state.selection(),
                state._object(high), [geometry._input(obj) for obj in (a, b, high)],
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    def plan(name, kind="EMIT"):
        layer.update()
        before = snapshot()
        options = {} if kind == "EMIT" else dict(source_uids=[high.session_uid],
            geometry_source="EVALUATED", cage_extrusion=.5, max_ray_distance=1.)
        data = success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[name],
                                               uv_layer="Atlas", bake_type=kind, timeout=120, **options))
        check(before == snapshot(), "preflight touched data")
        return json.loads(json.dumps(data, allow_nan=False))

    def blocked(code):
        p = plan("blocked.png")
        check(not p["ready"] and code in p["blockers"], (code, p["blockers"]))

    def bake(name, kind):
        p = plan(name, kind)
        check(p["ready"] and p["report"]["atlas"]["cross_uv"]["status"] == "PASS", p["blockers"])
        before = snapshot()
        reply = success(bt.bake(plan=p, timeout=120))
        check(reply["restored"] and reply["delivered"] == [name], reply)
        check(snapshot() == before, "scene changed")
        pixels = sample.pixels(root/name)
        check(snapshot() == before, "readback changed originals")
        coverage = reply["atlas"]
        check([r["pixels"] for r in coverage["members"]] == [448, 448]
              and coverage["uncovered"] == 128, coverage)
        failure(bt.bake(plan=p, timeout=120), "STALE_PLAN")
        return [pixels[i:i+3] for i in range(0, len(pixels), 4)], coverage

    base = snapshot()
    right = b.data.uv_layers["Atlas"]
    right.name = "Other"
    blocked("MISSING_UV")
    right.name = "Atlas"
    node = b.data.materials[0].node_tree.nodes.active
    other = bpy.data.images.new("Other", 32, 32)
    node.image = other
    blocked("ATLAS_IMAGE_MISMATCH")
    node.image = image
    check(not other.users, "image reference")
    bpy.data.images.remove(other, do_unlink=False)
    for item in right.uv:
        item.vector.x -= .5625
    blocked("ATLAS_CROSS_OVERLAP")
    for item in right.uv:
        item.vector.x += .5625
    p = plan("pending.png")
    check(p["ready"], p["blockers"])
    right.uv[0].vector.x += .03125
    failure(bt.bake(plan=p, timeout=120), "STALE_PLAN")
    right.uv[0].vector.x -= .03125
    old_pixel = image.pixels[0]
    image.pixels[0] = .125
    failure(bt.bake(plan=p, timeout=120), "STALE_PLAN")
    image.pixels[0] = old_pixel
    layer.update()
    check(snapshot() == base and not list(root.iterdir()), "preflight protection")
    colors, coverage = bake("emit.png", "EMIT")
    check(all(rgb == ([255, 0, 0] if i%32 < 14 else [0, 255, 0] if i%32 >= 18 else [0, 0, 0])
              for i, rgb in enumerate(colors)), colors[:32])
    blocked_path = plan("emit.png")
    check("OUTPUT_OCCUPIED" in blocked_path["blockers"], "overwrote output")

    invoke = run._invoke
    calls = []

    def external(host, options, interactive):
        calls.append(host.context.scene.session_uid)
        result = invoke(host, options, interactive)
        if len(calls) == 1:
            right.uv[0].vector.x += .03125
        return result

    with patch.object(run, "_invoke", external):
        changed = bt.bake(plan=p, timeout=120)
    failure(changed, "RESTORE_CONFLICT")
    token = changed["error"]["details"]["recovery"]
    failure(bt.restore_bake(token=token, timeout=90), "RESTORE_CONFLICT")
    check(len(calls) == 1 and right.uv[0].vector.x == .59375 and not (root/"pending.png").exists(),
          "foreign modification or partial output")
    right.uv[0].vector.x -= .03125
    layer.update()
    check(success(bt.restore_bake(token=token, timeout=90))["restored"], "restore")
    failure(bt.restore_bake(token=token), "UNKNOWN_RECOVERY")
    check(snapshot() == base, "conflict cleanup")

    b.select_set(True)
    for obj in (a, b):
        obj.modifiers.new("Triangles", "TRIANGULATE")
    mod = high.modifiers.new("Bevel", "BEVEL")
    mod.width = .06
    mod.segments = 4
    mod.limit_method = "ANGLE"
    layer.update()
    base = snapshot()
    mod.show_render = False
    check("MODIFIER_VISIBILITY_MISMATCH" in plan("bad.png", "AO")["blockers"], "render mismatch")
    mod.show_render = True
    layer.update()
    normal, nmap = bake("normal.png", "NORMAL")
    ao, amap = bake("ao.png", "AO")
    row = slice(512, 544)
    check(normal[512+9][0] > 200 and normal[512+22][0] < 60, normal[row])
    check(ao[512+2][0] > 240 and ao[512+29][0] > 240
          and min(v[0] for v in ao[row][:14]) < 220 and min(v[0] for v in ao[row][18:]) < 220, ao[row])
    check(snapshot() == base, "evaluated source or target changed")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), restored=True,
                conflict=True, stale=True, occupied=True, emit=coverage, normal=nmap, ao=amap,
                normal_row=normal[row], ao_row=ao[row])


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _bake_execute as run, _projection_geometry as geometry
    from blender_phase_one import check, destination, failure, success
    import blender_projection as sample
    sample.bpy, sample.check = bpy, check
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("Atlas")
    bpy.context.window.scene = scene
    try:
        report = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
