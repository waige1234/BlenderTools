"""独立工厂后台。把求值 UV 和覆盖掩码编码为 RGB，核对相机投影的像素中心。"""

from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


CASES = (("near", "PERSP", 4, 0, 0), ("mid", "PERSP", 8, 0, 0), ("far", "PERSP", 16, 0, 0),
         ("ortho_near", "ORTHO", 4, 0, 0), ("ortho_far", "ORTHO", 16, 0, 0),
         ("cropped", "PERSP", 4, 0, -1.5), ("tilted", "PERSP", 4, 32, 0))


def probes(width, height):
    offsets = ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1), (-6, 5), (6, -5),
               (-8, 0), (7, 0), (8, 0), (-9, 0), (-16, 0), (15, 0), (16, 0), (-17, 0),
               (-32, 0), (31, 0), (32, 0), (-33, 0), (-28, 14), (20, -16), (0, 31), (0, 32))
    return [[width//2+x, height//2+y] for x, y in offsets]+[[0, height//2], [1, 1], [width-2, height-2]]


def setup(scene):
    r = scene.render
    r.engine = "CYCLES"
    r.dither_intensity = 0
    r.use_compositing = r.use_sequencer = r.film_transparent = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    r.pixel_aspect_x = r.pixel_aspect_y = 1.
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.cycles.seed = 0
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    # 取窄核以对照像素中心。此处不模拟默认宽抗锯齿滤波。
    scene.cycles.pixel_filter_type = "GAUSSIAN"
    scene.cycles.filter_width = .01
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    scene.world = None
    cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Projection"))
    scene.collection.objects.link(cam)
    cam.data.sensor_fit = "HORIZONTAL"
    cam.data.sensor_width = cam.data.lens = 36
    cam.data.ortho_scale = 4
    cam.data.clip_start, cam.data.clip_end = .1, 100.
    scene.camera = cam
    mesh = bpy.data.meshes.new("Affine UV")
    mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    layer = mesh.uv_layers.new(name="Atlas")
    uv = ((.125, .1875), (.875, .0625), (.9375, .625), (.1875, .75))
    for loop in mesh.loops:
        layer.uv[loop.index].vector = uv[loop.vertex_index]
    mesh.update()
    panel = bpy.data.objects.new("Panel", mesh)
    scene.collection.objects.link(panel)
    panel.modifiers.new("Evaluated triangles", "TRIANGULATE")
    material = bpy.data.materials.new("RG = UV, B = coverage")
    tree = material.node_tree
    node = tree.nodes.new("ShaderNodeUVMap")
    node.uv_map = "Atlas"
    add = tree.nodes.new("ShaderNodeVectorMath")
    add.operation = "ADD"
    add.inputs[1].default_value = (0., 0., 1.)
    emit = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(node.outputs["UV"], add.inputs[0])
    tree.links.new(add.outputs["Vector"], emit.inputs["Color"])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    mesh.materials.append(material)
    panel.select_set(True)
    bpy.context.view_layer.objects.active = panel
    bpy.context.view_layer.update()
    return cam, panel


def frame(root, scene, cam, obj, name, kind, distance, tilt, shift):
    r = scene.render
    width, height = (160, 96) if tilt else (128, 128)
    r.resolution_x, r.resolution_y = 2*width, 2*height
    r.resolution_percentage = 50
    cam.location = (0, 0, distance)
    cam.data.type = kind
    obj.rotation_euler[1] = radians(tilt)
    obj.location.x = shift
    bpy.context.view_layer.update()

    def snapshot():
        return (state.selection(), r.filepath, r.resolution_x, r.resolution_y, r.resolution_percentage,
                scene.camera.session_uid, scene.view_settings.view_transform, tuple(cam.location),
                cam.data.type, cam.data.lens, cam.data.sensor_width, cam.data.ortho_scale,
                tuple(obj.location), tuple(obj.rotation_euler), tuple(tuple(v.co) for v in obj.data.vertices),
                tuple(tuple(c.vector) for c in obj.data.uv_layers["Atlas"].uv),
                state._material(obj.data.materials[0]), tuple((m.type, m.show_render) for m in obj.modifiers),
                sorted((mesh.session_uid, mesh.users) for mesh in bpy.data.meshes))

    before = snapshot()
    points = probes(width, height)
    params = dict(uid=obj.session_uid, layer="Atlas", image_size=[128, 128],
                  anisotropy=1, probes=points, timeout=180)
    start, cpu = perf_counter(), process_time()
    result = success(bt.atlas_projection(**params))
    query_s = perf_counter()-start
    check(snapshot() == before, "projection changed the scene")
    directory = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(directory), timeout=600))
    check(plan["ready"] and before == snapshot(), "render preflight")
    render = success(bt.render_still(plan=plan, timeout=600))
    check(render["restored"] and before == snapshot(), "render restore")
    image = fixture.load_image(directory/"main.png")
    try:
        check(tuple(image.size) == (width, height), "image size")
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "readback reference")
        bpy.data.images.remove(image, do_unlink=False)
    colors = [pixels[y*width+x] for x, y in points]
    fields = ("size", "covered_pixels", "coverage", "samples", "lod_range", "distance_range",
              "lod_floor_pixels", "scope", "minimum", "maximum")
    query = {k: result[k] for k in fields}
    after = success(bt.atlas_projection(**params))
    check(before == snapshot() and query == {k: after[k] for k in fields}, "projection after render")
    return dict(name=name, size=[width, height], camera=kind, z=distance, tilt=tilt, shift=shift,
                points=points, rgb=colors, query=query, sheet=name+"/main.png", sha256=digest(directory/"main.png"),
                mask_count=sum(b >= 128 for _, _, b in pixels), query_s=query_s, elapsed_s=perf_counter()-start,
                cpu_s=process_time()-cpu, peak_bytes=peak_bytes(), ready=True, repeat=True, restored=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Projection controls")
        bpy.context.window.scene = scene
        camera, panel = setup(scene)
        counts = [success(bt.mesh(uid=panel.session_uid, source=src, fields=["polygons"]))["polygons"]
                  for src in ("ORIGINAL", "EVALUATED")]
        check(counts == [1, 2], "original and evaluated faces")
        rows = [frame(root, scene, camera, panel, *params) for params in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                image_size=[128, 128], anisotropy=1, device="CPU", polygons=counts,
                filter=scene.cycles.pixel_filter_type, filter_width=scene.cycles.filter_width,
                percentage=scene.render.resolution_percentage, samples=scene.cycles.samples,
                cases=rows, peak_bytes=peak_bytes(), restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_filter as fixture

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    fixture.bpy = bpy
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
