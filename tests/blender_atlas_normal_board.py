"""构造相反坡向的法线图集。独立工厂后台输出归一化法线板和夹角板。"""

from math import pi, sqrt
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


SIZE = 128


def normal(x, y, owner, gap):
    """两件沿高度连续变陡，沿各自的局部 X 略微扭转，绿色分量方向相反。"""
    local = x-(16 if owner == 1 else 48+gap)
    vector = (local-16, (94+y)*(1 if owner == 1 else -1), 140)
    length = sqrt(sum(c*c for c in vector))
    return bytes(round(127.5*(1+c/length)) for c in vector)


def source(root, name, margin):
    start, cpu = perf_counter(), process_time()
    gap = 2*margin+1
    owners = bytearray(SIZE*SIZE)
    for y in range(16, 112):
        for x in range(16, 112):
            owners[y*SIZE+x] = 1 if x < 48 else 2 if x >= 48+gap else 0
    pixels = bytearray((128, 128, 255))*(SIZE*SIZE)
    members = bytearray(SIZE*SIZE)
    for i, j in enumerate(donors(owners, SIZE, SIZE, margin)):
        if j >= 0:
            members[i] = owners[j]
            pixels[3*i:3*i+3] = normal(j%SIZE, j//SIZE, members[i], gap)
    path = root/(name+".png")
    with path.open("xb") as stream:
        stream.write(png(SIZE, SIZE, pixels))
    profile = inspect_stage(path, owners, SIZE, SIZE, margin)["profile"]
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
    points = [(x+gap-9 if 57 <= x < 58 else x, y) for x, y in textures.POINTS]
    case = dict(name=name, source=path.name, profile=name+".json", sha256=digest(path), points=points,
                margin_px=margin, gap=gap, edge_checked=edge["checked_pixels"], synthetic=True,
                elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes())
    levels = {(owner, mask): [textures.box_image(actual, members, step, owner, mask) for step in (4, 8)]
              for owner in (0, 1, 2) for mask in ((True, False) if owner else (False,))}
    return case, levels


def shader(levels, owner, angles):
    mat = bpy.data.materials.new("Angles" if angles else "Normal")
    tree = mat.node_tree
    uv = tree.nodes.new("ShaderNodeTexCoord").outputs["UV"]

    def mix(member, mask):
        node = tree.nodes.new("ShaderNodeMixRGB")
        node.blend_type = "MIX"
        node.inputs[0].default_value = .5
        for i, image in enumerate(levels[member, mask], 1):
            sample = tree.nodes.new("ShaderNodeTexImage")
            sample.image = image
            sample.interpolation = "Linear"
            sample.extension = "EXTEND"
            tree.links.new(uv, sample.inputs["Vector"])
            tree.links.new(sample.outputs["Color"], node.inputs[i])
        return node.outputs[0]

    def vec(operation, a, b=None):
        node = tree.nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        tree.links.new(a, node.inputs[0])
        if isinstance(b, tuple):
            node.inputs[1].default_value = b
        elif b is not None:
            tree.links.new(b, node.inputs[1])
        return node.outputs["Value" if operation == "DOT_PRODUCT" else "Vector"]

    def unpack(member):
        value = mix(member, False)
        if member:
            value = vec("DIVIDE", value, mix(member, True))
        return vec("NORMALIZE", vec("SUBTRACT", vec("MULTIPLY", value, (2.,)*3), (1.,)*3))

    def angle(a, b, span):
        arc = tree.nodes.new("ShaderNodeMath")
        arc.operation = "ARCCOSINE"
        tree.links.new(vec("DOT_PRODUCT", a, b), arc.inputs[0])
        scale = tree.nodes.new("ShaderNodeMath")
        scale.operation = "DIVIDE"
        scale.inputs[1].default_value = span
        tree.links.new(arc.outputs[0], scale.inputs[0])
        return scale.outputs[0]

    if angles:
        whole, isolated = unpack(0), unpack(owner)
        flipped = vec("MULTIPLY", whole, (1., -1., 1.))
        # R 表示过滤偏差，G 表示翻 Y 后对参考的总偏差，B 只比较同一向量的两种 Y 约定。
        channels = tree.nodes.new("ShaderNodeCombineXYZ")
        tree.links.new(angle(whole, isolated, pi/6), channels.inputs[0])
        tree.links.new(angle(flipped, isolated, pi), channels.inputs[1])
        tree.links.new(angle(flipped, whole, pi), channels.inputs[2])
        output = channels.outputs[0]
    else:
        output = vec("ADD", vec("MULTIPLY", unpack(owner), (.5,)*3), (.5,)*3)
    emit = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(output, emit.inputs["Color"])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mat


def plate(root, samples, angles):
    start, cpu = perf_counter(), process_time()
    name = "angles" if angles else "normals"
    rows = 4 if angles else 8
    scene = bpy.data.scenes.new(name)
    bpy.context.window.scene = scene
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x, render.resolution_y = SIZE, rows*16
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
    camera.location = (4, rows/2, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 8
    scene.camera = camera
    vertices, faces = [], []
    mesh = bpy.data.meshes.new("Probes")
    for _, levels in samples:
        for owner in ((1, 2) if angles else (0, 1, 2)):
            mesh.materials.append(shader(levels, owner, angles))
    for i in range(8*rows):
        y, x = divmod(i, 8)
        vertices.extend(((x, y, 0), (x+1, y, 0), (x+1, y+1, 0), (x, y+1, 0)))
        faces.append(tuple(range(i*4, i*4+4)))
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Points")
    for face in mesh.polygons:
        pattern, tile = divmod(face.index, rows*4)
        face.material_index = face.index//8 if angles else pattern*3+max(0, tile//8-1)
        x, y = samples[pattern][0]["points"][tile%16]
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
    directory = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=600))
    check(plan["ready"] and before == snapshot(), "render preflight")
    reply = success(bt.render_still(plan=plan, timeout=600))
    check(reply["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (SIZE, rows*16), "plate dimensions")
        rgb = fixture.rgb(image)
    finally:
        check(image.users == 0, "plate reference")
        bpy.data.images.remove(image, do_unlink=False)
    for index, (case, _) in enumerate(samples):
        colors = [rgb[((i//8+index*rows//2)*16+8)*SIZE+(i%8)*16+8] for i in range(4*rows)]
        if angles:
            case["angle_rgb"] = colors
        else:
            case["rgb"], case["reference_rgb"] = colors[:16], colors[16:]
    return dict(elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(),
                sheet=name+"/main.png", sha256=digest(directory/"main.png"), ready=True, restored=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        samples = [source(root, *settings) for settings in (("tight", 4), ("safe", 12))]
        normals = plate(root, samples, False)
        angles = plate(root, samples, True)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    cases = [row for row, _ in samples]
    check(all(digest(root/case["source"]) == case["sha256"] for case in cases), "changed source")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                size=SIZE, device="CPU", level=2.5, color_space="NORMAL", normal_y="POS_Y", automatic_lod=False,
                cases=cases, normals=normals, angles=angles, angle_scales=[30, 180, 180],
                peak_bytes=peak_bytes(), restored=True)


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
    import blender_atlas_textures as textures

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    fixture.bpy = textures.bpy = bpy
    report = exercise(root)
    fixture.save(root/"receipt.json", report)
    print(report["pid"], report["build"], report["restored"])
