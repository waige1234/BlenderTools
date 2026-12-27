"""仅独立工厂后台。测试脚本执行烘焙，工具只读预检。"""

from array import array
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


def setup(scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_denoising = False
    scene.cycles.samples = 1
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.dither_intensity = 0
    scene.view_settings.view_transform = "Standard"
    mesh = bpy.data.meshes.new("Panels")
    obj = bpy.data.objects.new("Baker", mesh)
    scene.collection.objects.link(obj)
    mesh.from_pydata([(x, y, 0) for x in range(3) for y in range(2)], [], [(0, 2, 3, 1), (2, 4, 5, 3)])
    mesh.update()
    for uv_name in ("Atlas", "Swap"):
        layer = mesh.uv_layers.new(name=uv_name, do_init=False)
        for i in range(8):
            u, v = [(0, 0), (1, 0), (1, 1), (0, 1)][i % 4]
            side = i//4 if uv_name == "Atlas" else 1-i//4
            layer.uv[i].vector = ((u+side)/2, v)
    mesh.uv_layers.active_index = 1
    mesh.uv_layers["Swap"].active_render = True
    image = bpy.data.images.new("Original", 32, 16, alpha=False)
    image.pixels.foreach_set([0, 0, 1, 1, 1, 1, 0, 1]*256)
    image.update()
    for j, color in enumerate(((1, 0, 0, 1), (0, 1, 0, 1))):
        mat = bpy.data.materials.new("Panel"+str(j))
        tree = mat.node_tree
        shader = tree.nodes.new("ShaderNodeEmission")
        shader.inputs["Color"].default_value = color
        tree.links.new(shader.outputs[0], tree.get_output_node("CYCLES").inputs["Surface"])
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.name = "Target"
        tree.nodes.active = node
        mesh.materials.append(mat)
    mesh.polygons[1].material_index = 1
    peer = obj.copy()
    scene.collection.objects.link(peer)
    peer.location.x = 4
    obj.material_slots[1].link = "OBJECT"
    obj.material_slots[1].material = mesh.materials[1]
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj, peer, image


def pixels(image):
    values = array("f", [0])*len(image.pixels)
    image.pixels.foreach_get(values)
    return sha256(values).hexdigest()


def snapshot(scene, obj, peer, original):
    ctx = bpy.context
    mesh = obj.data
    r = scene.render
    return dict(scene=ctx.scene.session_uid, layer=ctx.view_layer.name, workspace=ctx.workspace.session_uid,
                mode=ctx.mode, dirty=bpy.data.is_dirty, active=ctx.active_object.session_uid,
                selected=sorted(x.session_uid for x in ctx.selected_objects),
                frame=[scene.frame_current, scene.frame_subframe], camera=scene.camera.name if scene.camera else None,
                settings=[r.engine, r.filepath, r.bake.target, r.bake.save_mode, r.bake.use_clear,
                          r.bake.use_selected_to_active, r.bake.margin, scene.cycles.samples, scene.cycles.device],
                ids=[sorted((v.session_uid, v.users) for v in values) for values in
                     (bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials, bpy.data.node_groups)],
                owners=[(o.session_uid, o.data.session_uid, o.active_material_index,
                         [(s.link, s.material.session_uid if s.material else None) for s in o.material_slots])
                        for o in (obj, peer)],
                uv=[(v.name, v.active, v.active_render, [list(u.vector) for u in v.uv]) for v in mesh.uv_layers],
                faces=[p.material_index for p in mesh.polygons], vertices=[list(v.co) for v in mesh.vertices],
                trees=[(_tree(m.node_tree), m.node_tree.nodes.active.name if m.node_tree.nodes.active else None)
                       for m in mesh.materials if m],
                image=[original.is_dirty, original.has_data, original.filepath, pixels(original)])


def isolate(scene, obj, peer, original, path, layer, cancel=False):
    ctx = bpy.context
    before = snapshot(scene, obj, peer, original)
    check(not path.exists() and not path.is_symlink(), "occupied")
    copy = obj.copy()
    mesh = obj.data.copy()
    copy.data = mesh
    scene.collection.objects.link(copy)
    target = bpy.data.images.new("BakeCopy", *original.size, alpha=False)
    materials = []
    record = dict(copy=copy.session_uid, mesh=mesh.session_uid, target=target.session_uid, layer=layer)
    try:
        for index, slot in enumerate(obj.material_slots):
            mat = slot.material.copy()
            materials.append(mat)
            tree = mat.node_tree
            node = tree.nodes["Target"]
            node.image = target
            tree.nodes.active = node
            copy.material_slots[index].material = mat
            if copy.material_slots[index].link == "OBJECT":
                mesh.materials[index] = mat
        record["materials"] = [m.session_uid for m in materials]
        obj.select_set(False)
        copy.select_set(True)
        ctx.view_layer.objects.active = copy
        ctx.view_layer.update()
        plan = success(bt.plan_bake(object_uid=copy.session_uid, uv_layer=layer, output_dir=str(path.parent),
                                    filenames=[path.name], inspect_pixels=True))
        check(plan["ready"] and plan["mesh_user_count"] == 1 and plan["images"][0]["uid"] == target.session_uid
              and plan["images"][0]["pixels"]["status"] == "UNIFORM"
              and all(m["objects"] == 1 for m in plan["materials"]), plan["blockers"])
        check(copy.data != obj.data and original != target and
              all(m not in list(obj.data.materials) for m in materials), "copy identity")
        check(bpy.ops.object.bake.poll(), "bake poll")
        check(plan["bake_options"]["uv_layer"] == layer and plan["bake_options"]["type"] == "EMIT",
              "explicit bake settings")
        status = bpy.ops.object.bake(**plan["bake_options"])
        check(status == {"FINISHED"} and target.is_dirty, "bake result")
        check(mesh.uv_layers.active.name == "Swap" and mesh.uv_layers["Swap"].active_render, "active UV changed")
        record.update(status=sorted(status), before=plan["images"][0]["pixels"]["sha256"],
                      after=pixels(target), source=pixels(original))
        check(record["before"] != record["after"] and record["source"] == before["image"][-1], "pixels")
        if cancel:
            raise KeyboardInterrupt()
        check(not path.exists() and not path.is_symlink(), "late occupancy")
        target.save_render(str(path), scene=scene)
        record["sha256"] = digest(path)
    except KeyboardInterrupt:
        if not cancel:
            raise
        check(not path.exists(), "cancelled output")
        record["cancelled"] = True
    finally:
        copy.select_set(False)
        obj.select_set(True)
        ctx.view_layer.objects.active = obj
        check(copy.session_uid == record["copy"] and copy.data == mesh and copy.users == 1, "copy users")
        scene.collection.objects.unlink(copy)
        check(copy.users == 0, "copy references")
        bpy.data.objects.remove(copy, do_unlink=False)
        check(mesh.users == 0 and mesh.session_uid == record["mesh"], "mesh users")
        bpy.data.meshes.remove(mesh)
        for mat in materials:
            check(mat.users == 0 and mat not in list(obj.data.materials), "material users")
            bpy.data.materials.remove(mat)
        check(target.users == 0 and target.session_uid == record["target"], "image users")
        bpy.data.images.remove(target)
        ctx.view_layer.update()
        after = snapshot(scene, obj, peer, original)
        check(after == before, [k for k in before if before[k] != after[k]])
        record["restored"] = True
    return record


def probe(root, scene):
    obj, peer, original = setup(scene)
    base = snapshot(scene, obj, peer, original)
    plans = {}

    def plan(label, blocker=None, **opts):
        before = snapshot(scene, obj, peer, original)
        files = {p.name: digest(p) for p in root.iterdir() if p.is_file()}
        args = dict(object_uid=obj.session_uid, uv_layer="Atlas", inspect_pixels=True)
        data = success(bt.plan_bake(**dict(args, **opts)))
        check(before == snapshot(scene, obj, peer, original), "query changed state "+label)
        check(files == {p.name: digest(p) for p in root.iterdir()}, "query wrote files")
        if not blocker:
            check(data["ready"], (label, data["blockers"]))
        else:
            check(not data["ready"] and blocker in data["blockers"], (label, data["blockers"]))
        check(not data["in_place_allowed"], "original")
        plans[label] = data
        return data

    source = plan("source", output_dir=str(root))
    check(source["images"][0]["pixels"]["status"] == "VARIED" and source["images"][0]["dirty"]
          and source["mesh_user_count"] == 2 and all(m["objects"] == 2 for m in source["materials"]), "shared")
    plan("default", uv_layer=None, inspect_pixels=False)
    verify_cases(root, scene, obj, peer, original, plan)
    after = snapshot(scene, obj, peer, original)
    check(after == base, [key for key in base if after[key] != base[key]])
    runs = {}
    for name, layer in (("cancel", "Atlas"), ("atlas", "Atlas"), ("swap", "Swap"), ("repeat", "Atlas")):
        runs[name] = isolate(scene, obj, peer, original, root/(name+".png"), layer, name == "cancel")
    plan("occupied", "OUTPUT_OCCUPIED", output_dir=str(root), filenames=["atlas.png"])
    check(snapshot(scene, obj, peer, original) == base, "final baseline")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                before=base, plans=plans, runs=runs, restored=True)


