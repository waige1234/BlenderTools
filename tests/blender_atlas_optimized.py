"""不同 UV 间距下，使用完全相同的双低模、倒角凹槽、投射射线与 Cycles 预算。"""

import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time
from unittest.mock import patch


SIZE = 128
MARGINS = (4, 6, 8, 9, 11)


def setup(scene):
    with patch.object(fixture, "SIZE", SIZE):
        a, b, high, image = fixture.setup(scene, 0, 0)
    # 保留原例的 U 沿 -Y、V 沿 +X。两岛宽度略有区别，使间隙避开图集正中线。
    for obj, width in ((a, 69), (b, 59)):
        layer = obj.data.uv_layers["Atlas"]
        for loop in obj.data.loops:
            y = obj.data.vertices[loop.vertex_index].co.y
            layer.uv[loop.index].vector.x = (1-y)*width/SIZE
        obj.data.update()
    bpy.context.view_layer.update()
    return a, b, high, image


def shape(obj):
    mesh = obj.data
    return dict(vertices=[list(obj.matrix_world @ v.co) for v in mesh.vertices],
                faces=[list(f.vertices) for f in mesh.polygons], triangles=len(mesh.loop_triangles))


def triangles(mesh):
    layer = mesh.uv_layers["Atlas"]
    return [[[v*SIZE for v in layer.uv[i].vector] for i in tri.loops] for tri in mesh.loop_triangles]


def regions(path, groups):
    """每件按 UV 中线分别读取平面和斜坡的 8 × 8 内区。"""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(list(image.size) == [SIZE, SIZE], "readback dimensions")
        pixels = tuple(image.pixels)
    finally:
        check(not image.users, "readback still referenced")
        bpy.data.images.remove(image, do_unlink=False)
    result = []
    for group in groups:
        xs, ys = zip(*(v for tri in group for v in tri))
        x = int((min(xs)+max(xs))/2)
        for fraction in (.25, .75):
            y = int(min(ys)+fraction*(max(ys)-min(ys)))
            sums = [sum(round(255*pixels[4*(j*SIZE+i)+k]) for i in range(x-4, x+4) for j in range(y-4, y+4))
                    for k in range(3)]
            result.append(dict(center=[x, y], sums=sums))
    return result


def bake(root, scene, objects, margin, kind, snapshot):
    before = snapshot()
    stem = f"{kind.lower()}_{margin}"
    path = root/(stem+".png")
    options = dict(ao_samples=16) if kind == "AO" else dict(normal_y="POS_Y")
    start = perf_counter()
    plan = success(bt.plan_bake_execution(
        object_uids=[o.session_uid for o in objects[:2]], output_dir=str(root), filenames=[path.name],
        bake_type=kind, uv_layer="Atlas", margin_px=margin, source_uids=[objects[2].session_uid],
        geometry_source="EVALUATED", cage_extrusion=.5, max_ray_distance=1., timeout=300, **options))
    plan_s = perf_counter()-start
    check(plan["ready"] and before == snapshot(), plan["blockers"])
    members = plan["report"]["atlas"]["members"]
    check([r["self_overlap"]["island_count"] for r in members] == [1, 1], "island count")
    calls, groups, meshes = [], [], []
    invoke = execute._invoke

    def observe(host, params, interactive):
        temp = host.context.scene
        low, high = host.context.selected_objects
        check(temp != scene and not interactive and temp.cycles.device == "CPU"
              and low == host.context.active_object and params["type"] == kind, "temporary projection")
        projection = members[len(calls)]["projection"]
        low_plan, high_plan = projection["evaluated"]
        check(not low.modifiers and not high.modifiers and geometry._content(low.data) == low_plan["content"]
              and geometry._content(high.data) == high_plan["content"], "frozen geometry")
        groups.append(triangles(low.data))
        meshes.append([shape(low), shape(high)])
        calls.append(dict(samples=temp.cycles.samples, adaptive=temp.cycles.use_adaptive_sampling,
                          seed=temp.cycles.seed, normal_g=temp.render.bake.normal_g,
                          operator_y=params.get("normal_g"), operator_space=params.get("normal_space"),
                          cage_extrusion=params["cage_extrusion"], max_ray_distance=params["max_ray_distance"]))
        return invoke(host, params, interactive)

    with patch.object(execute, "_invoke", observe):
        start, cpu = perf_counter(), process_time()
        reply = success(bt.bake(plan=plan, timeout=300))
        elapsed, used = perf_counter()-start, process_time()-cpu
    check(len(calls) == 2 and meshes[0][1] == meshes[1][1] and reply["restored"]
          and reply["delivered"] == [path.name] and snapshot() == before, "projection restore")
    if kind == "AO":
        check(all(c["samples"] == 16 and not c["adaptive"] for c in calls), calls)
    else:
        check(all(c["normal_g"] == c["operator_y"] == "POS_Y" and c["operator_space"] == "TANGENT"
                  for c in calls), calls)
    atlas = reply["atlas"]
    edge = atlas["edge_check"]
    check(edge["status"] == "PASS" and edge["checked_pixels"] > 0, "padding verification")
    record = root/(stem+".profile.json")
    with record.open("x", encoding="utf8") as stream:
        json.dump(edge["profile"], stream, allow_nan=False)
    pixels = [m["pixels"] for m in atlas["members"]]
    samples = regions(path, groups)
    check(before == snapshot() and digest(path) == edge["png_sha256"], "readback")
    row = dict(source=path.name, profile=record.name, sha256=edge["png_sha256"], kind=kind,
               margin_px=margin, size=SIZE, member_pixels=pixels, core_pixels=sum(pixels),
               coverage=sum(pixels)/(SIZE*SIZE), padded_pixels=edge["checked_pixels"],
               triangles=groups, regions=samples, calls=calls, normal_y=options.get("normal_y"),
               ao_samples=options.get("ao_samples"), bake_restored=True, plan_s=plan_s,
               elapsed_s=elapsed, cpu_s=used, peak_bytes=peak_bytes())
    return row, [meshes[0][0], meshes[1][0], meshes[0][1]]


