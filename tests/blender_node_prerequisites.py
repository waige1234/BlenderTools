"""第六阶段前置探针。仅在独立工厂进程的临时场景中比较共享材质和双层节点组。"""

import json
import os
from pathlib import Path
import sys


def group(label, nested=None, image=None):
    tree = bpy.data.node_groups.new(label, "ShaderNodeTree")
    for _ in range(2):
        tree.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    output = tree.nodes.new("NodeGroupOutput")
    a, b = output.inputs[:2]
    check(a.name == b.name and a.identifier != b.identifier, "duplicate labels")
    if nested:
        node = tree.nodes.new("ShaderNodeGroup")
        node.node_tree = nested
        source = node.outputs[1]
    else:
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        source = node.outputs["Color"]
    tree.links.new(source, b)
    return tree


def build(scene, image):
    inner = group("BT_Inner", image=image)
    outer = group("BT_Outer", nested=inner)
    mat = bpy.data.materials.new("BT_Shared")
    if mat.node_tree is None:
        mat.use_nodes = True
    tree = mat.node_tree
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = outer
    emit = tree.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (1, 0, 0, 1)
    target, = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
    tree.links.new(node.outputs[1], emit.inputs["Color"])
    tree.links.new(emit.outputs[0], target.inputs["Surface"])
    owners = []
    for x in (-1, 1):
        mesh = bpy.data.meshes.new("BT_Panel")
        mesh.from_pydata([(-.95, -.95, 0), (.95, -.95, 0), (.95, .95, 0), (-.95, .95, 0)], [], [(0, 1, 2, 3)])
        mesh.materials.append(mat)
        obj = bpy.data.objects.new("BT_Panel", mesh)
        scene.collection.objects.link(obj)
        obj.location.x = x
        owners.append(obj)
    return mat, owners, inner, outer


def graph(trees):
    return [dict(uid=t.session_uid, users=t.users, nodes=len(t.nodes),
                 links=sorted((l.from_node.name, l.from_socket.identifier,
                               l.to_node.name, l.to_socket.identifier) for l in t.links)) for t in trees]


def frame(scene, root, name):
    path = root/(name+".png")
    check(not path.exists() and not path.is_symlink(), "occupied output")
    scene.render.filepath = str(path)
    check(bpy.ops.render.render.poll() and
          bpy.ops.render.render(write_still=True, scene=scene.name) == {"FINISHED"}, "render")
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        check(list(image.size) == [32, 16], "dimensions")
        pixels = list(image.pixels[:])
        rgb = [pixels[i:i+3] for i in (4*(8*32+8), 4*(8*32+24))]
        return dict(samples=rgb, sha256=digest(path))
    finally:
        check(not image.users, "preview in use")
        bpy.data.images.remove(image)


def probe(root, scene):
    camera = bpy.data.cameras.new("BT_Phase6")
    camera.type, camera.ortho_scale = "ORTHO", 4
    scene.camera = bpy.data.objects.new("BT_Camera", camera)
    scene.collection.objects.link(scene.camera)
    scene.camera.location.z = 3
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", 1, False
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 32, 16, 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    path = root/"blue.png"
    with path.open("xb") as stream:
        stream.write(png((0, 0, 255)))
    original = digest(path)
    image = bpy.data.images.load(str(path), check_existing=False)
    mat, owners, inner, outer = build(scene, image)
    trees = mat.node_tree, outer, inner
    bpy.context.view_layer.update()

    def reports():
        return [success(bt.material_dependencies(object_uid=o.session_uid, check_files=True)) for o in owners]

    before, links = reports(), graph(trees)
    check(mat.users == 2 and all(row["items"][0]["connection"] == "POSSIBLE" and
          not row["missing"] for row in before), "shared group")
    image.filepath = str(root/"absent.png")
    try:
        missing = reports()
        check(all(row["missing"] == 1 and "MISSING_TEXTURE" in row["warnings"]
                  and not row["blockers"] for row in missing), "missing group warning")
    finally:
        image.filepath = str(path)
        image.reload()
    check(before == reports() and graph(trees) == links, "dependency restoration")
    frames = [frame(scene, root, "before")]
    local = mat.copy()
    try:
        owners[0].data.materials[0] = local
        emit, = [n for n in local.node_tree.nodes if n.type == "EMISSION"]
        link, = emit.inputs["Color"].links
        local.node_tree.links.remove(link)
        check(mat.users == local.users == 1 and owners[1].data.materials[0] == mat, "material users")
        changed = reports()
        check([r["items"][0]["connection"] for r in changed] == ["UNUSED", "POSSIBLE"], "isolation")
        frames.append(frame(scene, root, "single"))
    finally:
        check(owners[0].data.materials[0] == local, "slot changed")
        owners[0].data.materials[0] = mat
        check(local.users == 0, "copy in use")
        bpy.data.materials.remove(local)
    frames.append(frame(scene, root, "after"))
    check(before == reports() and graph(trees) == links and mat.users == 2 and digest(path) == original, "restore")
    for row, colors in zip(frames, [(2, 2), (0, 2), (2, 2)], strict=True):
        for pixel, channel in zip(row["samples"], colors, strict=True):
            check(pixel[channel] > .95 and sum(pixel)-pixel[channel] < .03, "panel color")
    return dict(frames=frames, graph=links, source=original, restored=True, users=mat.users,
                missing=[r["warnings"] for r in missing], version=bpy.app.version_string,
                build=bpy.app.build_hash.decode(), pid=os.getpid())


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, success
    from tools.run_image_exchange_test import png
    import BlenderTools as bt
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Prerequisite")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene, "scene restore")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
