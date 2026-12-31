"""独立后台。实烘焙斜边图集，原生缩小，再用 Cycles 图像节点采样原始像素中心。"""

import json
from math import floor
import os
from pathlib import Path
import sys


SIZE = 64
CASES = (("near", 4, 1), ("wide", 16, 1), ("padded", 16, 6))
TARGETS = (16, 8)
FILTERS = ("Closest", "Linear")


def save(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, allow_nan=False, indent=2)


def samples(gap):
    # 像素原点在左下。各行沿红绿斜边分别取最后和第一个核心像素，首尾另设红色内部对照。
    points = [(16, 24, 0)]
    for y in (16, 24, 32, 40, 48):
        left = floor(25 + 2*(y+.5-8)/48 - .5)
        points.extend(((left, y, 0), (left+1+gap, y, 1)))
    return points + [(16, 40, 0)]


def bake(root, name, gap, margin):
    scene = bpy.data.scenes.new("Atlas " + name)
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
            edge = 25 + 2*y
            u = (edge+gap if x == 1 else 56) if index else (8 if x == 0 else edge)
            uv.uv[loop.index].vector = (u/SIZE, (8+48*y)/SIZE)
        obj.data.update()
    layer = bpy.context.view_layer
    layer.objects.active = panels[0]
    panels[0].select_set(True)
    layer.update()
    ids = [o.session_uid for o in panels]

    def baseline():
        return ([state.source(uid) for uid in ids], state.selection(), tuple(shared.pixels),
                [sorted((v.session_uid, v.users) for v in group) for group in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials)])

    previous = baseline()
    path = root/(name+".png")
    p = success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[path.name],
                                       uv_layer="Atlas", margin_px=margin, bake_type="EMIT", timeout=300))
    check(p["ready"] and baseline() == previous, (name, p["blockers"]))
    reply = success(bt.bake(plan=p, timeout=300))
    check(reply["restored"] and reply["delivered"] == [path.name] and baseline() == previous, name)
    edge = reply["atlas"]["edge_check"]
    check(edge["complete"] and edge["status"] == "PASS" and not edge["contaminated_pixels"], name)
    profile = root/(name+".json")
    save(profile, edge["profile"])
    first = success(bt.atlas_mipmaps(path=str(path), profile=edge["profile"], levels=[1],
                                      filters=["NEAREST"], timeout=120))
    check(first["status"] == "PASS", (name, first))
    mipmaps = success(bt.atlas_mipmaps(path=str(path), profile=edge["profile"], levels=[2, 3], timeout=120))
    check(baseline() == previous, "offline check modified the bake scene")
    return dict(name=name, gap=gap, margin_px=margin, source=path.name, sha256=digest(path),
                profile=profile.name, samples=samples(gap), edge_checked=edge["checked_pixels"],
                first=first, mipmaps=mipmaps,
                restored=True)