def _pick(root, rows, plans, before, snapshot, budgets):
    # 档位顺序贯穿预检、独立烘焙和选择，切勿重新生成计划覆盖过期检查。
    candidates = []
    for row in rows:
        if row["kind"] == "AO":
            candidates.append(dict(maps={}, triangles=row["triangles"]))
        candidates[-1]["maps"][row["kind"]] = dict(
            path=str(root/row["source"]), profile=json.loads((root/row["profile"]).read_bytes()))
    results = []
    for tolerance, angle, *span in budgets:
        options = dict(continuous_lod=True) if span else {}
        levels = span[0] if span else [2.5]
        if angle is not None:
            options["normal_maps"] = {"NORMAL": dict(tolerance_degrees=angle, normal_y="POS_Y", receiver_y="POS_Y")}
        start, cpu = perf_counter(), process_time()
        advice = success(bt.atlas_spacing(image_size=[SIZE, SIZE], levels=levels, max_error=tolerance,
                         sample_domain="CONTINUOUS", candidates=candidates, timeout=600, **options))
        elapsed, used = perf_counter()-start, process_time()-cpu
        choice = advice["selection"]
        check(snapshot() == before, "unchanged source")
        if span and choice["status"] == "NO_MATCH":
            check(choice["index"] is None and not choice["bake_args"], "unexpected execution")
            results.append(dict(max_error=tolerance, angle=angle, levels=levels, selection=choice,
                                applied=None, unchanged=True, elapsed_s=elapsed, cpu_s=used))
            continue
        check(choice["status"] == "SELECTED", "selection failed")
        i = choice["index"]
        check(choice["bake_args"]["margin_px"] == plans[i]["margin_px"], "candidate order")
        applied = success(bt.model(plan=plans[i], keep=True, timeout=180))
        try:
            check(applied["pixel_after"]["status"] == "PASS" and applied["evaluated_after"]["unexpected"] == 0
                  and not applied["geometry_changed"], "selected packing")
            current = [triangles(obj.data) for uid in plans[i]["object_uids"]
                       for obj in bpy.context.scene.objects if obj.session_uid == uid]
            # 求值修改器可更换对角线，直接比较每件所有面角坐标的集合。
            def vertices(groups):
                return [sorted({tuple(uv) for tri in group for uv in tri}) for group in groups]
            check(vertices(current) == vertices(candidates[i]["triangles"]), "replayed different UVs")
        finally:
            check(success(bt.restore_model(token=applied["recovery"], timeout=180))["restored"], "winner restore")
        check(before == snapshot(), "winner source state")
        results.append(dict(max_error=tolerance, selection=choice, applied=current, restored=True,
                            elapsed_s=elapsed, cpu_s=used))
        if angle is not None:
            results[-1]["angle"] = angle
        if span:
            results[-1]["levels"] = levels
    return results


