"""工厂后台独立样例。按两种分辨率复读并核对三通道的正文、边距和恢复效果。"""

from array import array
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def pixels(path, n):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(tuple(image.size) == (n, n), "size changed")
        data = [round(v*255) for v in image.pixels]
        return [data[i:i+3] for i in range(0, len(data), 4)]
    finally:
        check(image.users == 0, "unexpected image user")
        bpy.data.images.remove(image, do_unlink=False)


def exercise(root, scene, n, pad):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 32
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Shared", n, n, alpha=False)
    image.pixels[0] = .75
    a = sample.asset(scene, "Left", [(0, 0), (.25, 0), (.5, 0)])
    b = sample.asset(scene, "Right", [(.5, 0), (1, 0)])
    high = sample.asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    for obj, color in [(a, (1., 0., 0.)), (b, (0., 1., 0.))]:
        obj.data.materials.append(atlas.material(obj.name, image, color))
        uv = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y = obj.data.vertices[loop.vertex_index].co[:2]
            uv.uv[loop.index].vector = (x*.625 + (.25 if obj == b else .125), .125+y*.75)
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

    def plan(name, margin=pad, kind="EMIT"):
        layer.update()
        before = snapshot()
        opts = {} if kind == "EMIT" else dict(source_uids=[high.session_uid],
            geometry_source="EVALUATED", cage_extrusion=.5, max_ray_distance=1.)
        data = success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[name],
                                               uv_layer="Atlas", bake_type=kind, margin_px=margin,
                                               timeout=120, **opts))
        check(before == snapshot(), "preflight wrote data")
        return json.loads(json.dumps(data, allow_nan=False))

    def run(p):
        check(p["ready"], p["blockers"])
        check(p["report"]["atlas"]["island_self_overlap_checked"], "self check")
        check(p["report"]["bake_options"]["margin"] == 0, "native margin must stay disabled")
        before = snapshot()
        reply = success(bt.bake(plan=p, timeout=180))
        check(reply["restored"] and len(reply["delivered"]) == 1, "delivery")
        data = pixels(root/reply["delivered"][0], n)
        check(snapshot() == before, "bake or readback changed originals")
        return data, reply["atlas"]

    base = snapshot()
    left = a.data.uv_layers["Atlas"]
    fold = [i for i, item in enumerate(left.uv) if item.vector.x == .4375]
    for index in fold:
        left.uv[index].vector.x = .125
    blocked = plan("folded.png", margin=0)
    check("ATLAS_SELF_OVERLAP" in blocked["blockers"], blocked["blockers"])
    for index in fold:
        left.uv[index].vector.x = .4375
    layer.update()
    check(snapshot() == base, "fold baseline")
    conflict = plan("gap.png", margin=3)
    check(("ATLAS_MARGIN_CONFLICT" in conflict["blockers"]) == (n == 32), conflict["blockers"])
    check(conflict["ready"] == (n == 64), "resolution-sensitive margin")

    x0, x1 = n//8, n*7//16
    y0, y1 = n//8, n*7//8
    inside = (x1-x0)*(y1-y0)
    grown = (x1-x0+2*pad)*(y1-y0+2*pad)-inside
    stats = {}
    for kind in ("EMIT", "NORMAL", "AO"):
        if kind == "NORMAL":
            for obj in (a, b):
                obj.modifiers.new("Triangulate", "TRIANGULATE")
            mod = high.modifiers.new("Bevel", "BEVEL")
            mod.width, mod.segments, mod.limit_method = .06, 4, "ANGLE"
        stem = kind.lower()+str(n)
        plain, baseline = run(plan(stem+"_plain.png", 0, kind))
        check("padding" not in baseline and "edge_check" not in baseline, "legacy output")
        p = plan(stem+".png", pad, kind)
        check(p["report"]["atlas"]["margin_check"]["complete"], "incomplete preflight")
        padded, result = run(p)
        edge = result["edge_check"]
        actual = result["padding"]
        check(edge["status"] == "PASS" and edge["complete"] and edge["contaminated_pixels"] == 0,
              "edge readback")
        check([r["pixels"] for r in result["members"]] == [inside, inside] and
              result["uncovered"] == n*n-2*inside and actual["padded_pixels"] == 2*grown
              and actual["remaining"] == n*n-2*(inside+grown), "coverage")
        delta = 0
        for i, (before, after) in enumerate(zip(plain, padded)):
            x, y = i%n, i//n
            right = x >= n//2
            u = n-1-x if right else x
            core = x0 <= u < x1 and y0 <= y < y1
            region = x0-pad <= u < x1+pad and y0-pad <= y < y1+pad
            if core or not region:
                check(before == after, (kind, n, x, y, before, after))
            if kind == "EMIT":
                wanted = ([0, 255, 0] if right else [255, 0, 0]) if region else [0, 0, 0]
                check(after == wanted, (n, x, y, after, wanted))
            delta += before != after
        center = [padded[(n//2)*n+x] for x in (x0, x1-1, x1, n-x1-1, n-x1, n-x0-1)]
        check(delta and (kind != "EMIT" or delta == 2*grown), (kind, delta))
        if kind == "NORMAL":
            check(center[2][0] > 128 and center[3][0] < 128, center)
        if kind == "AO":
            check(0 < center[2][0] < 245 and 0 < center[3][0] < 245, center)
        stats[kind] = dict(center=center, changed=delta, checked=edge["checked_pixels"])
        check("OUTPUT_OCCUPIED" in plan(stem+".png", pad, kind)["blockers"], "occupied")
    return dict(size=n, margin_px=pad, inside=2*inside, padded=2*grown, remaining=n*n-2*(inside+grown),
                channels=stats, gap_blocked=not conflict["ready"], folded_blocked=True,
                protection=protect(root, plan, snapshot, b) if n == 32 else None)


def protect(root, plan, snapshot, low):
    before = snapshot()
    p = plan("external.png", kind="NORMAL")
    original = execute._invoke
    def coord():
        return low.data.uv_layers["Atlas"].uv[0].vector

    def set_x(value):
        coord().x = value
        low.data.update()

    x = coord().x

    def external(host, options, interactive):
        result = original(host, options, interactive)
        set_x(x + .015625)
        return result

    with patch.object(execute, "_invoke", external):
        reply = bt.bake(plan=p, timeout=180)
    failure(reply, "RESTORE_CONFLICT")
    token = reply["error"]["details"]["recovery"]
    failure(bt.restore_bake(token=token, timeout=120), "RESTORE_CONFLICT")
    check(coord().x != x and not (root/"external.png").exists(), "overwrote external edit")
    set_x(x)
    bpy.context.view_layer.update()
    recovered = bt.restore_bake(token=token, timeout=120)
    if not recovered["ok"]:
        backend.verify(execute._conflicts[token])
    check(success(recovered)["restored"], "recovery")
    check(snapshot() == before, "external restore")

    original_check = backend.inspect_stage

    def replace_stage(record):
        path = Path(record["layout"]["directory"])/"replaced.png"
        # 备份移出暂存目录，保持清单完全一致，单独触发身份检查。
        backup = path.rename(root/"saved-stage.bin")
        with path.open("xb") as stream:
            stream.write(backup.read_bytes())
        original_check(record)

    extend = margin.pad_atlas

    def contaminate(result, owners, width, height, pixels):
        info = extend(result, owners, width, height, pixels)
        k = 4*(width*16+14)
        result[k:k+4] = array("f", [1., 0., 1., 1.])
        return info

    for name, module, key, injected, code in (
            ("replaced.png", backend, "inspect_stage", replace_stage, "OUTPUT_CHANGED"),
            ("contaminated.png", margin, "pad_atlas", contaminate, "ATLAS_EDGE_CONTAMINATION")):
        p = plan(name, kind="NORMAL")
        with patch.object(module, key, injected):
            failed = bt.bake(plan=p, timeout=180)
        failure(failed, code)
        details = failed["error"]["details"]
        check(details["restored"] and "resume" not in details and not (root/name).exists()
              and (Path(details["staging"])/name).is_file(), "failed check bypass")
        check(snapshot() == before, "failure cleanup")
    return dict(external=True, replacement=True, contamination=True, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _atlas_bake as backend, _atlas_margin as margin
    from BlenderTools import _bake_state as state, _bake_execute as execute, _projection_geometry as geometry
    from blender_phase_one import check, destination, failure, success
    import blender_projection as sample
    import blender_atlas_bake as atlas
    sample.bpy, sample.check, atlas.bpy = bpy, check, bpy
    root = destination(__file__)
    original_scene = bpy.context.scene
    rows = []
    for size, padding in ((64, 3), (32, 1)):
        scene = bpy.data.scenes.new("Padded atlas")
        bpy.context.window.scene = scene
        try:
            rows.append(exercise(root, scene, size, padding))
        finally:
            bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), restored=True,
                       results=sorted(rows, key=lambda row: row["size"])), stream, allow_nan=False)
