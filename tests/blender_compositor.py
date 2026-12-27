"""独立工厂后台，检查合成配置、实际主图及文件输出。只渲染已核准的新目录。"""

import json
import os
from pathlib import Path
import sys


def setup(scene, root):
    fx.camera(scene)
    render = scene.render
    render.dither_intensity = 0
    render.use_sequencer = False
    render.use_compositing = True
    render.compositor_device = "CPU"
    render.image_settings.color_mode = "RGB"
    render.image_settings.color_depth = "8"
    mesh = bpy.data.meshes.new("BT_Panel")
    mesh.from_pydata([(-3, -2, 0), (3, -2, 0), (3, 2, 0), (-3, 2, 0)], [], [(0, 1, 2, 3)])
    mesh.update()
    obj = bpy.data.objects.new("BT_Panel", mesh)
    scene.collection.objects.link(obj)
    scene.view_layers[0].name = "Blue"
    scene.view_layers.new("Red")
    for name, color in (("Blue", (0, 0, 1, 1)), ("Red", (1, 0, 0, 1))):
        mat = bpy.data.materials.new(name)
        if mat.node_tree is None:
            mat.use_nodes = True
        emission = mat.node_tree.nodes.new("ShaderNodeEmission")
        emission.inputs["Color"].default_value = color
        mat.node_tree.links.new(emission.outputs[0], fx.single(mat.node_tree, "OUTPUT_MATERIAL").inputs["Surface"])
        if name == "Blue":
            mesh.materials.append(mat)
        else:
            scene.view_layers[name].material_override = mat

    def group(name):
        tree = bpy.data.node_groups.new(name, "CompositorNodeTree")
        tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        output = tree.nodes.new("NodeGroupOutput")
        output.name = "Result"
        if name != "BT_Root":
            tree.interface.new_socket(name="Image", in_out="INPUT", socket_type="NodeSocketColor")
            tree.nodes.new("NodeGroupInput").name = "Source"
        return tree

    def instance(tree, child, name, source):
        node = tree.nodes.new("CompositorNodeGroup")
        node.name, node.node_tree = name, child
        tree.links.new(source, node.inputs[0])
        return node

    inner, outer, tree = map(group, ("BT_Inner", "BT_Outer", "BT_Root"))
    invert = inner.nodes.new("CompositorNodeInvert")
    invert.name = "Flip"
    inner.links.new(inner.nodes["Source"].outputs[0], invert.inputs["Color"])
    inner.links.new(invert.outputs[0], inner.nodes["Result"].inputs[0])
    sub = instance(outer, inner, "Inner", outer.nodes["Source"].outputs[0])
    outer.links.new(sub.outputs[0], outer.nodes["Result"].inputs[0])
    scene.compositing_node_group = tree
    for index, (name, layer) in enumerate((("A", "Blue"), ("B", "Red"))):
        source = tree.nodes.new("CompositorNodeRLayers")
        source.name, source.scene, source.layer = layer, scene, layer
        node = instance(tree, outer, name, source.outputs["Image"])
        if index == 0:
            tree.links.new(node.outputs[0], tree.nodes["Result"].inputs[index])
    file = tree.nodes.new("CompositorNodeOutputFile")
    file.name = "Save"
    file.directory = str(root/"side")
    file.file_name = "take_####_"
    file.format.media_type = "IMAGE"
    file.format.file_format = "PNG"
    file.format.color_mode = "RGB"
    file.format.color_depth = "8"
    for index, (label, name) in enumerate((("Raw", "Blue"), ("Post", "B"), ("Spare", None))):
        file.file_output_items.new("RGBA", label)
        if name:
            tree.links.new(tree.nodes[name].outputs[0], file.inputs[index])
    scene.frame_set(7)
    bpy.context.view_layer.update()
    return tree, outer, inner, file


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        check(list(image.size) == [32, 16], "size")
        rgb = list(image.pixels[:])
        return dict(sha256=digest(path), minimum=[min(rgb[i::4]) for i in range(3)],
                    maximum=[max(rgb[i::4]) for i in range(3)])
    finally:
        check(not image.users, "image used")
        bpy.data.images.remove(image)


