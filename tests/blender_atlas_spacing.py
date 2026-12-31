"""独立工厂场景。两件、三种发光颜色，固定一座岛，仅改变边距或固定岛位置。"""

import json
import os
from pathlib import Path
import sys


SIZE = [128, 64]
LEVEL = 2.5
COLORS = [(1., 0., 0.), (0., 1., 0.), (0., 0., 1.)]


def recommendation():
    return success(bt.atlas_spacing(image_size=SIZE, levels=[LEVEL], filters=["TRILINEAR"]))


def member(scene, name, image, indices, phase):
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    vertices, faces, corners = [], [], []
    for i in indices:
        x = 12+phase if not i else 16
        end = x+[9, 20, 16][i]
        corners.extend([(x, 16), (end, 16), (end, 48), (x, 48)])
        j = i*2
        faces.append(tuple(range(len(vertices), len(vertices)+4)))
        vertices.extend([(j, 0, 0), (j+1, 0, 0), (j+1, 1, 0), (j, 1, 0)])
        mesh.materials.append(sample.material(name, image, COLORS[i]))
    mesh.from_pydata(vertices, [], faces)
    for face in mesh.polygons:
        face.material_index = face.index
    uv = mesh.uv_layers.new(name="Atlas")
    for loop, (x, y) in zip(uv.uv, corners, strict=True):
        loop.vector = (x/SIZE[0], y/SIZE[1])
    if 0 in indices:
        uv.pin_ensure().data[0].value = True
    mesh.update()
    return obj


def corners(obj):
    uv = obj.data.uv_layers["Atlas"]
    return [(loop.vector.x*SIZE[0], loop.vector.y*SIZE[1]) for loop in uv.uv]


def bake(root, advice, name, shortfall, phase):
    scene = bpy.data.scenes.new("Spacing")
    bpy.context.window.scene = scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Shared", *SIZE, alpha=False)
    image.pixels[0] = .75
    a = member(scene, "Pair", image, [0, 1], phase)
    b = member(scene, "Other", image, [2], phase)
    layer = bpy.context.view_layer
    layer.objects.active = a
    a.select_set(True)
    layer.update()
    ids = [a.session_uid, b.session_uid]

    def snapshot():
        return ([state.source(uid, atlas=True) for uid in ids], state.selection(), tuple(image.pixels),
                corners(a), corners(b), tuple(v.value for v in a.data.uv_layers["Atlas"].pin),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    before = snapshot()
    fixed = corners(a)[:4]
    pack_args, bake_args = advice["pack_args"].copy(), advice["bake_args"].copy()
    pack_args["margin_px"] -= shortfall
    bake_args["margin_px"] -= shortfall
    margin = pack_args["margin_px"]
    plan = success(bt.plan_uv_pack(object_uids=ids, layer="Atlas", **pack_args, timeout=180))
    check(plan["ready"] and plan["pinned_islands"] == 1 and plan["changed_objects"] == 2
          and plan["scale"] == 1 and plan["pixel_before"]["conflict_total"] > 0, plan["blockers"])
    check(snapshot() == before, "pack preflight")
    preview = success(bt.model(plan=plan, timeout=180))
    check(preview["restored"] and snapshot() == before, "preview restore")
    kept = success(bt.model(plan=json.loads(json.dumps(plan)), keep=True, timeout=180))
    try:
        gap = kept["pixel_after"]["min_gap_px"]
        check(kept["pixel_after"]["status"] == "PASS" and 2*margin <= gap < 2*margin+.01, gap)
        check(not kept["geometry_changed"] and kept["attributes_verified"]
              and kept["changed_loops"] == 8 and len(kept["copies"]) == 2, "packed copies")
        check(corners(a)[:4] == fixed and before[5] == snapshot()[5], "pinned island")
        points = corners(a)+corners(b)
        rects = [[round(v) for v in (*points[j], *points[j+2])] for j in (0, 4, 8)]
        check(all(abs(v-round(v)) < .01 for uv in points for v in uv), points)
        packed = snapshot()
        file = root/(name+".png")
        if shortfall:
            blocked = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas",
                              output_dir=str(root), filenames=[file.name], **advice["bake_args"], timeout=180))
            check(not blocked["ready"] and "ATLAS_MARGIN_CONFLICT" in blocked["blockers"]
                  and not file.exists() and packed == snapshot(), "larger margin not protected")
        request = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas",
                          output_dir=str(root), filenames=[file.name], **bake_args, timeout=180))
        check(request["ready"] and snapshot() == packed, request["blockers"])
        reply = success(bt.bake(plan=request, timeout=300))
        check(reply["restored"] and reply["delivered"] == [file.name] and snapshot() == packed, "bake restore")
        atlas = reply["atlas"]
        edge = atlas["edge_check"]
        check(edge["status"] == "PASS" and edge["checked_pixels"] > 0, "edge check")
        check(atlas["island_check"]["complete"], atlas["island_check"])
        profile = atlas["island_profile"]
        with (root/(name+".profile.json")).open("x", encoding="utf8") as f:
            json.dump(profile, f, allow_nan=False)
        probes = [[x1-1, 24] for _, _, x1, _ in rects]
        measured = success(bt.atlas_mipmaps(path=str(file), profile=profile, levels=[LEVEL],
                                            filters=["TRILINEAR"], points=probes, timeout=120))
        check(measured["complete"] and not measured["edge_errors"], "filtered readback")
        check(snapshot() == packed, "readback changed source")
    finally:
        check(success(bt.restore_model(token=kept["recovery"], timeout=180))["restored"], "pack restore")
    check(before == snapshot(), "baseline")
    return dict(name=name, margin_px=margin, gap=gap, rects=rects, probes=probes, sha256=digest(file),
                edge_checked=edge["checked_pixels"], measured=measured["results"][0], pinned=True,
                preview_restored=True, bake_restored=True, restored=True, larger_blocked=bool(shortfall))


