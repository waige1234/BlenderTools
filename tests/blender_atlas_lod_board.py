"""共用掩码的两种构造反例。实际 Cycles 节点混合 4×1 和 2×1 两层。"""

from math import pi, sqrt
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


OWNERS = bytes((1, 1, 1, 2))
POINTS = ((2.5, .5), (.5, .5))
LEVELS = (0., .0625, .125, .25, .375, .5, 1/(1+sqrt(5/8)), 1/(1+sqrt(9/32)), .75, .875, .9375, 1.)
AO = ((255,)*3, (255,)*3, (0,)*3, (102,)*3)
NORMAL = ((105, 249, 159), (105, 249, 159), (130, 56, 233), (115, 137, 254))


def source(root, name, colors):
    rgb = bytes(c for pixel in colors for c in pixel)
    path = root/(name+".png")
    with path.open("xb") as stream:
        stream.write(png(4, 1, rgb))
    profile = inspect_stage(path, OWNERS, 4, 1, 0)["profile"]
    fixture.save(root/(name+".json"), profile)
    image = fixture.load_image(path)
    try:
        pixels = fixture.rgb(image)
        check(tuple(image.size) == (4, 1) and tuple(pixels) == colors, "RGB8 source")
    finally:
        check(not image.users, "source in use")
        bpy.data.images.remove(image, do_unlink=False)
    levels = {}
    # 全部贡献、第一件的颜色贡献及其权重按相同 BOX 独立平均，细层每块仅一个像素。
    for kind in ("full", "own", "weight"):
        levels[kind] = []
        for step in (1, 2):
            data = []
            for start in range(0, 4, step):
                ids = [i for i in range(start, start+step) if kind == "full" or OWNERS[i] == 1]
                if kind == "weight":
                    data.extend([len(ids)/step]*3)
                else:
                    data.extend(sum(pixels[i][c] for i in ids)/(255*step) for c in range(3))
                data.append(1.)
            level = bpy.data.images.new("BOX", 4//step, 1, alpha=False, float_buffer=True)
            level.pixels.foreach_set(data)
            level.update()
            levels[kind].append(level)
    case = dict(name=name, source=path.name, profile=name+".json", sha256=digest(path), points=POINTS,
                levels=LEVELS, synthetic=True, color_space="RAW" if name == "ao" else "NORMAL")
    return case, levels


def shader(levels, normal, output):
    mat = bpy.data.materials.new("LOD "+output)
    tree = mat.node_tree
    # 每格四角完全相同。U 指定位置，V 单独传入 LOD，不作为图像纵坐标。
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(tree.nodes.new("ShaderNodeTexCoord").outputs["UV"], split.inputs[0])
    pos = tree.nodes.new("ShaderNodeCombineXYZ")
    pos.inputs[1].default_value = .5
    tree.links.new(split.outputs[0], pos.inputs[0])

    def trilinear(kind):
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.blend_type = "MIX"
        tree.links.new(split.outputs[1], mix.inputs[0])
        for i, image in enumerate(levels[kind], 1):
            node = tree.nodes.new("ShaderNodeTexImage")
            node.image = image
            node.extension = "EXTEND"
            node.interpolation = "Linear"
            tree.links.new(pos.outputs[0], node.inputs["Vector"])
            tree.links.new(node.outputs["Color"], mix.inputs[i])
        return mix.outputs[0]

    def vec(op, a, b=None):
        node = tree.nodes.new("ShaderNodeVectorMath")
        node.operation = op
        tree.links.new(a, node.inputs[0])
        if isinstance(b, tuple):
            node.inputs[1].default_value = b
        elif b is not None:
            tree.links.new(b, node.inputs[1])
        return node.outputs["Value" if op == "DOT_PRODUCT" else "Vector"]

    def scalar(op, a, factor=None):
        node = tree.nodes.new("ShaderNodeMath")
        node.operation = op
        tree.links.new(a, node.inputs[0])
        if factor is not None:
            node.inputs[1].default_value = factor
        return node.outputs[0]

    def sample(own):
        rgb = vec("DIVIDE", trilinear("own"), trilinear("weight")) if own else trilinear("full")
        if normal:
            return vec("NORMALIZE", vec("SUBTRACT", vec("MULTIPLY", rgb, (2.,)*3), (1.,)*3))
        return rgb

    if output == "error":
        full, own = sample(False), sample(True)
        if normal:
            value = scalar("MULTIPLY", scalar("ARCCOSINE", vec("DOT_PRODUCT", full, own)), 180/(16*pi))
        else:
            rgb = tree.nodes.new("ShaderNodeSeparateXYZ")
            tree.links.new(vec("SUBTRACT", full, own), rgb.inputs[0])
            value = scalar("MULTIPLY", scalar("ABSOLUTE", rgb.outputs[0]), 255/16)
    else:
        value = sample(output == "own")
        if normal:
            value = vec("ADD", vec("MULTIPLY", value, (.5,)*3), (.5,)*3)
    emit = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(value, emit.inputs[0])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mat


def board(root, scene):
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x, render.resolution_y = 192, 128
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
    camera.location = (6, 4, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 12
    scene.camera = camera
    mesh = bpy.data.meshes.new("Probes")
    cases = []
    for name, source_rgb in (("ao", AO), ("normal", NORMAL)):
        case, levels = source(root, name, source_rgb)
        cases.append(case)
        for output in ("full", "own", "error"):
            mesh.materials.append(shader(levels, name == "normal", output))
    vertices, faces = [], []
    for i in range(96):
        y, x = divmod(i, 12)
        vertices.extend(((x, y, 0), (x+1, y, 0), (x+1, y+1, 0), (x, y+1, 0)))
        faces.append(tuple(range(i*4, i*4+4)))
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Position and LOD")
    for face in mesh.polygons:
        row, col = divmod(face.index, 12)
        face.material_index = (row//4)*3+min(2, row%4)
        x = POINTS[int(row%4 == 3)][0]
        for i in face.loop_indices:
            uv.uv[i].vector = (x/4, LEVELS[col])
    mesh.update()
    obj = bpy.data.objects.new("LOD plate", mesh)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), render.filepath, scene.camera.session_uid, scene.view_settings.view_transform,
                tuple(tuple(c.vector) for c in uv.uv), [state._material(m) for m in mesh.materials],
                sorted((im.session_uid, im.users) for im in bpy.data.images))

    before = snapshot()
    directory = root/"sheet"
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=600))
    check(plan["ready"] and before == snapshot(), "render preflight")
    result = success(bt.render_still(plan=plan, timeout=600))
    check(result["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (192, 128), "plate dimensions")
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "plate in use")
        bpy.data.images.remove(image, do_unlink=False)
    for idx, case in enumerate(cases):
        for offset, key in enumerate(("rgb", "reference_rgb", "error_rgb", "control_rgb")):
            case[key] = [pixels[(16*(idx*4+offset)+8)*192+16*i+8] for i in range(12)]
        check(digest(root/case["source"]) == case["sha256"], "source changed")
    return cases


def exercise(root):
    start, cpu = perf_counter(), process_time()
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("LOD sweep")
        bpy.context.window.scene = scene
        cases = board(root, scene)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                size=[4, 1], device="CPU", filter="TRILINEAR", automatic_lod=False, cases=cases, error_span=16,
                elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(),
                sheet="sheet/main.png", sha256=digest(root/"sheet"/"main.png"), ready=True, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from BlenderTools._atlas_edges import inspect_stage
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    from test_atlas_edges import png
    import blender_atlas_filter as fixture

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    fixture.bpy = bpy
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