def load_image(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    image.colorspace_settings.name = "Non-Color"
    return image


def rgb(image):
    values = tuple(image.pixels)
    return [tuple(round(v*255) for v in values[i:i+3]) for i in range(0, len(values), 4)]


def downsize(root, scene, case, size):
    # 每个分辨率重新加载交付原图。只在临时图像缓冲区执行 Blender 原生缩放。
    image = load_image(root/case["source"])
    try:
        check(tuple(image.size) == (SIZE, SIZE), "source dimensions")
        source = rgb(image)
        for x, y, channel in case["samples"]:
            check(source[y*SIZE+x] == ((255, 0, 0), (0, 255, 0))[channel], (case["name"], x, y))
        image.scale(size, size)
        check(tuple(image.size) == (size, size), "scale")
        output = root/(case["name"]+"_"+str(size)+".png")
        check(not output.exists(), "refuse overwrite")
        image.save_render(str(output), scene=scene)
    finally:
        check(not image.users, "unexpected image reference")
        bpy.data.images.remove(image, do_unlink=False)
    check(digest(root/case["source"]) == case["sha256"], "source changed")
    result = load_image(output)
    check(tuple(result.size) == (size, size), "scaled dimensions")
    return result, output.name


def texture(image, interpolation):
    mat = bpy.data.materials.new("Measurement")
    tree = mat.node_tree
    emit = tree.nodes.new("ShaderNodeEmission")
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.interpolation = interpolation
    node.extension = "EXTEND"
    coord = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(coord.outputs["UV"], node.inputs["Vector"])
    tree.links.new(node.outputs["Color"], emit.inputs["Color"])
    tree.links.new(emit.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
    return mat


def render(root, cases):
    scene = bpy.data.scenes.new("Filter samples")
    bpy.context.window.scene = scene
    r = scene.render
    r.engine = "CYCLES"
    r.resolution_x = r.resolution_y = 192
    r.resolution_percentage = 100
    r.dither_intensity = 0
    r.use_compositing = r.use_sequencer = False
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.image_settings.color_depth = "8"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.use_denoising = scene.cycles.use_adaptive_sampling = False
    scene.view_settings.view_transform = "Raw"
    camera = bpy.data.objects.new("View", bpy.data.cameras.new("Ortho"))
    scene.collection.objects.link(camera)
    camera.location = (6, 6, 5)
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 12
    scene.camera = camera
    rows, vertices, faces, materials, centers = [], [], [], [], []
    for case in cases:
        for n in TARGETS:
            image, filename = downsize(root, scene, case, n)
            for interpolation in FILTERS:
                row = len(rows)
                materials.append(texture(image, interpolation))
                rows.append(dict(case=case["name"], size=n, filter=interpolation, image=filename))
                for col, (x, y, _) in enumerate(case["samples"]):
                    start = len(vertices)
                    vertices.extend([(col, row, 0), (col+1, row, 0), (col+1, row+1, 0), (col, row+1, 0)])
                    faces.append(tuple(range(start, start+4)))
                    centers.append(((x+.5)/SIZE, (y+.5)/SIZE))
    check(len(rows) == 12 and len(centers) == 144, "sample grid")
    mesh = bpy.data.meshes.new("Sample grid")
    mesh.from_pydata(vertices, [], faces)
    for mat in materials:
        mesh.materials.append(mat)
    uv = mesh.uv_layers.new(name="Centers")
    for face, center in zip(mesh.polygons, centers, strict=True):
        face.material_index = face.index//12
        # 每块四角使用同一 UV，避免引入屏幕空间导数和其他隐式缩放。
        for index in face.loop_indices:
            uv.uv[index].vector = center
    mesh.update()
    grid = bpy.data.objects.new("Grid", mesh)
    scene.collection.objects.link(grid)
    bpy.context.view_layer.update()
    before = state.selection(), r.filepath, scene.camera.session_uid, tuple(mesh.uv_layers.keys())
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(root/"sheet"), timeout=300))
    check(plan["ready"], plan)
    result = success(bt.render_still(plan=plan, timeout=300))
    check(result["restored"] and before == (state.selection(), r.filepath, scene.camera.session_uid,
                                            tuple(mesh.uv_layers.keys())), "render restore")
    image = load_image(root/"sheet"/"main.png")
    try:
        check(tuple(image.size) == (192, 192), "render dimensions")
        pixels = rgb(image)
    finally:
        check(image.users == 0, "render readback")
        bpy.data.images.remove(image, do_unlink=False)
    for i, row in enumerate(rows):
        values = [pixels[(i*16+8)*192+j*16+8] for j in range(12)]
        check(values[0] == values[-1] == (255, 0, 0), ("controls", i, values))
        points = cases[i//4]["samples"]
        foreign = [value[1-point[2]] for value, point in zip(values, points, strict=True)]
        missing = [max(0, 255-sum(v)) for v in values]
        row.update(rgb=values, max_foreign=max(foreign), max_background=max(missing),
                   foreign_sum=sum(foreign), background_sum=sum(missing))
    return rows


def exercise(root):
    original = bpy.context.scene
    baseline = state.selection()
    try:
        cases = [bake(root, *settings) for settings in CASES]
        rows = render(root, cases)
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(state.selection() == baseline and bpy.context.scene == original and not bpy.data.filepath, "scene")
    check(all(digest(root/case["source"]) == case["sha256"] for case in cases), "unchanged delivery")
    totals = {name: {key: sum(r[key] for r in rows if r["case"] == name)
                      for key in ("foreign_sum", "background_sum")} for name, _, _ in CASES}
    check(totals["near"]["foreign_sum"] > totals["wide"]["foreign_sum"] == 0, totals)
    check(totals["wide"]["background_sum"] > totals["padded"]["background_sum"], totals)
    index = {(r["case"], r["size"], r["filter"]): r for r in rows}
    for method in FILTERS:
        check(index["near", 8, method]["max_foreign"] > index["near", 16, method]["max_foreign"],
              "reduction contrast")
        check(not index["padded", 16, method]["max_background"] and
              not index["padded", 16, method]["max_foreign"], "protected 16px image")
    check(index["padded", 8, "Linear"]["max_foreign"] > index["padded", 8, "Closest"]["max_foreign"],
          "residual near the diagonal")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                size=SIZE, cases=cases, rows=rows, totals=totals, sheet="sheet/main.png", restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, digest, success
    import blender_projection as asset
    import blender_atlas_bake as material

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh required")
    asset.bpy = material.bpy = bpy
    report = exercise(root)
    save(root/"receipt.json", report)
    print(report["totals"])
