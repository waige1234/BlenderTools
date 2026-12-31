"""两件独立网格。固定梯形旁按容限排入凹 L，检查核心面积、交付像素与恢复。"""

import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


SIZE = 128
LEVEL = 2.5
CASES = (("strict", 0), ("medium", 8), ("tight", 32))


def advice(tolerance):
    return success(bt.atlas_spacing(image_size=[SIZE, SIZE], levels=[LEVEL], filters=["TRILINEAR"],
                                    sample_domain="CONTINUOUS", max_error=tolerance, timeout=120))


def member(scene, image, name, points, faces, color, fixed=False):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x/SIZE, y/SIZE, 0) for x, y in points], [], faces)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    uv = mesh.uv_layers.new(name="Atlas")
    for loop in mesh.loops:
        x, y = points[loop.vertex_index]
        uv.uv[loop.index].vector = (x/SIZE, y/SIZE)
    if fixed:
        uv.pin_ensure().data[0].value = True
    mesh.materials.append(sample.material(name, image, color))
    mesh.update()
    return obj


def triangles(obj):
    mesh = obj.data
    uv = mesh.uv_layers["Atlas"].uv
    return [[[value*SIZE for value in uv[i].vector] for i in tri.loops] for tri in mesh.loop_triangles]


def setup():
    scene = bpy.data.scenes.new("Adaptive")
    bpy.context.window.scene = scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Shared", SIZE, SIZE, alpha=False)
    image.pixels[0] = .75
    # 固定岛右缘为 x=53，最后一列核心位于 x=52。上方斜边避开像素中心。
    red = member(scene, image, "Fixed", [(14, 14), (53, 14), (53, 112), (14, 74)],
                 [(0, 1, 2, 3)], (1., 0., 0.), True)
    green = member(scene, image, "Movable",
                   [(17, 16), (46, 16), (69, 16), (17, 54), (46, 54), (69, 54), (17, 112), (46, 112)],
                   [(0, 1, 4, 3), (1, 2, 5, 4), (3, 4, 7, 6)], (0., 1., 0.))
    layer = bpy.context.view_layer
    layer.objects.active = red
    red.select_set(True)
    layer.update()
    return [red, green], image


def refine(root, name, ids, path, profile, tolerance, moved, snapshot, packed):
    """不再移动 UV。在固定布局实烤最小合格值和小一档反例。"""
    opts = dict(levels=[LEVEL], filters=["TRILINEAR"], sample_domain="CONTINUOUS",
                triangles=moved, timeout=180)
    start = perf_counter()
    fixed = success(bt.atlas_spacing(image_size=[SIZE, SIZE], profile=profile, max_error=tolerance,
                                     **opts))["fixed"]
    elapsed = perf_counter()-start
    check(fixed["status"] == "COVERED", fixed)
    minimum = fixed["minimum_margin_px"]
    trials = []
    for p in dict.fromkeys((profile["margin_px"], minimum, minimum-1)):
        trial, base = path, profile
        if p != profile["margin_px"]:
            trial = root/f"{name}_{p}.png"
            plan = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas", output_dir=str(root),
                           filenames=[trial.name], margin_px=p, timeout=180))
            check(plan["ready"] and snapshot() == packed, "rebake plan")
            result = success(bt.bake(plan=plan, timeout=300))
            check(result["restored"] and result["delivered"] == [trial.name] and snapshot() == packed,
                  "rebake restoration")
            base = result["atlas"]["edge_check"]["profile"]
            check(base["core_sha256"] == profile["core_sha256"] and
                  base["coverage_sha256"] == profile["coverage_sha256"], "changed UV coverage")
            with trial.with_suffix(".profile.json").open("x", encoding="utf8") as stream:
                json.dump(base, stream, allow_nan=False)
        clock = perf_counter()
        report = success(bt.atlas_mipmaps(path=str(trial), profile=base, tolerance=tolerance, **opts))
        seconds = perf_counter()-clock
        check(report["status"] == ("PASS" if p >= minimum else "FAIL")
              and report["results"][0]["exact_color_peak"] and not report["file_changed"], "triangle peak")
        trials.append(dict(margin_px=p, png=trial.name, seconds=seconds, restored=True, report=report))
    return dict(fixed=fixed, seconds=elapsed, trials=trials)


