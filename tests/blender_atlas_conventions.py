"""双低模共图。对照同一凹槽与 UV 下的切线法线 Y 方向和环境遮蔽采样数。"""

from array import array
import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time
from unittest.mock import patch


SIZE = 512
CASES = (("normal_pos", "NORMAL", "POS_Y"), ("normal_neg", "NORMAL", "NEG_Y"),
         *((f"ao_{n}", "AO", n) for n in (1, 4, 16, 64)))


def regions(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(tuple(image.size) == (SIZE, SIZE), "image dimensions")
        values = array("f", [0])*len(image.pixels)
        image.pixels.foreach_get(values)
    finally:
        check(not image.users, "readback ownership")
        bpy.data.images.remove(image, do_unlink=False)
    results = []
    for x, y in ((131, 136), (131, 376), (380, 136), (380, 376)):
        sums, squares = [0]*3, [0]*3
        for j in range(y-16, y+16):
            for i in range(x-16, x+16):
                for channel in range(3):
                    v = round(255*values[4*(j*SIZE+i)+channel])
                    sums[channel] += v
                    squares[channel] += v*v
        results.append(dict(center=[x, y], sums=sums, squares=squares))
    return results


def setup(scene, border, half_gap):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.seed = 0
    scene.cycles.samples = 11
    scene.cycles.use_adaptive_sampling = True
    scene.render.bake.normal_g = "POS_Y"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Projection atlas", SIZE, SIZE, alpha=False)
    image.pixels[0] = .75
    left = sample.asset(scene, "Left", [(0, 0), (.5, 0)])
    right = sample.asset(scene, "Right", [(.5, 0), (1, 0)])
    high = sample.asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    bevel = high.modifiers.new("Bevel", "BEVEL")
    bevel.width, bevel.segments, bevel.limit_method = .06, 4, "ANGLE"
    for index, obj in enumerate((left, right)):
        obj.data.materials.append(atlas.material(obj.name, image, (0., 0., 0.)))
        uv = obj.data.uv_layers.new(name="Atlas")
        lo, hi = ((border, SIZE//2-half_gap), (SIZE//2+half_gap, SIZE-border))[index]
        # U 指向世界 -Y，V 指向 +X。槽底沿 V 起伏，故应在绿通道观察到相反的斜坡。
        for loop in obj.data.loops:
            x, y = obj.data.vertices[loop.vertex_index].co[:2]
            uv.uv[loop.index].vector = ((lo if y else hi)/SIZE, (border+(SIZE-2*border)*(2*x-index))/SIZE)
        obj.data.update()
        obj.modifiers.new("Triangles", "TRIANGULATE")
        obj.select_set(True)
    layer = bpy.context.view_layer
    layer.objects.active = left
    layer.update()
    return left, right, high, image


def conflict(root, scene, plan, snapshot):
    """在首件 AO 返回后篡改临时场景，证明第二件与交付均未继续。"""
    before = snapshot()
    invoke, changed = execute._invoke, []

    def alter(host, options, interactive):
        temp = host.context.scene
        check(not changed and temp != scene and temp.cycles.samples == 1, "unexpected temporary target")
        status = invoke(host, options, interactive)
        changed.append(temp.session_uid)
        temp.cycles.samples = 7
        return status

    with patch.object(execute, "_invoke", alter):
        result = bt.bake(plan=plan, timeout=900)
    failure(result, "RESTORE_CONFLICT")
    details = result["error"]["details"]
    token = details["recovery"]
    failure(bt.restore_bake(token=token, timeout=300), "RESTORE_CONFLICT")
    temp = next(s for s in bpy.data.scenes if s.session_uid == changed[0])
    check(len(changed) == 1 and temp != scene and temp.cycles.samples == 7 and not details["delivered"]
          and not (root/"ao_1.png").exists(), "temporary conflict protection")
    temp.cycles.samples = 1
    restored = success(bt.restore_bake(token=token, timeout=300))
    check(restored["restored"] and snapshot() == before, "temporary scene cleanup")
    failure(bt.restore_bake(token=token), "UNKNOWN_RECOVERY")
    return dict(interrupted_members=len(changed), blocked_restore=True, restored=True)


def exercise(root, scene, *, border=16, half_gap=9, margin=8, cases=CASES):
    left, right, high, image = setup(scene, border, half_gap)
    ids = [left.session_uid, right.session_uid]

    def snapshot():
        return (state.selection(), scene.cycles.samples, scene.cycles.seed, scene.cycles.use_adaptive_sampling,
                scene.render.bake.normal_g, [state._object(obj) for obj in (left, right, high)],
                [geometry._input(obj) for obj in (left, right, high)],
                [state._material(obj.data.materials[0]) for obj in (left, right)],
                state._image(bpy, image, [4*SIZE*SIZE]),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    before = snapshot()
    rows, conflicts = [], {}
    for stem, kind, value in cases:
        key = "normal_y" if kind == "NORMAL" else "ao_samples"
        filename = stem+".png"
        options = {key: value}
        start = perf_counter()
        plan = success(bt.plan_bake_execution(
            object_uids=ids, output_dir=str(root), filenames=[filename], uv_layer="Atlas",
            bake_type=kind, margin_px=margin, source_uids=[high.session_uid], geometry_source="EVALUATED",
            cage_extrusion=.5, max_ray_distance=1., timeout=900, **options))
        plan_s = perf_counter()-start
        check(plan["ready"] and plan["args"][key] == value, plan["blockers"])
        members = plan["report"]["atlas"]["members"]
        check(len(members) == 2 and all(m["projection"][key] == value for m in members), "member plan")
        check(snapshot() == before, "preflight changed state")
        if stem in ("normal_pos", "ao_1"):
            block, prop, changed = ((scene.render.bake, "normal_g", "NEG_Y") if kind == "NORMAL"
                                    else (scene.cycles, "samples", 9))
            original = getattr(block, prop)
            setattr(block, prop, changed)
            try:
                failure(bt.bake(plan=plan, timeout=900), "STALE_PLAN")
                check(getattr(block, prop) == changed and not (root/filename).exists(), "source overwritten")
            finally:
                setattr(block, prop, original)
            check(snapshot() == before, "stale plan changed state")
            conflicts[prop] = True
        if stem == "ao_1":
            conflicts["temporary"] = conflict(root, scene, plan, snapshot)

        calls, invoke = [], execute._invoke

        def observe(host, params, interactive):
            temp = host.context.scene
            check(temp != scene and not interactive and params["type"] == kind, "independent bake")
            calls.append(dict(samples=temp.cycles.samples, adaptive=temp.cycles.use_adaptive_sampling,
                              seed=temp.cycles.seed, normal_g=temp.render.bake.normal_g,
                              operator_y=params.get("normal_g"), operator_space=params.get("normal_space")))
            return invoke(host, params, interactive)

        with patch.object(execute, "_invoke", observe):
            start, cpu = perf_counter(), process_time()
            result = success(bt.bake(plan=plan, timeout=900))
            elapsed, used = perf_counter()-start, process_time()-cpu
        check(len(calls) == 2 and result["projection"][key] == value and result["restored"] and
              result["delivered"] == [filename], "execution receipt")
        if kind == "NORMAL":
            check(all(c["normal_g"] == c["operator_y"] == value and c["operator_space"] == "TANGENT"
                      for c in calls), calls)
        else:
            check(all(c["samples"] == value and not c["adaptive"] for c in calls), calls)
        coverage = result["atlas"]
        edge = coverage["edge_check"]
        width, height = SIZE//2-half_gap-border, SIZE-2*border
        core, grown = 2*width*height, 2*(width+2*margin)*(height+2*margin)
        check([m["pixels"] for m in coverage["members"]] == [core//2]*2
              and coverage["uncovered"] == SIZE*SIZE-core and coverage["padding"]["padded_pixels"] == grown-core
              and edge["complete"] and edge["status"] == "PASS" and edge["checked_pixels"] == grown-core
              and not edge["contaminated_pixels"], "coverage or padding")
        profile = stem+".json"
        with (root/profile).open("x", encoding="utf8") as stream:
            json.dump(edge["profile"], stream, allow_nan=False)
        checksum = digest(root/filename)
        check(checksum == edge["png_sha256"], "changed PNG")
        samples = regions(root/filename)
        check(snapshot() == before, "source, selection or temporary state changed")
        row = dict(source=filename, profile=profile, kind=kind, normal_y=options.get("normal_y"),
                   ao_samples=options.get("ao_samples"), calls=calls, sha256=checksum,
                   elapsed_s=elapsed, cpu_s=used, plan_s=plan_s, peak_bytes=peak_bytes(), regions=samples,
                   size=SIZE, margin_px=margin, core_pixels=core, padded_pixels=grown-core,
                   remaining=SIZE*SIZE-grown, restored=True)
        rows.append(row)
        print(stem, elapsed, used, row["peak_bytes"], flush=True)
    return rows, conflicts


def run(script, *, guarded=False):
    global bpy, bt, state, geometry, execute, check, destination, digest, failure, success
    global peak_bytes, sample, atlas
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _projection_geometry as geometry, _bake_execute as execute
    from blender_phase_one import check, destination, digest, failure, success
    from blender_atlas_large import peak_bytes
    import blender_projection as sample
    import blender_atlas_bake as atlas

    sample.bpy, sample.check, atlas.bpy = bpy, check, bpy
    root = destination(script)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("Atlas conventions")
    bpy.context.window.scene = scene
    try:
        if guarded:
            advice = success(bt.atlas_spacing(image_size=[SIZE, SIZE], levels=[4.5]))
            check(advice["feasible"] and advice["gap_px"] == 2*advice["margin_px"] == 94, advice)
            p = advice["margin_px"]
            rows, conflicts = exercise(root, scene, border=p, half_gap=p, margin=p,
                                       cases=(CASES[0], CASES[1], CASES[-1]))
        else:
            rows, conflicts = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "factory scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                       peak_bytes=peak_bytes(), restored=True, device="CPU", rows=rows, conflicts=conflicts),
                  stream, allow_nan=False)


if __name__ == "__main__":
    run(__file__)
