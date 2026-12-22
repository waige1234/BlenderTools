"""带外部纹理、形态键动画和两个骨架动作的独立工厂角色，仅供后台交换验证。"""

import bpy
import BlenderTools as bt

from blender_animation import add_curve
from blender_phase_one import check, success, snapshot
import exchange_fixture as fixture


def setup(path, scale):
    rig, mesh = fixture.setup()
    scene = bpy.context.scene
    scene.unit_settings.scale_length = scale
    scene.frame_end = 19
    anim = rig.animation_data
    anim.action_extrapolation = "NOTHING"
    first = anim.action
    for curve in first.layers[0].strips[0].channelbags[0].fcurves:
        curve.keyframe_points[1].co.x = 5
        curve.update()
    second = first.copy()
    second.name = "BT_Return"
    for curve in second.layers[0].strips[0].channelbags[0].fcurves:
        curve.keyframe_points[1].co.y *= -.5
        curve.update()
    track = anim.nla_tracks.new()
    track.name = "BT_Second"
    strip = track.strips.new("BT_Reverse", 11, second)
    strip.action_slot = second.slots[0]
    strip.extrapolation = "NOTHING"
    check(strip.frame_end == 19 and anim.use_nla, "unexpected NLA time")

    mesh.shape_key_add(name="Basis")
    key = mesh.shape_key_add(name="Rise", from_mix=False)
    key.data[2].co.z += .25
    key.data[5].co.x -= .125
    keys = mesh.data.shape_keys
    action = bpy.data.actions.new("BT_Morph")
    slot = action.slots.new(id_type="KEY", name=keys.name)
    bag = action.layers.new(name="Shape").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
    add_curve(bag, key.path_from_id("value"), 0,
              [(t, v, "LINEAR") for t, v in ((1, 0), (6, 1), (10, 0), (14, .5), (19, 0))], "CONSTANT")
    binding = keys.animation_data_create()
    binding.action, binding.action_slot = action, slot

    material = bpy.data.materials.new("BT_Surface")
    tree = material.node_tree
    if tree is None:
        material.use_nodes = True
        tree = material.node_tree
    shader, = [n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"]
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path), check_existing=False)
    tree.links.new(tex.outputs["Color"], shader.inputs["Base Color"])
    mesh.data.materials.append(material)
    bpy.context.view_layer.update()
    scene.frame_set(1)
    return rig, mesh, tex


def texture(mesh):
    rows = []
    for material in mesh.data.materials:
        if not material or not material.node_tree:
            continue
        tree = material.node_tree
        for node in tree.nodes:
            if node.type != "TEX_IMAGE" or not node.image:
                continue
            image = node.image
            pixels = [round(p, 6) for p in image.pixels[:]] if list(image.size) == [2, 2] else []
            rows.append(dict(material=material.name, image=image.name, size=list(image.size),
                             pixels=pixels, packed=bool(image.packed_file), space=image.colorspace_settings.name,
                             connections=[[link.to_node.type, link.to_socket.name] for link in node.outputs[0].links]))
    return rows


def measure(fmt, rig, mesh, *, times=None, all_bones=False, precision=False):
    if times is None:
        times = [1+i/2 for i in range(37)]
    state = fixture.read(rig, mesh, times, morph=True, all_bones=all_bones, precision=precision)
    return dict(snapshot=state, texture=texture(mesh), actions=[a.name for a in bpy.data.actions],
                rig_clips=success(bt.plan_animation_export(object_uid=rig.session_uid, format=fmt)),
                mesh_clips=success(bt.plan_animation_export(object_uid=mesh.session_uid, format=fmt)),
                materials=success(bt.material_dependencies(object_uid=mesh.session_uid, check_files=True)))


def motion_check(data):
    from math import dist
    rows = {r["frame"]: r for r in data["snapshot"]["samples"]}
    for t, f in ((1, 0), (5, 1), (9, 0), (10, 0), (11, 0), (15, -.5), (19, 0)):
        check(dist(rows[t]["root"], [p*f for p in fixture.PEAK]) < 2e-6, ("source root", t, rows[t]))
    check(rows[6]["shape"] == 1 and rows[14]["shape"] == .5, "source shape")


