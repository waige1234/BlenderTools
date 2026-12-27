"""只由 blender_exchange 在独立工厂进程中运行。"""

import hashlib

import bpy
import BlenderTools as bt
from blender_phase_one import check, snapshot, success
import blender_exchange as base
import exchange_fixture as fixture
from tools.run_image_exchange_test import COLORS, identity, manifest, png


def attach(mesh, name, image):
    mat = bpy.data.materials.new("BT_"+name)
    tree = mat.node_tree
    if tree is None:
        mat.use_nodes = True
        tree = mat.node_tree
    mesh.data.materials.append(mat)
    shader, = [n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"]
    target = shader.inputs["Base Color"]
    if name == "Group":
        group = bpy.data.node_groups.new("BT_Filter", "ShaderNodeTree")
        group.interface.new_socket(name="Tint", in_out="OUTPUT", socket_type="NodeSocketColor")
        node = tree.nodes.new("ShaderNodeGroup")
        node.node_tree = group
        tree.links.new(node.outputs[0], target)
        output = group.nodes.new("NodeGroupOutput")
        invert = group.nodes.new("ShaderNodeInvert")
        group.links.new(invert.outputs["Color"], output.inputs["Tint"])
        rough = tree.nodes.new("ShaderNodeTexImage")
        rough.image = bpy.data.images["Rough.png"]
        rough.image.colorspace_settings.name = "Non-Color"
        tree.links.new(rough.outputs["Color"], shader.inputs["Roughness"])
        tree, target = group, invert.inputs["Color"]
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tree.links.new(tex.outputs["Color"], target)


def setup(root):
    rig, mesh = fixture.setup()
    sources, images = {}, {}
    for name, rgb in COLORS.items():
        path = root/(name+".png")
        with path.open("xb") as f:
            f.write(png(rgb))
        sources[name] = identity(path)
        if name != "Tiles.1011":
            images[name] = bpy.data.images.load(str(path), check_existing=False)
    packed = images["Packed"]
    packed.pack()
    path = root/"Packed.png"
    check(bytes(packed.packed_file.data) == png(COLORS["Packed"]) and
          identity(path) == sources["Packed"], "packed bytes")
    path.unlink()
    tiled = images["Tiles.1001"]
    tiled.source = "TILED"
    tiled.filepath = str(root/"Tiles.<UDIM>.png")
    if 1011 not in {t.number for t in tiled.tiles}:
        tiled.tiles.new(1011)
    tiled.reload()
    for name, key in zip(("External", "Packed", "Group", "Tiles"),
                         ("External", "Packed", "Inner", "Tiles.1001"), strict=True):
        attach(mesh, name, images[key])
    for i, poly in enumerate(mesh.data.polygons):
        poly.material_index = i
    # 最后一面跨过 V=1，两个图块都有非零覆盖面积。
    layer = mesh.data.uv_layers.active
    for idx, uv in zip(mesh.data.polygons[3].loop_indices, ((.3, .75), (.8, 1.25), (.1, 1.25)), strict=True):
        layer.uv[idx].vector = uv
    mesh.data.update()
    bpy.context.view_layer.update()
    return rig, mesh, tiled, sources


def observe(mesh):
    data = success(bt.material_dependencies(object_uid=mesh.session_uid, check_files=True))
    images = {i.session_uid: i for i in bpy.data.images}
    rows = []
    for row in data["items"]:
        info = row["image"]
        if info is None:
            continue
        img = images[info["uid"]]
        rgb = None
        if img.source == "FILE" and list(img.size) == [2, 2]:
            values = list(img.pixels[:])
            rgb = [round(v, 5) for v in values[:3]]
            check(all(values[i:i+4] == values[:4] for i in (4, 8, 12)), "unexpected pixel variation")
        rows.append(dict(material=row["material"]["name"], file=info["file"], status=info["status"],
                         space=info["color_space"], rgb=rgb, connection=row["connection"],
                         targets=[t["input"] for t in row["targets"]], tiles=info["tiles"],
                         packed_hashes={p.tile_number: hashlib.sha256(p.packed_file.data).hexdigest()
                                        for p in img.packed_files}))
    layer = mesh.data.uv_layers.active
    faces = sorted([mesh.material_slots[p.material_index].name,
                    sorted([[round(v, 5) for v in layer.uv[i].vector] for i in p.loop_indices])]
                   for p in mesh.data.polygons)
    return dict(rows=rows, faces=faces, warnings=data["warnings"], blockers=data["blockers"])


def stage(mode, fmt, path):
    base.bpy, base.check, base.snapshot = bpy, check, snapshot
    root = path.parent.parent
    if mode == "export":
        check(not any(path.parent.iterdir()), "expected new directory")
        rig, mesh, tiled, sources = setup(root)
        before = base.signature(rig, mesh)
        observed = observe(mesh)
        original = tiled.filepath
        try:
            tiled.filepath_raw = str(root/"Absent.<UDIM>.png")
            missing = success(bt.plan_export(format=fmt, check_files=True, offset=2))
            check("MISSING_TEXTURE" in missing["blockers"] and not missing["items"]
                  and missing["dependency_counts"]["missing_tiles"] == 2, "missing tiles")
        finally:
            tiled.filepath_raw = original
        plan = success(bt.plan_export(format=fmt, root_bone="Root", check_files=True))
        check(not plan["blockers"] and before == base.signature(rig, mesh), "source preflight")
        expected = {"CHECK_TEXTURE_PATH", "CHECK_TILE_TRANSFER"}
        if fmt == "FBX":
            expected.update({"FBX_PACKED_COPY_RISK", "FBX_TILE_COPY_RISK"})
        if fmt in ("GLTF", "GLB"):
            expected.add("GLTF_TILE_UV_RISK")
        check(expected <= set(plan["warnings"]) and plan["dependency_counts"]["tile_total"] == 2, plan)
        op = plan["profile"]["exporter"]["name"]
        options = plan["profile"]["options"]
        check(base.operator(op)(filepath=str(path), **options) == {"FINISHED"}, "export")
        check(before == base.signature(rig, mesh) and observed == observe(mesh), "export changed source")
        tiled.pack()
        sample = success(bt.material_dependencies(object_uid=mesh.session_uid, check_files=True,
                                                  tile_offset=1, tile_limit=1))
        tiles, = [r["image"] for r in sample["items"] if r["image"]["source"] == "TILED"]
        check(tiles["packed"] and tiles["tiles"]["items"][0]["number"] == 1011, tiles)
        check({p.tile_number: hashlib.sha256(p.packed_file.data).hexdigest() for p in tiled.packed_files}
              == {n: sources[f"Tiles.{n}"]["sha256"] for n in (1001, 1011)}, "tile identity")
        return dict(files=manifest(path.parent, fmt), observed=observed, sources=sources, operator=op,
                    warnings=plan["warnings"], counts=missing["dependency_counts"],
                    options=options, missing=missing["blockers"], source_preserved=True, packed_probe=tiles)
    check(all(not (root/(name+".png")).exists() for name in COLORS), "source remains")
    files = manifest(path.parent, fmt)
    initial = {o.session_uid for o in bpy.data.objects}
    op, options = {"FBX": ("import_scene.fbx", dict(use_image_search=False, anim_offset=0.)),
                   "USD": ("wm.usd_import", dict(import_materials=True, import_textures_mode="IMPORT_PACK"))
                   }.get(fmt, ("import_scene.gltf", dict(import_pack_images=True, disable_bone_shape=True)))
    check(base.operator(op)(filepath=str(path), **options) == {"FINISHED"}, "import")
    bpy.context.view_layer.update()
    meshes = [o for o in bpy.data.objects if o.session_uid not in initial and o.type == "MESH"]
    check(len(meshes) == 1, [o.name for o in meshes])
    return dict(files=files, observed=observe(meshes[0]), operator=op, options=options)
