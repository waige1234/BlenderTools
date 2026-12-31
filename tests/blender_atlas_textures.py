"""构造非恒色 RGB8 图集。用 Cycles 在同一板上对照完整过滤与同归属过滤。"""

import os
from pathlib import Path
import sys
from time import perf_counter, process_time


SIZE = 128
POINTS = ((47.5, 64.5), (47.75, 64.5), (47.984375, 64.5), (47.984375, 65.125),
          (47.984375, 111.984375), (47.125, 16.0625), (16.015625, 88.25), (35.1875, 64.875),
          (57.5, 64.5), (57.25, 64.5), (57.015625, 64.5), (57.015625, 65.125),
          (57.015625, 111.984375), (57.875, 16.0625), (111.984375, 88.25), (92.8125, 64.875))


def _color(pattern, x, y, owner):
    if pattern == "gradient":
        return (150+2*x, 4+y//2, 2*y) if owner == 1 else (x-52, 250-y//2, 240-y)
    v = 12 if (x//3+y//3) % 2 else -12
    return (132+v, 124-v, 120+v) if owner == 1 else (120-v, 132+v, 128-v)


def source(root, name):
    """构造两个矩形核心，复用库的等距供体规则。独立复读时另算供体。"""
    start, cpu = perf_counter(), process_time()
    owners = bytearray(SIZE*SIZE)
    for y in range(16, 112):
        for x in range(16, 112):
            owners[y*SIZE+x] = 1 if x < 48 else 2 if x >= 57 else 0
    pixels, members = bytearray(SIZE*SIZE*3), bytearray(SIZE*SIZE)
    for i, j in enumerate(donors(owners, SIZE, SIZE, 4)):
        if j >= 0:
            members[i] = owners[j]
            pixels[3*i:3*i+3] = bytes(_color(name, j%SIZE, j//SIZE, members[i]))
    path = root/(name+".png")
    with path.open("xb") as stream:
        stream.write(png(SIZE, SIZE, pixels))
    profile = inspect_stage(path, owners, SIZE, SIZE, 4)["profile"]
    fixture.save(root/(name+".json"), profile)
    edge = success(bt.atlas_edges(path=str(path), profile=profile, timeout=180))
    check(edge["status"] == "PASS" and not edge["file_changed"] and not edge["core_changed"], "padding")
    image = fixture.load_image(path)
    try:
        check(tuple(image.size) == (SIZE, SIZE), "source dimensions")
        actual = bytes(v for rgb in fixture.rgb(image) for v in rgb)
        check(actual == pixels, "PNG readback")
    finally:
        check(not image.users, "source in use")
        bpy.data.images.remove(image, do_unlink=False)
    case = dict(name=name, source=path.name, profile=name+".json", sha256=digest(path), points=POINTS,
                margin_px=4, gap=9, edge_checked=edge["checked_pixels"], synthetic=True,
                elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes())
    return case, actual, members


def box_image(pixels, members, step, owner, mask):
    """在 CPU 汇总 BOX 块，不做归一化参考除法。浮点缩小图交给真实节点过滤。"""
    values = []
    for y in range(0, SIZE, step):
        for x in range(0, SIZE, step):
            ids = [j*SIZE+i for j in range(y, y+step) for i in range(x, x+step)
                   if not owner or members[j*SIZE+i] == owner]
            if mask:
                values.extend([len(ids)/(step*step)]*3)
            else:
                values.extend(sum(pixels[3*i+k] for i in ids)/(255*step*step) for k in range(3))
            values.append(1.)
    image = bpy.data.images.new("Raw BOX", SIZE//step, SIZE//step, alpha=False, float_buffer=True)
    image.pixels.foreach_set(values)
    image.update()
    return image


def shader(pixels, members, owner):
    mat = bpy.data.materials.new("Isolated" if owner else "Whole")
    tree = mat.node_tree
    uv = tree.nodes.new("ShaderNodeTexCoord").outputs["UV"]

    def trilinear(mask):
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MIX"
        mix.inputs[0].default_value = .5
        for i, step in enumerate((4, 8), 1):
            sample = tree.nodes.new("ShaderNodeTexImage")
            sample.image = box_image(pixels, members, step, owner, mask)
            sample.interpolation = "Linear"
            sample.extension = "EXTEND"
            tree.links.new(uv, sample.inputs["Vector"])
            tree.links.new(sample.outputs["Color"], mix.inputs[i])
        return mix.outputs[0]

    output = trilinear(False)
    if owner:
        # 先混合两层同归属颜色贡献和权重，再相除。逐层相除将改变参考颜色。
        divide = tree.nodes.new("ShaderNodeVectorMath")
        divide.operation = "DIVIDE"
        tree.links.new(output, divide.inputs[0])
        tree.links.new(trilinear(True), divide.inputs[1])
        output = divide.outputs[0]
    emit = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(output, emit.inputs["Color"])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mat


def plate(root, samples):
    start, cpu = perf_counter(), process_time()
    scene = bpy.data.scenes.new("Texture controls")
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
    vertices, faces = [], []
    mesh = bpy.data.meshes.new("UV probes")
    for _, pixels, members in samples:
        for owner in (0, 1, 2):
            mesh.materials.append(shader(pixels, members, owner))
    for i in range(64):
        y, x = divmod(i, 8)
        vertices.extend(((x, y, 0), (x+1, y, 0), (x+1, y+1, 0), (x, y+1, 0)))
        faces.append(tuple(range(i*4, i*4+4)))
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Samples")
    for face in mesh.polygons:
        pattern, tile = divmod(face.index, 32)
        face.material_index = pattern*3+(0 if tile < 16 else 1+(tile-16)//8)
        x, y = POINTS[tile%16]
        for i in face.loop_indices:
            uv.uv[i].vector = (x/SIZE, y/SIZE)
    mesh.update()
    obj = bpy.data.objects.new("Board", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), render.filepath, scene.camera.session_uid, scene.view_settings.view_transform,
                tuple(tuple(c.vector) for c in uv.uv), [state._material(m) for m in mesh.materials],
                sorted((im.session_uid, im.users) for im in bpy.data.images))

    before = snapshot()
    directory = root/"sheet"
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=600))
    check(plan["ready"] and before == snapshot(), "render plan")
    reply = success(bt.render_still(plan=plan, timeout=600))
    check(reply["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (SIZE, SIZE), "plate dimensions")
        rgb = fixture.rgb(image)
    finally:
        check(image.users == 0, "plate reference")
        bpy.data.images.remove(image, do_unlink=False)
    for index, (case, _, _) in enumerate(samples):
        colors = [rgb[((i//8+4*index)*16+8)*SIZE+(i%8)*16+8] for i in range(32)]
        case["rgb"], case["reference_rgb"] = colors[:16], colors[16:]
    return dict(elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(),
                sheet="sheet/main.png", sha256=digest(directory/"main.png"), restored=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        samples = [source(root, name) for name in ("gradient", "checker")]
        render = plate(root, samples)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    cases = [row for row, _, _ in samples]
    check(all(digest(root/case["source"]) == case["sha256"] for case in cases), "changed source")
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
    from BlenderTools._atlas_edges import inspect_stage
    from BlenderTools._atlas_margin import donors
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    from test_atlas_edges import png
    import blender_atlas_filter as fixture

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    fixture.bpy = bpy
    report = exercise(root)
    fixture.save(root/"receipt.json", report)
    print(report["pid"], report["build"], report["restored"])
