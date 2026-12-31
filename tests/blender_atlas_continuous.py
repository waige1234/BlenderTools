"""独立工厂后台。两张梯形共图，固定连续坐标和 LOD 2.5，复读 Cycles 实际滤波。"""

import os
from pathlib import Path
import sys
from time import perf_counter, process_time


SIZE = 128


def probes(gap):
    """左下为原点。包含中心、内侧两缘、角点、外斜边、阶梯转折的两侧及内部。"""
    a, b = 48, 48+gap
    points = [(a-d, 64.5) for d in (.5, .25, .0625, .015625)]
    points.extend((b+d, 64.5) for d in (.5, .25, .0625, .015625))
    for x, dx in ((a-.5, .484375), (b+.5, -.484375)):
        for y, dy in ((16.5, -.484375), (111.5, .484375)):
            points.extend(((x, y), (x+dx, y+dy)))
    for x, y, u, v in ((20.5, 48.5, 20.078125, 48.5), (19.5, 43.5, 19.5, 43.984375),
                       (20.5, 44.5, 20.015625, 44.015625), (35.5, 64.5, 35.1875, 64.875)):
        points.extend(((x, y), (u, v), (SIZE-x, y), (SIZE-u, v)))
    return points


def bake(root, name, margin):
    gap = margin*2+1
    scene = bpy.data.scenes.new("Atlas "+name)
    bpy.context.window.scene = scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    shared = bpy.data.images.new("Atlas", SIZE, SIZE, alpha=False)
    shared.pixels[0] = .75
    panels = [asset.asset(scene, label, [(i, 0), (i+1, 0)]) for i, label in enumerate(("Red", "Green"))]
    for index, obj in enumerate(panels):
        color = (0., 1., 0.) if index else (1., 0., 0.)
        obj.data.materials.append(material.material(obj.name, shared, color))
        uv = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y = obj.data.vertices[loop.vertex_index].co[:2]
            u = (48+gap if x == 1 else 112-12*y) if index else (16+12*y if x == 0 else 48)
            uv.uv[loop.index].vector = (u/SIZE, (16+96*y)/SIZE)
        obj.data.update()
    layer = bpy.context.view_layer
    layer.objects.active = panels[0]
    panels[0].select_set(True)
    layer.update()
    ids = [obj.session_uid for obj in panels]

    def snapshot():
        return ([state.source(uid) for uid in ids], state.selection(), tuple(shared.pixels),
                [sorted((v.session_uid, v.users) for v in group) for group in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials)])

    start, cpu = perf_counter(), process_time()
    before = snapshot()
    path = root/(name+".png")
    plan = success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[path.name],
                                         uv_layer="Atlas", margin_px=margin, bake_type="EMIT", timeout=600))
    check(plan["ready"] and snapshot() == before, plan["blockers"])
    result = success(bt.bake(plan=plan, timeout=600))
    check(result["restored"] and result["delivered"] == [path.name] and snapshot() == before, name)
    atlas = result["atlas"]
    edge = atlas["edge_check"]
    check(edge["complete"] and edge["status"] == "PASS" and not edge["contaminated_pixels"], name)
    profile = name+".json"
    fixture.save(root/profile, edge["profile"])
    island = None
    if atlas.get("island_profile"):
        island = name+"_islands.json"
        fixture.save(root/island, atlas["island_profile"])
    return dict(name=name, gap=gap, margin_px=margin, source=path.name, sha256=digest(path),
                profile=profile, island_profile=island, points=probes(gap), edge_checked=edge["checked_pixels"],
                elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(), restored=True)


def levels(root, scene, case):
    """保留实际浮点输入及 RGB8 缩略图。节点直接采浮点缓冲。"""
    source = fixture.load_image(root/case["source"])
    check(tuple(source.size) == (SIZE, SIZE), "source size")
    data = list(source.pixels)
    images, native = [source], {}
    for side in (32, 16):
        image = bpy.data.images.new("Raw mip", SIZE, SIZE, alpha=False, float_buffer=True)
        image.pixels.foreach_set(data)
        image.update()
        image.scale(side, side)
        image.update()
        check(tuple(image.size) == (side, side) and image.is_float, "scaled level")
        path = root/f"{case['name']}_{side}.png"
        check(not path.exists(), "existing level")
        native[path.name] = [value for i, value in enumerate(image.pixels[:]) if i % 4 != 3]
        image.save_render(str(path), scene=scene)
        images.append(image)
    case["native"] = native
    return images


def plate(root, cases):
    start, cpu = perf_counter(), process_time()
    scene = bpy.data.scenes.new("Continuous probes")
    bpy.context.window.scene = scene
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x = render.resolution_y = SIZE
    render.resolution_percentage = 100
    render.dither_intensity = 0
    render.use_compositing = render.use_sequencer = False
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGB"
    render.image_settings.color_depth = "8"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    camera = bpy.data.objects.new("View", bpy.data.cameras.new("Ortho"))
    scene.collection.objects.link(camera)
    camera.location = (4, 4, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 8
    scene.camera = camera
    vertices, faces, coords = [], [], []
    mesh = bpy.data.meshes.new("UV probes")
    for case in cases:
        mesh.materials.append(trilinear.shader(levels(root, scene, case), 2.5))
        for x, y in case["points"]:
            row, col = divmod(len(faces), 8)
            first = len(vertices)
            vertices.extend(((col, row, 0), (col+1, row, 0), (col+1, row+1, 0), (col, row+1, 0)))
            faces.append(tuple(range(first, first+4)))
            coords.append((x/SIZE, y/SIZE))
    check(len(faces) == 64, "board count")
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Samples")
    for face, coord in zip(mesh.polygons, coords, strict=True):
        face.material_index = face.index//32
        for i in face.loop_indices:
            uv.uv[i].vector = coord
    mesh.update()
    obj = bpy.data.objects.new("Board", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), render.filepath, scene.camera.session_uid,
                scene.view_settings.view_transform, tuple(tuple(c.vector) for c in uv.uv))

    before = snapshot()
    directory = root/"sheet"
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=600))
    check(plan["ready"] and before == snapshot(), "render plan")
    reply = success(bt.render_still(plan=plan, timeout=600))
    check(reply["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (SIZE, SIZE), "plate dimensions")
        pixels = fixture.rgb(image)
    finally:
        check(image.users == 0, "plate reference")
        bpy.data.images.remove(image, do_unlink=False)
    for index, case in enumerate(cases):
        case["rgb"] = [pixels[((i//8+4*index)*16+8)*SIZE+(i%8)*16+8] for i in range(32)]
    return dict(elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(),
                sheet="sheet/main.png", sha256=digest(directory/"main.png"), restored=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        cases = [bake(root, name, margin) for name, margin in (("tight", 4), ("safe", 12))]
        render = plate(root, cases)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    check(all(digest(root/case["source"]) == case["sha256"] for case in cases), "changed bake")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                size=SIZE, device="CPU", level=2.5, color_space="RAW", automatic_lod=False, cases=cases,
                render=render, peak_bytes=peak_bytes(), restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_projection as asset
    import blender_atlas_bake as material
    import blender_atlas_filter as fixture
    import blender_atlas_trilinear as trilinear

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    asset.bpy = material.bpy = fixture.bpy = trilinear.bpy = bpy
    report = exercise(root)
    fixture.save(root/"receipt.json", report)
    print(report["pid"], report["build"], report["restored"])