def state(scene, root):
    context = bpy.context
    return dict(scene=context.scene.session_uid, layer=context.view_layer.name, mode=context.mode,
                active=getattr(context.active_object, "session_uid", None),
                selected=sorted(v.session_uid for v in context.selected_objects),
                units=[scene.unit_settings.system, scene.unit_settings.scale_length],
                fps=[scene.render.fps, scene.render.fps_base],
                dirty=bpy.data.is_dirty, frame=scene.frame_current, subframe=scene.frame_subframe,
                scenes=[(s.session_uid, getattr(s.compositing_node_group, "session_uid", None),
                         s.render.use_compositing, s.render.filepath,
                         [(v.name, v.use) for v in s.view_layers]) for s in bpy.data.scenes],
                images=sorted(i.session_uid for i in bpy.data.images),
                groups=[(t.session_uid, t.users, [(n.name, n.mute, getattr(n, "is_active_output", None),
                          getattr(n, "file_name", None), getattr(n, "directory", None)) for n in t.nodes],
                         links(t)) for t in bpy.data.node_groups],
                files=sorted((str(p.relative_to(root)), digest(p) if p.is_file() else None) for p in root.rglob("*")))


def probe(root, scene):
    base = state(scene, root)
    empty = success(bt.compositor())
    check(not empty["tree"] and state(scene, root) == base, "empty tree changed")
    tree, _, inner, file = setup(scene, root)
    alternate = bpy.data.scenes.new("BT_Reference")
    alternate.compositing_node_group = tree
    alt_uid = alternate.session_uid
    alternate.render.use_compositing = False
    baseline = state(scene, root)
    control = success(bt.compositor(scene_uid=alt_uid))
    sources = success(bt.compositor_nodes(scene_uid=alt_uid, node_type="R_LAYERS"))
    groups = success(bt.compositor_nodes(group_uid=inner.session_uid))
    short = success(bt.compositor_nodes(max_depth=1))
    page = success(bt.compositor_nodes(group_uid=inner.session_uid, offset=1, limit=1))
    check(page["items"] == groups["items"][1:], page)
    failure(bt.compositor_sockets(path=["Inner"], node="Flip"), "NOT_FOUND")
    failure(bt.compositor(scene_uid=tree.session_uid), "NOT_FOUND")
    check(state(scene, root) == baseline, "context changed")
    render = scene.render
    original = render.filepath, file.directory, file.file_name
    render.filepath = "//still.png"
    file.directory = "//exports/"
    relative = success(bt.compositor_outputs(include_paths=True, check_files=True))
    file.directory = str(root/"collision")
    render.filepath = str(root/"collision"/"take_0007_Raw.png")
    collision = success(bt.compositor_outputs(include_paths=True, check_files=True, limit=1))
    file.file_name = "{scene_name}_"
    template = success(bt.compositor_outputs(check_files=True))
    render.filepath, file.directory, file.file_name = original
    check(not any(root.iterdir()), "metadata query created files")
    # 多根图像入口只做只读检查，使用独立、从不渲染的树。
    separate = bpy.data.node_groups.new("BT_InspectOnly", "CompositorNodeTree")
    alternate.compositing_node_group = separate
    for _ in range(2):
        separate.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    out = separate.nodes.new("NodeGroupOutput")
    layer = separate.nodes.new("CompositorNodeRLayers")
    layer.scene = scene
    for index in range(2):
        separate.links.new(layer.outputs["Image"], out.inputs[index])
    separate.nodes.new("CompositorNodeViewer")
    multiple = success(bt.compositor_outputs(scene_uid=alt_uid))
    alternate.compositing_node_group = tree
    check(not separate.users, "extra user")
    bpy.data.node_groups.remove(separate)
    scene.view_layers["Red"].use = False
    disabled_layer = success(bt.compositor_nodes(node_type="R_LAYERS"))
    scene.view_layers["Red"].use = True
    flip = inner.nodes["Flip"]
    result = tree.nodes["Result"]
    records = {}

    def capture(label):
        dest = root/label
        dest.mkdir()
        render.filepath = str(dest/("main_####.png" if label == "frame" else "main.png"))
        file.directory = str(dest/"side")
        bpy.context.view_layer.update()
        before = state(scene, root)
        steps = [dict(tool=k, args=v) for k, v in (
            ("compositor", {}), ("compositor_nodes", dict(node_type="INVERT")),
            ("compositor_nodes", dict(node_type="R_LAYERS")),
            ("compositor_sockets", dict(node="Flip", path=["A", "Inner"])),
            ("compositor_sockets", dict(node="Inner", path=["B"], direction="OUTPUT")),
            ("compositor_outputs", dict(check_files=True, include_paths=True)))]
        reply = bt.batch(steps)
        check(reply["ok"] and reply["completed"] == len(steps), reply)
        summary, nodes, layers, sockets, boundary, outputs = map(success, reply["results"])
        private = success(bt.compositor_outputs())
        check(not private["render"]["still"]["path"] and str(root) not in str(private), private)
        check(state(scene, root) == before and not any(dest.iterdir()), "read side effect")
        check(tree == scene.compositing_node_group and render.filepath == outputs["render"]["still"]["path"]
              and Path(render.filepath).parent == dest and file.directory == str(dest/"side")
              and file.file_name in ("take_####_", "plain_") and
              [s.name for s in file.file_output_items] == ["Raw", "Post", "Spare"], "output scope")
        check(bpy.ops.render.render.poll() and bpy.ops.render.render(write_still=True) == {"FINISHED"}, label)
        after = state(scene, root)
        written = success(bt.compositor_outputs(check_files=True, include_paths=True))
        check(after == state(scene, root), "post-render query")
        files = {p.relative_to(dest).as_posix(): pixels(p) for p in sorted(dest.rglob("*")) if p.is_file()}
        records[label] = dict(summary=summary, nodes=nodes, layers=layers, sockets=sockets, boundary=boundary,
                              outputs=outputs, written=written, files=files)

    capture("before")
    render.use_compositing = False
    capture("disabled")
    render.use_compositing = True
    flip.mute = True
    capture("bypass")
    flip.mute = False
    flip.inputs["Factor"].default_value = .5
    capture("half")
    flip.inputs["Factor"].default_value = 1.
    tree.nodes["Blue"].layer = "Red"
    capture("red")
    tree.nodes["Blue"].layer = "Blue"
    tree.links.new(tree.nodes["B"].outputs[0], result.inputs[0])
    capture("switch")
    tree.links.new(tree.nodes["A"].outputs[0], result.inputs[0])
    file.mute = True
    capture("muted")
    file.mute = False
    tree.links.remove(file.inputs[1].links[0])
    capture("unlinked")
    tree.links.new(tree.nodes["B"].outputs[0], file.inputs[1])
    scene.frame_set(12)
    capture("frame")
    scene.frame_set(7)
    file.file_name = "plain_"
    capture("plain")
    file.file_name = original[2]
    capture("after")
    render.filepath, file.directory, file.file_name = original
    # 只在不参与渲染的独立节点中验证输入图像和缓存，不移除源文件。
    image = bpy.data.images.load(str(root/"before"/"main.png"), check_existing=False)
    image_node = tree.nodes.new("CompositorNodeImage")
    image_node.image = image
    present = success(bt.compositor_nodes(node_type="IMAGE", check_files=True))
    image.filepath = str(root/"missing.png")
    missing = success(bt.compositor_nodes(node_type="IMAGE", check_files=True))
    tree.nodes.remove(image_node)
    check(not image.users, "image user")
    bpy.data.images.remove(image)
    final = state(scene, root)
    for key in ("scene", "layer", "mode", "active", "selected", "frame", "subframe", "scenes", "groups", "units", "fps"):
        check(baseline[key] == final[key], key)
    check(success(bt.compositor(scene_uid=alt_uid)) == control, "other scene")
    check(records["before"]["summary"] == records["after"]["summary"], "restored")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                empty=empty, control=control, sources=sources, groups=groups, short=short["graph"],
                relative=relative, collision=collision, template=template, multiple=multiple,
                disabled_layer=disabled_layer, present=present, missing=missing, baseline=baseline,
                cases=records, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, success
    import BlenderTools as bt
    from BlenderTools._material_state import links
    import blender_materials as fx
    fx.bpy = bpy
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Compositor")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