def render(root, cases):
    # 从各自的交付 PNG 独立生成两个浮点层，使用宿主的线性图像节点取样。
    scene = bpy.data.scenes.new("Trilinear")
    bpy.context.window.scene = scene
    settings = scene.render
    settings.engine = "CYCLES"
    settings.resolution_x = settings.resolution_y = 96
    settings.resolution_percentage = 100
    settings.dither_intensity = 0
    settings.use_compositing = settings.use_sequencer = False
    settings.image_settings.file_format = "PNG"
    settings.image_settings.color_mode = "RGB"
    settings.image_settings.color_depth = "8"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    camera = bpy.data.objects.new("View", bpy.data.cameras.new("Ortho"))
    scene.collection.objects.link(camera)
    camera.location = (1.5, 1.5, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 3
    scene.camera = camera
    vertices, faces, centers = [], [], []
    mesh = bpy.data.meshes.new("Samples")
    for row, case in enumerate(cases):
        source = fixture.load_image(root/(case["name"]+".png"))
        values = list(source.pixels)
        images = [source]
        for factor in (4, 8):
            small = bpy.data.images.new("Level", *SIZE, alpha=False, float_buffer=True)
            small.pixels.foreach_set(values)
            small.update()
            small.scale(SIZE[0]//factor, SIZE[1]//factor)
            small.update()
            images.append(small)
        mesh.materials.append(trilinear.shader(images, LEVEL))
        for col, (x, y) in enumerate(case["probes"]):
            faces.append(tuple(range(len(vertices), len(vertices)+4)))
            vertices.extend([(col, row, 0), (col+1, row, 0), (col+1, row+1, 0), (col, row+1, 0)])
            centers.append(((x+.5)/SIZE[0], (y+.5)/SIZE[1]))
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Centers")
    for face, center in zip(mesh.polygons, centers, strict=True):
        face.material_index = face.index//3
        for i in face.loop_indices:
            uv.uv[i].vector = center
    mesh.update()
    scene.collection.objects.link(bpy.data.objects.new("Samples", mesh))
    bpy.context.view_layer.update()

    def baseline():
        return (state.selection(), settings.filepath, scene.camera.session_uid,
                scene.view_settings.view_transform, tuple(tuple(c.vector) for c in uv.uv))

    before = baseline()
    directory = root/"sheet"
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=300))
    check(plan["ready"] and before == baseline(), "render preflight")
    result = success(bt.render_still(plan=plan, timeout=300))
    check(result["restored"] and before == baseline(), "render restore")
    sheet = fixture.load_image(directory/"main.png")
    try:
        check(tuple(sheet.size) == (96, 96), "sheet size")
        rgb = fixture.rgb(sheet)
    finally:
        check(sheet.users == 0, "render readback")
        bpy.data.images.remove(sheet, do_unlink=False)
    for row, case in enumerate(cases):
        case["rendered"] = [list(rgb[(row*32+16)*96+col*32+16]) for col in range(3)]
    return digest(directory/"main.png")


def exercise(root):
    original, selection = bpy.context.scene, state.selection()
    try:
        advice = recommendation()
        check(advice["feasible"] and advice["margin_px"] == 11 and advice["gap_px"] == 22, advice)
        cases = [bake(root, advice, *spec) for spec in (("full", 0, 0), ("short", 1, 0), ("shift", 1, 1))]
        sheet_sha256 = render(root, cases)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and selection == state.selection() and not bpy.data.filepath, "factory")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                advice=advice, cases=cases, restored=True, sheet_sha256=sheet_sha256, render_restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    import blender_atlas_bake as sample
    import blender_atlas_filter as fixture
    import blender_atlas_trilinear as trilinear

    sample.bpy = fixture.bpy = trilinear.bpy = bpy
    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    report = exercise(root)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False, indent=2)
    print([(case["name"], case["rects"], case["rendered"]) for case in report["cases"]], flush=True)