def verify_cases(root, scene, obj, peer, original, plan):
    plan("missing_uv", "MISSING_UV", uv_layer="Missing")
    plan("no_folder", "UNSAFE_OUTPUT", output_dir=str(root/"absent"))
    plan("wrong_count", "OUTPUT_COUNT", output_dir=str(root), filenames=["a.png", "b.png"])
    plan("duplicate", "DUPLICATE_OUTPUT", output_dir=str(root), filenames=["a.png", "A.png"])
    plan("truncated", limit=1)
    peer.select_set(True)
    plan("selection", "ACTIVE_SELECTION")
    peer.select_set(False)
    scene.render.bake.use_selected_to_active = True
    plan("transfer", "UNSUPPORTED_SETTINGS")
    scene.render.bake.use_selected_to_active = False
    obj.hide_render = True
    plan("hidden", "NOT_RENDERABLE")
    obj.hide_render = False
    mesh = obj.data
    mesh.uv_layers.active_index = 0
    report = plan("different_layers", uv_layer=None)
    check(report["uv"]["active"] == "Atlas" and report["uv"]["target"] == "Swap", "render UV")
    mesh.uv_layers.active_index = 1
    uv = mesh.uv_layers["Atlas"].uv
    positions = [list(c.vector) for c in uv]
    uv[0].vector = (-.1, 0)
    plan("outside", "OUTSIDE_UV")
    for i in range(4):
        uv[i].vector = (0, 0)
    plan("collapsed", "DEGENERATE_UV")
    for c, old in zip(uv, positions):
        c.vector = old
    slot = obj.material_slots[1]
    mat = slot.material
    slot.material = None
    plan("empty_slot", "EMPTY_SLOT")
    slot.material = mat
    tree = mat.node_tree
    target = tree.nodes["Target"]
    shader = next(n for n in tree.nodes if n.type == "EMISSION")
    tree.nodes.active = shader
    plan("inactive_node", "NO_ACTIVE_IMAGE_NODE")
    tree.nodes.active = target
    target.select = False
    plan("unselected", "INACTIVE_TARGET")
    target.select = True
    link = tree.links.new(target.outputs["Color"], shader.inputs["Color"])
    plan("feedback", "TARGET_IN_SHADER")
    tree.links.remove(link)
    target.image = None
    plan("empty_target", "NO_TARGET_IMAGE")
    extra = bpy.data.images.new("Extra", 16, 16)
    try:
        target.image = extra
        split = plan("split", output_dir=str(root), filenames=["a.png", "b.png"])
        check(len(split["images"]) == 2, "independent targets")
        extra.filepath_raw = str(root/"gone.png")
        extra.source = "FILE"
        extra.buffers_free()
        check(not extra.has_data, "missing fixture")
        missing = plan("missing_file", "IMAGE_MISSING")
        check(not extra.has_data and "IMAGE_NOT_LOADED" in missing["blockers"], "lazy decode")
    finally:
        target.image = original
        check(extra.users == 0, "temporary image")
        bpy.data.images.remove(extra)
    path = root/"reference.png"
    with path.open("xb") as stream:
        stream.write(png((20, 70, 180)))
    loaded = bpy.data.images.load(str(path), check_existing=False)
    try:
        target.image = loaded
        check(loaded.pixels[2] > 0 and loaded.has_data, "loaded file")
        disk = plan("external")
        check(disk["images"][-1]["status"] == "EXISTS", "external reference")
        plan("source_collision", "OUTPUT_OCCUPIED", output_dir=str(root),
             filenames=["unused.png", path.name])
        loaded.pack()
        packed = plan("packed")
        check(packed["images"][-1]["packed"] and "PACKED_IMAGE" in packed["warnings"], "pack")
    finally:
        target.image = original
        check(loaded.users == 0 and path.read_bytes() == png((20, 70, 180)), "file preservation")
        bpy.data.images.remove(loaded)
    bpy.context.view_layer.update()


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools._material_state import _tree
    from tools.run_image_exchange_test import png
    from blender_phase_one import check, destination, digest, success
    root = destination(__file__)
    start = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Bake")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = start
    check(bpy.context.scene == start and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