def stage(mode, fmt, path, variant, *, import_options=None, import_rate=(24, 1), readback=measure):
    from tools.run_dependency_test import manifest, parameters, identity, png
    from BlenderTools._keyframe_data import snapshot as action_state
    import blender_exchange as base

    base.bpy, base.check, base.snapshot = bpy, check, snapshot
    params = parameters(fmt, variant)
    scene = bpy.context.scene
    source = path.parent.parent / "BT_Color.png"
    if mode == "export":
        check(not any(path.parent.iterdir()) and not source.is_symlink(), "nonempty export")
        with source.open("xb") as stream:
            stream.write(png())
        image_id = identity(source)
        rig, mesh, tex = setup(source, params["scale"])
        def signature():
            return (base.signature(rig, mesh), [action_state(a) for a in bpy.data.actions],
                    tex.image.filepath, tex.image.is_dirty, scene.unit_settings.scale_length)
        before = signature()
        original = tex.image.filepath
        try:
            tex.image.filepath_raw = str(source.with_name("absent.png"))
            missing = success(bt.plan_export(**params["plan"], check_files=True, offset=2))
            check("MISSING_TEXTURE" in missing["blockers"] and not missing["items"], "missing image not detected")
        finally:
            tex.image.filepath_raw = original
        plan = success(bt.plan_export(**params["plan"], check_files=True))
        check(not plan["blockers"] and {"MULTIPLE_ACTIONS", "SHAPE_ANIMATION"} <= set(plan["warnings"]), plan)
        page = success(bt.plan_animation_export(object_uid=rig.session_uid, format=fmt, offset=1, limit=1))
        check(page["action_total"] == 2 and page["nla_total"] == 1 and len(page["items"]) == 1, page)
        check(before == signature(), "preflight changed source")
        data = measure(fmt, rig, mesh)
        motion_check(data)
        check(data["mesh_clips"]["shape"]["keys"] == 5 and data["materials"]["external"] == 1, "preflight")
        op = plan["profile"]["exporter"]["name"]
        options = plan["profile"]["options"]
        check(base.operator(op)(filepath=str(path), **options) == {"FINISHED"}, "export failed")
        files = manifest(path.parent, fmt)
        check(before == signature() and data == measure(fmt, rig, mesh), "source changed after export")
        check(image_id == identity(source), "original texture changed")
        return dict(**data, variant=variant, operator=op, options=options, preflight=plan,
                    missing=missing["blockers"], files=files, source=image_id, source_preserved=True)
    check(not source.exists() and not source.is_symlink(), "unexpected source")
    files = manifest(path.parent, fmt)
    initial = {o.session_uid for o in bpy.data.objects}
    readers = {"FBX": ("import_scene.fbx", dict(use_anim=True, use_image_search=False, anim_offset=0.)),
               "USD": ("wm.usd_import", dict(import_skeletons=True, import_materials=True, import_blendshapes=True,
                                              import_textures_mode="IMPORT_PACK", apply_unit_conversion_scale=True)),
               "GLTF": ("import_scene.gltf", dict(disable_bone_shape=True, import_pack_images=True)),
               "GLB": ("import_scene.gltf", dict(disable_bone_shape=True, import_pack_images=True))}
    op, options = readers[fmt]
    if import_options:
        options.update(import_options)
    scene.render.fps, scene.render.fps_base = import_rate
    check(base.operator(op)(filepath=str(path), **options) == {"FINISHED"}, "import failed")
    bpy.context.view_layer.update()
    objects = [o for o in bpy.data.objects if o.session_uid not in initial]
    check(all(not o.name.startswith(("Cube", "Camera", "Light")) for o in objects), "unselected object")
    rig, = [o for o in objects if o.type == "ARMATURE"]
    mesh, = [o for o in objects if o.type == "MESH"]
    return dict(**readback(fmt, rig, mesh), operator=op, options=options, variant=variant,
                objects=[[o.name, o.type] for o in objects], files=files)
