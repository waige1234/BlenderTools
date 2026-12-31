"""相机前后矩形遮挡、非等比例 Mapping 和纹理寻址的独立工厂后台实测。"""

from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


MASKS = {
    "A": (32, 72, 32, 96, 2, (1., 0., 0.)),
    "B": (64, 96, 48, 80, 1, (0., 1., 0.)),
    "back": (32, 96, 32, 96, 6, (.25, .25, 0.)),
    "full": (32, 96, 32, 96, 3, (1., 1., 0.)),
}
BOTH = ("A", "B", "back")
CASES = (("clear", (), "REPEAT"), ("left", ("A",), "REPEAT"), ("right", ("B",), "REPEAT"),
         ("overlap", BOTH, "REPEAT"), ("mirror", BOTH, "MIRROR"), ("extend", BOTH, "EXTEND"),
         ("behind", ("back",), "REPEAT"), ("full", ("full",), "REPEAT"), ("coarse", (), "REPEAT"),
         ("coarse_local", (), "REPEAT"), ("coarse_extend", (), "EXTEND"), ("coarse_mirror", (), "MIRROR"))
POINTS = ((0, 0), (31, 64), (32, 64), (48, 64), (64, 64), (80, 64), (95, 64), (96, 64),
          (35, 35), (55, 64), (67, 64), (74, 72), (75, 40), (80, 88), (90, 85), (84, 34),
          (86, 40), (85, 36), (87, 43), (72, 47), (72, 48), (72, 79), (72, 80), (95, 95),
          (95, 32), (32, 95), (63, 48), (64, 48), (71, 79), (31, 31))


def occluder(scene, name, spec):
    x0, x1, y0, y1, d, color = spec
    vertices = [((x-64)*d/128, (y-64)*d/128, 4-d) for x, y in
                ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], [(0, 1, 2, 3)])
    mesh.update()
    panel = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(panel)
    panel.modifiers.new("Triangles", "TRIANGULATE")
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (*color, 1.)
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    mesh.materials.append(mat)
    return panel


def setup(scene, panels=MASKS):
    camera, target = base.setup(scene)
    camera.location = (0., 0., 4.)
    scene.render.resolution_x = scene.render.resolution_y = 128
    scene.render.resolution_percentage = 100
    scene.cycles.samples = 64
    mesh = target.data
    uv = ((0., 0.), (1., 0.), (1., 1.), (0., 1.))
    for loop in mesh.loops:
        mesh.uv_layers["Atlas"].uv[loop.index].vector = uv[loop.vertex_index]
    mesh.update()
    # 浮点线性梯度。红绿在纹素中心等于 UV，蓝通道区分可见目标与遮挡物。
    image = bpy.data.images.new("Gradient", 128, 128, alpha=False, float_buffer=True)
    image.colorspace_settings.name = "Non-Color"
    values = [v for y in range(128) for x in range(128) for v in ((x+.5)/128, (y+.5)/128, 1., 1.)]
    image.pixels.foreach_set(values)
    image.update()
    check(image.has_data and list(image.pixels) == values, "gradient")
    tree = mesh.materials[0].node_tree
    coord = next(n for n in tree.nodes if n.bl_idname == "ShaderNodeUVMap")
    emit = next(n for n in tree.nodes if n.type == "EMISSION")
    tree.nodes.remove(next(n for n in tree.nodes if n.bl_idname == "ShaderNodeVectorMath"))
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.vector_type = "POINT"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = "Atlas"
    node.image = image
    node.projection = "FLAT"
    node.interpolation = "Linear"
    tree.links.new(coord.outputs["UV"], mapping.inputs["Vector"])
    tree.links.new(mapping.outputs["Vector"], node.inputs["Vector"])
    tree.links.new(node.outputs["Color"], emit.inputs["Color"])
    masks = {key: occluder(scene, key, spec) for key, spec in panels.items()}
    return target, masks, mapping, node