def bake(root, members, image, name, tolerance):
    wall, cpu = perf_counter(), process_time()
    choice = advice(tolerance)
    check(choice["feasible"], choice)
    ids = [obj.session_uid for obj in members]
    p = choice["margin_px"]

    def snapshot():
        return ([state.source(uid, atlas=True) for uid in ids], state.selection(),
                [(o.data.session_uid, triangles(o), tuple(v.value for v in o.data.uv_layers["Atlas"].pin))
                 for o in members], tuple(image.pixels),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    before = snapshot()
    original = [triangles(o) for o in members]
    plan = success(bt.plan_uv_pack(object_uids=ids, layer="Atlas", timeout=180, **choice["pack_args"]))
    check(plan["ready"] and plan["pinned_islands"] == plan["changed_objects"] == 1
          and plan["overlap_before"]["unexpected"] > 0 and plan["overlap_after"]["unexpected"] == 0,
          plan["blockers"])
    check(before == snapshot(), "pack preflight")
    preview = success(bt.model(plan=plan, timeout=180))
    check(preview["restored"] and before == snapshot(), "preview restore")
    kept = success(bt.model(plan=json.loads(json.dumps(plan)), keep=True, timeout=180))
    try:
        packed = snapshot()
        moved = [triangles(o) for o in members]
        check(packed[2][0] == before[2][0] and before[2][0][2][0] and moved[1] != original[1]
              and packed[2][1][0] != before[2][1][0], "fixed island or movable copy")
        check(not kept["geometry_changed"] and kept["attributes_verified"] and len(kept["copies"]) == 1
              and kept["evaluated_after"]["unexpected"] == 0, "pack effects")
        gap = kept["pixel_after"]["min_gap_px"]
        check(kept["pixel_after"]["status"] == "PASS" and 2*p <= gap < 2*p+.01, gap)
        path = root/(name+".png")
        request = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas", output_dir=str(root),
                          filenames=[path.name], timeout=180, **choice["bake_args"]))
        check(request["ready"] and packed == snapshot(), request["blockers"])
        check([row["self_overlap"]["island_count"] for row in request["report"]["atlas"]["members"]] == [1, 1],
              "island count")
        begin, start = perf_counter(), process_time()
        reply = success(bt.bake(plan=request, timeout=300))
        bake_seconds, bake_cpu_seconds = perf_counter()-begin, process_time()-start
        check(reply["restored"] and reply["delivered"] == [path.name] and packed == snapshot(), "bake restore")
        atlas = reply["atlas"]
        edge = atlas["edge_check"]
        check(edge["status"] == "PASS" and edge["checked_pixels"] > 0, "edge validation")
        profile = edge["profile"]
        profile_path = root/(name+".profile.json")
        with profile_path.open("x", encoding="utf8") as stream:
            json.dump(profile, stream, allow_nan=False)
        members_px = [r["pixels"] for r in atlas["members"]]
        core = sum(members_px)
        info = success(bt.atlas_mipmaps(path=str(path), profile=profile, levels=[LEVEL],
                                        filters=["TRILINEAR"], timeout=120))
        check(info["complete"] and not info["file_changed"] and not info["core_changed"]
              and not info["edge_errors"] and info["core_pixels"] == core, "delivery readback")
        check(info["results"][0]["max_error"] <= choice["results"][0]["error_bound"] <= tolerance,
              "center error exceeds recommendation")
        refinement = refine(root, name, ids, path, profile, tolerance, moved, snapshot, packed)
        check(snapshot() == packed, "readback side effects")
    finally:
        check(success(bt.restore_model(token=kept["recovery"], timeout=180))["restored"], "pack restore")
    check(before == snapshot(), "source state")
    return dict(name=name, margin_px=p, gap=gap, max_error=tolerance, advice=choice, scale=plan["scale"],
                png=path.name, profile=profile_path.name, sha256=digest(path), triangles_before=original,
                triangles_after=moved, member_pixels=members_px, core_pixels=core, coverage=core/(SIZE*SIZE),
                edge_checked=edge["checked_pixels"], measured=info["results"][0], fixed_unchanged=True, refinement=refinement,
                restored=True, preview_restored=True, bake_restored=True, seconds=perf_counter()-wall,
                cpu_seconds=process_time()-cpu, bake_seconds=bake_seconds, bake_cpu_seconds=bake_cpu_seconds)


def exercise(root):
    original, selection = bpy.context.scene, state.selection()
    try:
        members, image = setup()
        cases = [bake(root, members, image, *spec) for spec in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and selection == state.selection() and not bpy.data.filepath, "factory")
    check(cases[0]["core_pixels"] < cases[-1]["core_pixels"] and cases[-1]["measured"]["max_error"] > 0,
          "area or color contrast")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                size=[SIZE, SIZE], level=LEVEL, cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    import blender_atlas_bake as sample

    sample.bpy = bpy
    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    receipt = exercise(root)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False, indent=2)
    print([(q["margin_px"], q["scale"], q["member_pixels"], q["measured"]["max_error"])
           for q in receipt["cases"]], flush=True)
