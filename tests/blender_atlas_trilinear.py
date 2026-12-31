"""独立工厂场景。固定像素中心、指定两层纹理及混合因子，不推断引擎自动 LOD。"""

import os
from pathlib import Path
import sys
from types import SimpleNamespace


LEVELS = (0, 2, 2.25, 2.5, 2.75, 3)


def tinted(name, image, color):
    # 纯红绿以外保留中间调，避免 sRGB 解码在 0 和 1 上无法区分。
    return materials.material(name, image, (color[0], color[1], .18))


def levels(root, scene, case, mode, native):
    source = fixture.load_image(root/case["source"])
    values = list(source.pixels)
    decoder = "Non-Color"
    if mode == "SRGB":
        source.colorspace_settings.name = "sRGB"
        decoded = list(source.pixels)
        # 某些字节缓冲的 RNA 返回归一化码值。用 Blender 自身的颜色转换生成浮点输入。
        if decoded == values:
            decoder = "mathutils.Color.from_srgb_to_scene_linear"
            cache = {}
            for i in range(0, len(values), 4):
                key = tuple(values[i:i+3])
                if key not in cache:
                    cache[key] = tuple(Color(key).from_srgb_to_scene_linear())
                decoded[i:i+3] = cache[key]
        else:
            decoder = "sRGB image.pixels"
        values = decoded
    images = [source]
    for size in (16, 8):
        image = bpy.data.images.new("Level", 64, 64, alpha=False, float_buffer=True)
        image.pixels.foreach_set(values)
        image.update()
        image.scale(size, size)
        image.update()
        check(tuple(image.size) == (size, size) and image.is_float, "native float scale")
        path = root/f"{case['name']}_{mode}_{size}.png"
        check(not path.exists(), "existing level")
        # 同时保留实际采样输入，分开诊断原生缩放、RGB8 量化与节点过滤。
        native[path.name] = [value for i, value in enumerate(image.pixels[:]) if i%4 != 3]
        # PNG 只作证据，实际节点直接取浮点图，避免在两次过滤之间再量化。
        image.save_render(str(path), scene=scene)
        images.append(image)
    return images, decoder


def shader(images, level):
    if level == 0:
        return fixture.texture(images[0], "Closest")
    mat = bpy.data.materials.new("Fixed LOD")
    tree = mat.node_tree
    uv = tree.nodes.new("ShaderNodeTexCoord")
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MIX"
    mix.inputs[0].default_value = level-2
    for i, image in enumerate(images[1:], 1):
        sample = tree.nodes.new("ShaderNodeTexImage")
        sample.image = image
        sample.interpolation = "Linear"
        sample.extension = "EXTEND"
        tree.links.new(uv.outputs["UV"], sample.inputs["Vector"])
        tree.links.new(sample.outputs["Color"], mix.inputs[i])
    emit = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(mix.outputs[0], emit.inputs["Color"])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mat


def plate(root, cases, mode, native):
    scene = bpy.data.scenes.new("Fixed LOD " + mode)
    bpy.context.window.scene = scene
    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x = render.resolution_y = 192
    render.resolution_percentage = 100
    render.dither_intensity = 0
    render.use_compositing = render.use_sequencer = False
    render.image_settings.file_format = "PNG"
    render.image_settings.color_mode = "RGB"
    render.image_settings.color_depth = "8"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = "Standard" if mode == "SRGB" else "Raw"
    scene.view_settings.look = "None"
    camera = bpy.data.objects.new("View", bpy.data.cameras.new("Ortho"))
    scene.collection.objects.link(camera)
    camera.location = (6, 6, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 12
    scene.camera = camera
    rows, vertices, faces, slots, centers = [], [], [], [], []
    for case in cases:
        images, decoder = levels(root, scene, case, mode, native)
        for level in LEVELS:
            row = len(rows)
            slots.append(shader(images, level))
            method = "NEAREST" if level == 0 else "BILINEAR" if level in (2, 3) else "TRILINEAR"
            rows.append(dict(case=case["name"], color_space=mode, level=level, filter=method,
                             decoder=decoder, view=scene.view_settings.view_transform))
            for col, (x, y, _) in enumerate(case["samples"]):
                first = len(vertices)
                vertices.extend(((col, row, 0), (col+1, row, 0), (col+1, row+1, 0), (col, row+1, 0)))
                faces.append(tuple(range(first, first+4)))
                centers.append(((x+.5)/64, (y+.5)/64))
    mesh = bpy.data.meshes.new("Fixed UVs")
    mesh.from_pydata(vertices, [], faces)
    for mat in slots:
        mesh.materials.append(mat)
    uv = mesh.uv_layers.new(name="Centers")
    for face, center in zip(mesh.polygons, centers, strict=True):
        face.material_index = face.index//12
        for i in face.loop_indices:
            uv.uv[i].vector = center
    mesh.update()
    grid = bpy.data.objects.new("Grid", mesh)
    scene.collection.objects.link(grid)
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), render.filepath, scene.camera.session_uid,
                scene.view_settings.view_transform, tuple(tuple(c.vector) for c in uv.uv))

    before = snapshot()
    directory = root/mode.lower()
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=300))
    check(plan["ready"] and before == snapshot(), "still preflight")
    reply = success(bt.render_still(plan=plan, timeout=300))
    check(reply["restored"] and before == snapshot(), "still restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (192, 192), "plate dimensions")
        pixels = fixture.rgb(image)
    finally:
        check(image.users == 0, "plate reference")
        bpy.data.images.remove(image, do_unlink=False)
    for i, row in enumerate(rows):
        row["rgb"] = [list(pixels[(i*16+8)*192+j*16+8]) for j in range(12)]
    return rows


def exercise(root):
    scene, selection = bpy.context.scene, state.selection()
    try:
        cases = [fixture.bake(root, *case) for case in (("near", 4, 1), ("padded", 16, 6))]
        native = {}
        rows = [row for mode in ("RAW", "SRGB") for row in plate(root, cases, mode, native)]
    finally:
        bpy.context.window.scene = scene
        bpy.context.view_layer.update()
    check(scene == bpy.context.scene and state.selection() == selection and not bpy.data.filepath,
          "factory scene")
    check(all(digest(root/case["source"]) == case["sha256"] for case in cases), "source PNG")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                levels=list(LEVELS), automatic_lod=False, size=64, cases=cases, rows=rows, native_levels=native, restored=True)


if __name__ == "__main__":
    import bpy
    from mathutils import Color
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    import blender_projection as asset
    import blender_atlas_bake as materials
    import blender_atlas_filter as fixture

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    asset.bpy = materials.bpy = fixture.bpy = bpy
    fixture.asset, fixture.material = asset, SimpleNamespace(material=tinted)
    fixture.bt, fixture.state = bt, state
    fixture.check, fixture.success, fixture.digest = check, success, digest
    result = exercise(root)
    fixture.save(root/"receipt.json", result)
    print(result["pid"], result["build"], len(result["rows"]), result["restored"])