def guards(params, uid, snapshot):
    """拒绝错误实例、重复归属及不一致的纹理描述；逐项复核现场。"""
    before = snapshot()
    errors = {}
    for key, overrides in (("self", dict(occluder_uids=[params["uid"]])),
                           ("duplicate", dict(occluder_uids=[uid, uid])),
                           ("size", dict(image_size=[128, 64])),
                           ("extension", dict(extension="EXTEND")),
                           ("missing", dict(texture=dict(slot=0, node="Missing", path=[])))):
        reply = bt.atlas_projection(**{**params, **overrides})
        check(not reply["ok"] and snapshot() == before, (key, reply))
        errors[key] = reply["error"]["code"]
    return errors


def frame(root, scene, target, masks, mapping, node, name, labels, extension):
    coarse = name.startswith("coarse")
    delta = .970703125 if name == "coarse" else -.029296875
    for key, panel in masks.items():
        panel.location.x = 0. if key in labels else 20.
    mapping.inputs["Location"].default_value = (delta, .03125, 0.) if coarse else (.125, -.25, 0.)
    mapping.inputs["Rotation"].default_value = (0., 0., 0. if coarse else radians(30))
    mapping.inputs["Scale"].default_value = (8., 1., 1.) if coarse else (1.25, .75, 1.)
    node.extension = extension
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), scene.render.filepath, scene.camera.session_uid,
                tuple(scene.camera.location), tuple(tuple(c.vector) for c in target.data.uv_layers["Atlas"].uv),
                [(obj.session_uid, tuple(obj.location), tuple(tuple(v.co) for v in obj.data.vertices),
                  state._material(obj.data.materials[0])) for obj in (target, *masks.values())],
                tuple(node.image.pixels), tuple((m.session_uid, m.users) for m in bpy.data.meshes))

    params = dict(uid=target.session_uid, layer="Atlas", image_size=[128, 128], anisotropy=1,
                  occluder_uids=[masks[k].session_uid for k in labels],
                  texture=dict(slot=0, node="Atlas", path=[]), probes=POINTS, timeout=180)
    before = snapshot()
    errors = guards(params, masks["A"].session_uid, snapshot) if name == "clear" else {}
    start, cpu = perf_counter(), process_time()
    query = success(bt.atlas_projection(**params))
    query_s = perf_counter()-start
    check(query["texture"]["material"]["uid"] == target.data.materials[0].session_uid > 0
          and query["texture"]["image"]["uid"] == node.image.session_uid > 0, "original texture identity")
    check(before == snapshot(), "query changed original")
    folder = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600))
    check(plan["ready"] and before == snapshot(), "render preflight")
    render = success(bt.render_still(plan=plan, timeout=600))
    check(render["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(folder/"main.png")
    try:
        check(tuple(image.size) == (128, 128), "sheet dimensions")
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "readback owner")
        bpy.data.images.remove(image, do_unlink=False)
    after = success(bt.atlas_projection(**params))
    check(before == snapshot() and query == after, "query after render")
    return dict(name=name, extension=extension, occluders=labels, query=query, errors=errors, points=POINTS,
                rgb=[pixels[y*128+x] for x, y in POINTS], mask_count=sum(b >= 128 for _, _, b in pixels),
                sheet=name+"/main.png", sha256=digest(folder/"main.png"), query_s=query_s,
                elapsed_s=perf_counter()-start, cpu_s=process_time()-cpu, peak_bytes=peak_bytes(),
                ready=True, restored=True, repeat=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Texture visibility")
        bpy.context.window.scene = scene
        target, masks, mapping, node = setup(scene)
        cases = [frame(root, scene, target, masks, mapping, node, *spec) for spec in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, filter_width=scene.cycles.filter_width,
                samples=scene.cycles.samples, device="CPU", image_size=[128, 128], target_uid=target.session_uid,
                material_uid=target.data.materials[0].session_uid, image_uid=node.image.session_uid,
                mask_uids={k: panel.session_uid for k, panel in masks.items()}, peak_bytes=peak_bytes(),
                cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    base.bpy = fixture.bpy = bpy
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