def exercise(root, scene, budgets):
    a, b, high, image = setup(scene)
    objects = (a, b, high)
    ids = [a.session_uid, b.session_uid]

    def snapshot():
        return (state.selection(), scene.cycles.samples, scene.cycles.seed, scene.cycles.use_adaptive_sampling,
                scene.render.bake.normal_g, [state._object(o) for o in objects],
                [geometry._input(o) for o in objects], [state._material(o.data.materials[0]) for o in (a, b)],
                state._image(bpy, image, [4*SIZE*SIZE]),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    original = [shape(o) for o in objects]
    source_uv = [triangles(o.data) for o in (a, b)]
    before = snapshot()
    evaluated, rows, plans = None, [], []
    for margin in MARGINS:
        args = dict(object_uids=ids, layer="Atlas", image_size=[SIZE, SIZE], timeout=180)
        baseline = success(bt.plan_uv_pack(**args, margin_px=margin))
        options = dict(levels=[2.5], max_error=8) if margin == 9 else dict(margin_px=margin)
        if margin == 9 and len(budgets[0]) == 3:
            options.update(levels=[1.75, 2.5], continuous_lod=True)
        start, cpu = perf_counter(), process_time()
        plan = success(bt.plan_uv_pack(**args, optimize=True, **options))
        check(plan["ready"] and baseline["ready"] and before == snapshot() and plan["changed_objects"] == 2
              and plan["overlap_before"]["unexpected"] == 1, plan["blockers"])
        plans.append(json.loads(json.dumps(plan)))
        refinement = plan["optimization"]
        check(plan["margin_px"] == margin and plan["scale"] > baseline["scale"] == refinement["baseline_scale"]
              and plan["args"]["optimize"] and ("margin_px" in plan["args"]) == (margin != 9)
              and all(plan["args"][k] == v for k, v in options.items()), "recommended spacing and scale")
        preview = success(bt.model(plan=json.loads(json.dumps(plan)), timeout=180))
        check(preview["restored"] and before == snapshot(), "preview restore")
        kept = success(bt.model(plan=json.loads(json.dumps(plan)), keep=True, timeout=180))
        pack_s, pack_cpu_s = perf_counter()-start, process_time()-cpu
        try:
            check(not kept["geometry_changed"] and kept["attributes_verified"] and len(kept["copies"]) == 2
                  and kept["evaluated_after"]["unexpected"] == 0 and kept["pixel_after"]["status"] == "PASS",
                  "temporary packing")
            for kind in ("AO", "NORMAL"):
                row, geometry_now = bake(root, scene, objects, margin, kind, snapshot)
                if evaluated is None:
                    evaluated = geometry_now
                check(geometry_now == evaluated, "different projection geometry")
                row.update(scale=plan["scale"], baseline_scale=baseline["scale"], preview_restored=True,
                           optimization=refinement, pack_args=dict(options, optimize=True),
                           gap_px=kept["pixel_after"]["min_gap_px"], pack_s=pack_s, pack_cpu_s=pack_cpu_s)
                rows.append(row)
                print(kind, margin, row["scale"], row["core_pixels"], row["elapsed_s"], flush=True)
        finally:
            check(success(bt.restore_model(token=kept["recovery"], timeout=180))["restored"], "pack restore")
        check(before == snapshot(), "source changed")
        for row in rows[-2:]:
            row["restored"] = True
    decisions = _pick(root, rows, plans, before, snapshot, budgets)
    return dict(rows=rows, decisions=decisions, device="CPU", size=SIZE, original=original, evaluated=evaluated,
                source_uv=source_uv, peak_bytes=peak_bytes(), restored=True)


def run(script, budgets):
    global bpy, bt, state, geometry, execute, check, destination, digest, success, peak_bytes, fixture, sample, atlas
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _projection_geometry as geometry, _bake_execute as execute
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_conventions as fixture
    import blender_projection as sample
    import blender_atlas_bake as atlas

    fixture.bpy = sample.bpy = atlas.bpy = bpy
    fixture.sample, fixture.atlas = sample, atlas
    root = destination(script)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    original, selection = bpy.context.scene, state.selection()
    scene = bpy.data.scenes.new("Pack and project")
    bpy.context.window.scene = scene
    try:
        receipt = exercise(root, scene, budgets)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == selection and not bpy.data.filepath, "factory")
    receipt.update(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False, indent=2)


if __name__ == "__main__":
    run(__file__, ((0, None), (8, None), (16, None)))
