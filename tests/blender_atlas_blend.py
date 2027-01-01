"""独立工厂后台。Cycles 读回透明混合，缩小时在节点中显式混合独立 BOX 图层。"""

from math import floor, log2, radians
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


CASES = [(f"{side}_{mode.lower()}", side, mode, .7, "BLEND")
         for side in (64, 48, 32) for mode in ("BASE", "NEAREST_MIP", "TRILINEAR")]
CASES += [("clear", 48, "TRILINEAR", 0., "BLEND"), ("dense", 48, "TRILINEAR", 1., "BLEND"),
          ("clip", 48, "TRILINEAR", .7, "CLIP"), ("stack", 48, "TRILINEAR", .7, "BLEND"),
          ("reverse", 48, "TRILINEAR", .7, "BLEND")]


def _layers():
    # 只为工厂样例生成基础层和三个预滤波层。渲染不依赖工具库的金字塔。
    width = 128
    data = [.0625+.625*((x//8+y//8) % 2)+.25*((x+y) % 2) for y in range(width) for x in range(width)]
    for level in range(4):
        image = bpy.data.images.new(f"Mask {level}", width, width, alpha=True, float_buffer=True)
        image.colorspace_settings.name = "Non-Color"
        image.pixels.foreach_set([c for a in data for c in (0., 0., 0., a)])
        image.update()
        check(tuple(image.pixels)[3::4] == tuple(data), "mask buffer")
        yield image
        data = [sum(data[i+j] for j in (0, 1, width, width+1))*.25
                for y in range(0, width, 2) for i in range(y*width, (y+1)*width, 2)]
        width //= 2


def _panel(scene, name):
    obj = vis.occluder(scene, name, (48, 80, 48, 80, 4, (0., 0., 0.)))
    mesh = obj.data
    uv = mesh.uv_layers.new(name="Atlas")
    for loop in mesh.loops:
        x, y = mesh.vertices[loop.vertex_index].co[:2]
        uv.uv[loop.index].vector = (x+.5, y+.5)
    mesh.update()
    tree = mesh.materials[0].node_tree
    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.inputs[0].default_value = .375
    tree.links.new(tree.nodes.new("ShaderNodeBsdfTransparent").outputs[0], mix.inputs[1])
    tree.links.new(next(n for n in tree.nodes if n.type == "EMISSION").outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return obj, mix


def setup(scene):
    cam, obj = base.setup(scene)
    scene.cycles.samples = 64
    r = scene.render
    r.resolution_x = r.resolution_y = 128
    r.resolution_percentage = 100
    for loop in obj.data.loops:
        x, y = obj.data.vertices[loop.vertex_index].co[:2]
        obj.data.uv_layers["Atlas"].uv[loop.index].vector = ((x+1)/2, (y+1)/2)
    obj.data.update()
    tree = obj.data.materials[0].node_tree
    tree.nodes.remove(next(n for n in tree.nodes if n.bl_idname == "ShaderNodeVectorMath"))
    emit = next(n for n in tree.nodes if n.type == "EMISSION")
    emit.inputs[0].default_value = (1., 1., 1., 1.)
    panel, mix = _panel(scene, "Pattern")
    extra, _ = _panel(scene, "Constant")
    extra.scale = (.5, .5, 1.)
    tree = mix.id_data
    add, link = tree.nodes.new, tree.links.new
    uv = add("ShaderNodeUVMap")
    uv.uv_map = "Atlas"
    mapping = add("ShaderNodeMapping")
    mapping.vector_type = "POINT"
    mapping.inputs["Location"].default_value = (.125, -.25, 0.)
    mapping.inputs["Rotation"].default_value = (0., 0., radians(30))
    mapping.inputs["Scale"].default_value = (1.25, .75, 1.)
    link(uv.outputs[0], mapping.inputs[0])
    textures = []
    for level, image in enumerate(_layers()):
        tex = add("ShaderNodeTexImage")
        tex.name = f"Layer {level}" if level else "Mask"
        tex.image, tex.extension, tex.interpolation = image, "REPEAT", "Linear"
        link(mapping.outputs[0], tex.inputs[0])
        textures.append(tex)
    low, high, total, gain, clip = [add("ShaderNodeMath") for _ in range(5)]
    low.operation = high.operation = gain.operation = "MULTIPLY"
    total.operation, clip.operation = "ADD", "GREATER_THAN"
    clip.inputs[1].default_value = .5
    link(low.outputs[0], total.inputs[0])
    link(high.outputs[0], total.inputs[1])
    link(total.outputs[0], gain.inputs[0])
    link(gain.outputs[0], clip.inputs[0])
    return cam, obj, panel, extra, textures, (mix, low, high, gain, clip)


def parameters(config, name, side, sampling, opacity, mode):
    cam, obj, panel, extra, textures, (mix, low, high, gain, clip) = config
    depth = 256/side
    cam.location.z = depth
    panel.location.z = depth/2
    stack = name in ("stack", "reverse")
    extra.location = (0. if stack else 20., 0., depth*.75)
    lod = log2(160/side)
    if sampling == "BASE":
        lod = 0.
    elif sampling == "NEAREST_MIP":
        lod = floor(lod+.5)
    index = floor(lod)
    link = mix.id_data.links.new
    link(textures[index].outputs["Alpha"], low.inputs[0])
    link(textures[index+1].outputs["Alpha"], high.inputs[0])
    low.inputs[1].default_value = 1-(lod-index)
    high.inputs[1].default_value = lod-index
    gain.inputs[1].default_value = opacity
    link((clip if mode == "CLIP" else gain).outputs[0], mix.inputs[0])
    bpy.context.view_layer.update()
    rules = [dict(uid=panel.session_uid, slot=0, layer="Atlas", node="Mask", mode=mode,
                  filter=sampling, opacity=opacity)]
    if stack:
        rules.append(dict(uid=extra.session_uid, slot=0, mode="BLEND", opacity=.375))
    uids = [rule["uid"] for rule in rules]
    return dict(uid=obj.session_uid, layer="Atlas", image_size=[128, 128], probes=vis.POINTS,
                occluder_uids=uids[::-1] if name == "reverse" else uids, cutouts=rules, timeout=180), lod


def snapshot(scene, config, material_state=None):
    cam, obj, panel, extra, textures, _ = config
    return (state.selection(), scene.render.filepath, scene.camera.session_uid, tuple(cam.location),
            scene.frame_current, scene.frame_subframe, scene.cycles.samples,
            [(tex.image.session_uid, tuple(tex.image.pixels)) for tex in textures],
            [(o.session_uid, tuple(o.location), tuple(o.scale), tuple(tuple(v.co) for v in o.data.vertices),
              tuple(tuple(c.vector) for c in o.data.uv_layers["Atlas"].uv),
              (material_state or state._material)(o.data.materials[0])) for o in (obj, panel, extra)],
            tuple((m.session_uid, m.users) for m in bpy.data.meshes))


def measure(root, scene, config, name, side, sampling, opacity, mode):
    params, lod = parameters(config, name, side, sampling, opacity, mode)
    before = snapshot(scene, config)
    start, cpu = perf_counter(), process_time()
    query = success(bt.atlas_projection(**params))
    query_s = perf_counter()-start
    check(before == snapshot(scene, config), "projection state")
    folder = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600))
    check(plan["ready"] and before == snapshot(scene, config), "render preflight")
    render = success(bt.render_still(plan=plan, timeout=600))
    check(render["restored"] and before == snapshot(scene, config), "render restore")
    image = fixture.load_image(folder/"main.png")
    try:
        check(tuple(image.size) == (128, 128), "sheet size")
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "readback owner")
        bpy.data.images.remove(image, do_unlink=False)
    after = success(bt.atlas_projection(**params))
    check(query == after and before == snapshot(scene, config), "read after render")
    return dict(name=name, side=side, sampling=sampling, opacity=opacity, mode=mode, query=query,
                distance=config[0].location.z, shader_lod=lod, points=vis.POINTS,
                rgb=[pixels[y*128+x] for x, y in vis.POINTS], sheet=name+"/main.png",
                sha256=digest(folder/"main.png"), query_s=query_s, elapsed_s=perf_counter()-start,
                cpu_s=process_time()-cpu, peak_bytes=peak_bytes(), ready=True, restored=True, repeat=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Mask filtering")
        bpy.context.window.scene = scene
        config = setup(scene)
        cases = [measure(root, scene, config, *case) for case in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, filter_width=scene.cycles.filter_width,
                samples=scene.cycles.samples, device=scene.cycles.device, image_size=[128, 128],
                target_uid=config[1].session_uid, panel_uid=config[2].session_uid, extra_uid=config[3].session_uid,
                layer_uids=[node.image.session_uid for node in config[4]], peak_bytes=peak_bytes(),
                cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_atlas_large import peak_bytes
    from blender_phase_one import check, destination, digest, success
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture
    import blender_atlas_visibility as vis

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    base.bpy = fixture.bpy = vis.bpy = bpy
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
