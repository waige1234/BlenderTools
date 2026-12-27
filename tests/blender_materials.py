"""第六阶段首批。只在独立工厂后台创建场景，不保存 blend。"""

import json
import os
from pathlib import Path
import sys


def single(tree, kind):
    node, = [n for n in tree.nodes if n.type == kind]
    return node


def camera(scene):
    data = bpy.data.cameras.new("BT_Ortho")
    data.type, data.ortho_scale = "ORTHO", 4
    scene.camera = bpy.data.objects.new("BT_Camera", data)
    scene.collection.objects.link(scene.camera)
    scene.camera.location.z = 3
    scene.render.engine = "CYCLES"
    scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", 1, False
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 32, 16, 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"


def setup(root, scene):
    camera(scene)
    images = []
    for name, rgb in (("blue", (0, 0, 255)), ("gray", (128, 128, 128)), ("green", (0, 255, 0))):
        path = root/(name+".png")
        with path.open("xb") as f:
            f.write(png(rgb))
        images.append(bpy.data.images.load(str(path), check_existing=False))
    mat, owners, inner, outer = base.build(scene, images[0])
    trees = mat.node_tree, outer, inner
    # 第一个同名输出来自实例输入，第二个来自同一内层蓝图。
    for tree in (inner, outer):
        tree.interface.new_socket(name="Tint", in_out="INPUT", socket_type="NodeSocketColor")
        source = tree.nodes.new("NodeGroupInput").outputs[0]
        if tree == outer:
            nested = single(outer, "GROUP")
            nested.name = "Inner"
            tree.links.new(source, nested.inputs[0])
            source = nested.outputs[0]
        tree.links.new(source, single(tree, "GROUP_OUTPUT").inputs[0])
    tree = mat.node_tree
    a = single(tree, "GROUP")
    b = tree.nodes.new("ShaderNodeGroup")
    b.node_tree = outer
    for n, name, image in zip((a, b), ("A", "B"), images[1:], strict=True):
        n.name = name
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.name = name+"-input"
        tex.image = image
        tree.links.new(tex.outputs[0], n.inputs[0])
    # 同一数据槽的第三个引用，场景外对象使用空的 OBJECT 覆盖。
    hidden = bpy.data.objects.new("BT_NoScene", owners[0].data)
    hidden.material_slots[0].link = "OBJECT"
    hidden.material_slots[0].material = None
    bpy.context.view_layer.update()
    return mat, owners, trees, images


def use(tree, name, output):
    tree.links.new(tree.nodes[name].outputs[output], single(tree, "EMISSION").inputs["Color"])
    bpy.context.view_layer.update()


def observe(mat, owners, trees):
    def signature():
        c = bpy.context
        return (base.graph(trees), c.scene.frame_current, c.mode, c.active_object,
                list(c.selected_objects), len(bpy.data.materials), len(bpy.data.images),
                [(i.has_data, i.is_dirty) for i in bpy.data.images])
    before = signature()
    uid = mat.session_uid
    args = dict(material_uid=uid)
    steps = [("material_slots", dict(object_uid=o.session_uid)) for o in owners]+[
        ("material_users", args), ("shader_instances", dict(group_uid=trees[2].session_uid)),
        ("shader_nodes", dict(**args, node_type="TEX_IMAGE", check_files=True)),
        ("shader_sockets", dict(**args, node="A", direction="OUTPUT"))]
    batch = bt.batch([dict(tool=name, args=arguments) for name, arguments in steps])
    check(batch["ok"], batch)
    left, right, users, groups, textures, sockets = [step["data"] for step in batch["results"]]
    for full, step in zip((left, right, users, groups, textures, sockets), steps, strict=True):
        name, params = step
        last = success(bt.call(name, **params, offset=full["total"]-1, limit=1))
        check(last["items"] == full["items"][-1:] and last["next_offset"] is None, "last page")
    inner = success(bt.shader_sockets(**args, path=["A", "Inner"], node=single(trees[2], "TEX_IMAGE").name,
                                      direction="OUTPUT", identifier="Color"))
    check(inner["sockets"] == 1 and inner["items"][0]["peer"]["path"] == ["A", "Inner"], inner)
    group_rows = success(bt.shader_nodes(**args, node_type="GROUP"))
    check(group_rows["total"] == 4 and all(row["instances"] == 2 for row in group_rows["items"]),
          "group tree and instance counts")
    check(signature() == before, "query mutated the scene or loaded pixels")
    return dict(left=left, right=right, users=users, groups=groups, textures=textures, sockets=sockets)


def probe(root, scene):
    mat, owners, trees, images = setup(root, scene)
    tree, outer, inner = trees
    blue, gray, _ = images
    path = root/"blue.png"
    original = digest(path)
    frames = {}

    def record(label):
        bpy.context.view_layer.update()
        data = observe(mat, owners, trees)
        picture = base.frame(scene, root, "render-"+label)
        frames[label] = dict(data, **picture)
        with (root/(label+".json")).open("x", encoding="utf8") as f:
            json.dump(frames[label], f, allow_nan=False)

    record("before")
    start = base.graph(trees)
    invert = tree.nodes.new("ShaderNodeInvert")
    invert.name = "Flip"
    tree.links.new(tree.nodes["A"].outputs[1], invert.inputs["Color"])
    tree.links.new(invert.outputs[0], single(tree, "EMISSION").inputs["Color"])
    record("invert")
    invert.mute = True
    record("bypass")
    bypass = success(bt.shader_sockets(material_uid=mat.session_uid, node="Flip"))
    tree.nodes.remove(invert)
    use(tree, "A", 0)
    record("gray")
    gray.colorspace_settings.name = "Non-Color"
    record("linear")
    gray.colorspace_settings.name = "sRGB"
    use(tree, "B", 0)
    record("green")
    use(tree, "A", 1)
    left = owners[0].material_slots[0]
    local = mat.copy()
    try:
        left.link, left.material = "OBJECT", local
        use(local.node_tree, "B", 0)
        record("local")
        isolated = success(bt.shader_nodes(material_uid=local.session_uid, node_type="TEX_IMAGE"))
        check([v["name"] for v in isolated["items"] if v["connection"] == "OUTPUT"] == ["B-input"], isolated)
        check(list(blue.pixels[:3]) == [0., 0., 1.] and blue.has_data and digest(path) == original, "need cached source")
        path.unlink()
        try:
            record("cached")
            blue.reload()
            record("missing")
        finally:
            with path.open("xb") as f:
                f.write(png((0, 0, 255)))
            blue.reload()
    finally:
        check(left.material == local, "changed slot")
        left.material = None
        left.link = "DATA"
        check(local.users == 0, "copy still shared")
        bpy.data.materials.remove(local)
    record("after")
    check(base.graph(trees) == start and digest(path) == original, "restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(), bypass=bypass,
                frames=list(frames), restored=True, source=original)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, success
    from tools.run_image_exchange_test import png
    import BlenderTools as bt
    import blender_node_prerequisites as base
    base.bpy, base.check, base.digest = bpy, check, digest
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Materials")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
