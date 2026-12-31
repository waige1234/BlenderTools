"""独立工厂后台。真实集合实例、Alpha 硬裁切和当前帧 Mapping 的主图对照。"""

from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


RECTS = dict(A=(32, 32, 2), B=(64, 48, 2), C=(48, 48, 1), back=(32, 32, 6))
BOTH = ("A", "C", "back")
CASES = (("clear", 3, (), 1.), ("faint", 3, ("A",), .4), ("half", 3, ("A",), .7),
         ("single", 3, ("A",), 1.), ("spread", 3, ("A", "B"), 1.),
         ("overlap", 3, BOTH, 1.), ("reverse", 3, BOTH[::-1], 1.),
         ("full", 3, ("full",), 1.), ("start", 1, BOTH, 1.), ("turn", 2, BOTH, 1.),
         ("subframe", 2.5, BOTH, 1.), ("return", 1, BOTH, 1.), ("target", 3, (), 1.))


def mask(tree, image):
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name, tex.image = "Cutout", image
    tex.extension, tex.interpolation = "EXTEND", "Closest"
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Atlas"
    mult, test = (tree.nodes.new("ShaderNodeMath") for _ in range(2))
    mult.operation, test.operation = "MULTIPLY", "GREATER_THAN"
    test.inputs[1].default_value = .5
    mix = tree.nodes.new("ShaderNodeMixShader")
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    emit = next(n for n in tree.nodes if n.type == "EMISSION")
    tree.links.new(uv.outputs[0], tex.inputs[0])
    tree.links.new(tex.outputs["Alpha"], mult.inputs[0])
    tree.links.new(mult.outputs[0], test.inputs[0])
    tree.links.new(test.outputs[0], mix.inputs[0])
    tree.links.new(clear.outputs[0], mix.inputs[1])
    tree.links.new(emit.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mult.inputs[1], test.inputs[1]


def setup(scene):
    target, panels, mapping, node = vis.setup(scene, {})
    full = vis.occluder(scene, "full", (32, 96, 32, 96, 2, (0., 0., 0.)))
    panels["full"] = full
    node.extension = "REPEAT"
    for key, (sx, sy, angle, tx, ty) in enumerate(((1., 1., 0, 0., 0.), (1.25, .75, 30, .125, -.25),
                                                (8., 1., 0, .970703125, .03125)), 1):
        for k, value in (("Scale", (sx, sy, 1.)), ("Rotation", (0., 0., radians(angle))),
                         ("Location", (tx, ty, 0.))):
            socket = mapping.inputs[k]
            socket.default_value = value
            socket.keyframe_insert(data_path="default_value", frame=key)
    data = mapping.id_data.animation_data
    for curve in data.action.layers[0].strips[0].channelbag(data.action_slot).fcurves:
        for point in curve.keyframe_points:
            point.interpolation = "LINEAR"
    image = bpy.data.images.new("Threshold", 4, 4, alpha=True, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set([c for j in range(4) for i in range(4)
                              for c in (0., 0., 0., (0., .25, .625, 1.)[(i+j) % 4])])
    image.update()
    power, limit = mask(mapping.id_data, image)
    power.default_value = 1.
    collection = bpy.data.collections.new("Independent cutout")
    mesh = bpy.data.meshes.new("Stencil")
    coords = ((0, 0), (1, 0), (1, 1), (0, 1))
    mesh.from_pydata([(x, y, 0.) for x, y in coords], [], [(0, 1, 2, 3)])
    uv = mesh.uv_layers.new(name="Atlas")
    for loop in mesh.loops:
        uv.uv[loop.index].vector = coords[loop.vertex_index]
    mesh.update()
    source = bpy.data.objects.new("Screen", mesh)
    collection.objects.link(source)
    material = bpy.data.materials.new("Cutout")
    mesh.materials.append(material)
    tree = material.node_tree
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs[0].default_value = (0., 0., 0., 1.)
    gain, _ = mask(tree, image)
    for name, (x, y, z) in RECTS.items():
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.instance_type, obj.instance_collection = "COLLECTION", collection
        obj.scale = (32*z/128, 48*z/128, 1.)
        obj.location = ((x-64)*z/128, (y-64)*z/128, 4-z)
        panels[name] = obj
    return target, source, panels, node, image, limit, gain


def parameters(scene, config, name, frame, labels, opacity):
    target, source, panels, node, image, limit, gain = config
    for key, obj in panels.items():
        obj.location.x = (0. if key == "full" else (RECTS[key][0]-64)*RECTS[key][2]/128) if key in labels else 20.
    gain.default_value = opacity
    limit.default_value = .5 if name == "target" else -1.
    scene.frame_set(int(frame), subframe=frame % 1)
    bpy.context.view_layer.update()
    rules = []
    if name == "target" or labels and name != "full":
        owner = target if name == "target" else source
        rules.append(dict(uid=owner.session_uid, layer="Atlas", slot=0, node="Cutout",
                          dynamic=True, opacity=opacity, threshold=.5))
    return dict(uid=target.session_uid, layer="Atlas", image_size=[128, 128],
                texture=dict(slot=0, node=node.name, dynamic=True), probes=POINTS,
                instancer_uids=[panels[k].session_uid for k in labels if k != "full"],
                occluder_uids=[panels[k].session_uid for k in labels if k == "full"], cutouts=rules)


def material_state(mat):
    # 写入预检有意拒绝动画树。这里仅只读核对测试场景的动作、节点和材质。
    from BlenderTools import _material_state as material

    tree = mat.node_tree
    data = tree.animation_data
    if not data:
        return state._material(mat)
    curves = data.action.layers[0].strips[0].channelbag(data.action_slot).fcurves
    return (material._stamp(mat), tree.session_uid, material.defaults(tree), material.links(tree),
            [(n.name, material._properties(n)) for n in tree.nodes],
            data.action.session_uid, data.action_slot.handle,
            [(c.data_path, c.array_index, [(tuple(p.co), tuple(p.handle_left), tuple(p.handle_right),
                                           p.interpolation) for p in c.keyframe_points]) for c in curves])


def snapshot(scene, config):
    target, source, panels, node, image, limit, gain = config
    return (state.selection(), scene.cycles.samples, scene.render.filepath, scene.camera.session_uid, tuple(scene.camera.location),
            scene.frame_current, scene.frame_subframe, tuple(node.image.pixels), tuple(image.pixels),
            [(o.session_uid, tuple(o.location), tuple(o.scale), o.instance_collection) for o in panels.values()],
            [(o.session_uid, tuple(tuple(v.co) for v in o.data.vertices),
              tuple(tuple(c.vector) for c in o.data.uv_layers["Atlas"].uv),
              material_state(o.data.materials[0])) for o in (source, target)],
            tuple((m.session_uid, m.users) for m in bpy.data.meshes))


def guards(params, source, panel):
    cut = dict(uid=params["uid"], slot=0, node="Unknown", layer="Atlas", dynamic=True)
    errors = {}
    for name, arguments in (("dynamic", dict(texture=dict(params["texture"], dynamic=False))),
                            ("source", dict(cutouts=[dict(uid=source.session_uid, slot=0, opacity=1.)])),
                            ("duplicate", dict(instancer_uids=[panel.session_uid]*2)),
                            ("mask", dict(cutouts=[cut]))):
        reply = bt.atlas_projection(**(params | arguments), timeout=60)
        check(not reply["ok"], name)
        errors[name] = reply["error"]["code"]
    return errors


def measure(root, scene, config, name, frame, labels, opacity):
    params = parameters(scene, config, name, frame, labels, opacity)
    scene.cycles.samples = 256 if frame % 1 else 64
    before = snapshot(scene, config)
    errors = guards(params, config[1], config[2]["A"]) if name == "clear" else {}
    start, cpu = perf_counter(), process_time()
    query = success(bt.atlas_projection(**params, timeout=180))
    query_s = perf_counter()-start
    check(before == snapshot(scene, config), "query changed original")
    folder = root/name
    request = bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600)
    check(before == snapshot(scene, config), "preflight changed scene")
    if frame % 1:
        # 工具库的可恢复单帧执行只接受整帧。仅本独立工厂样例用原生子帧渲染。
        check(not request["ok"] and request["error"]["code"] == "UNSUPPORTED_RENDER", request)
        check(bpy.ops.render.render.poll() and not scene.render.use_compositing, "render context")
        folder.mkdir()
        check(bpy.ops.render.render(write_still=False) == {"FINISHED"}, "subframe render")
        bpy.data.images["Render Result"].save_render(str(folder/"main.png"), scene=scene)
    else:
        plan = success(request)
        check(plan["ready"], str(plan)[:1200])
        render = success(bt.render_still(plan=plan, timeout=600))
        check(render["restored"], "render restore")
    check(before == snapshot(scene, config), "render changed original")
    image = fixture.load_image(folder/"main.png")
    try:
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "readback owner")
        bpy.data.images.remove(image, do_unlink=False)
    after = success(bt.atlas_projection(**params, timeout=180))
    check(before == snapshot(scene, config) and query == after, "post-render repeat")
    return dict(name=name, samples=scene.cycles.samples, frame=frame, opacity=opacity, cut_target=name == "target", extension="REPEAT",
                occluders=labels, query=query, errors=errors, points=POINTS, sheet=name+"/main.png",
                rgb=[pixels[y*128+x] for x, y in POINTS], mask_count=sum(b >= 128 for _, _, b in pixels),
                sha256=digest(folder/"main.png"), query_s=query_s, elapsed_s=perf_counter()-start,
                cpu_s=process_time()-cpu, peak_bytes=peak_bytes(), method="NATIVE_SUBFRAME" if frame % 1 else "RENDER_STILL",
                ready=True, restored=True, repeat=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Alpha and animation")
        bpy.context.window.scene = scene
        config = setup(scene)
        target, source, panels, node, image, _, _ = config
        cases = [measure(root, scene, config, *case) for case in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, filter_width=scene.cycles.filter_width,
                samples=scene.cycles.samples, device="CPU", image_size=[128, 128], target_uid=target.session_uid,
                material_uid=target.data.materials[0].session_uid, image_uid=node.image.session_uid,
                mask_uids={k: panel.session_uid for k, panel in panels.items()}, peak_bytes=peak_bytes(),
                source_uid=source.session_uid, mask_image_uid=image.session_uid, cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_atlas_visibility import POINTS
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture
    import blender_atlas_visibility as vis

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    base.bpy = fixture.bpy = vis.bpy = bpy
    vis.check, vis.base = check, base
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
