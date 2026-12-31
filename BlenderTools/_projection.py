"""只在独立后台临时场景中，对指定静态网格做几何投射。"""

from math import isfinite

from . import _bake_copy as copies, _bake_state as state, _projection_geometry as geometry
from ._core import QueryError, checked
from ._materials import resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _ref, _uid


def request(uid, kind, sources, extrusion, distance, geometry_source="ORIGINAL", *, normal_y=None, ao_samples=None):
    if geometry_source not in ("ORIGINAL", "EVALUATED") or (kind == "EMIT" and geometry_source != "ORIGINAL"):
        _invalid("geometry_source", "仅 NORMAL 和 AO 支持 EVALUATED，默认 ORIGINAL")
    if kind not in ("EMIT", "NORMAL", "AO"):
        _invalid("bake_type", "支持 EMIT、NORMAL 或 AO")
    if normal_y is not None and (kind != "NORMAL" or type(normal_y) is not str
                                 or normal_y not in ("POS_Y", "NEG_Y")):
        _invalid("normal_y", "仅 NORMAL 支持 POS_Y 或 NEG_Y")
    if ao_samples is not None and (kind != "AO" or type(ao_samples) is not int or not 1 <= ao_samples <= 4096):
        _invalid("ao_samples", "仅 AO 支持 1 至 4096 的整数采样数")
    for key, value in (("cage_extrusion", extrusion), ("max_ray_distance", distance)):
        if type(value) not in (float, int) or not 0 <= value <= 1e6 or not isfinite(value):
            _invalid(key, "需要 [0, 1000000] 范围内的 BU 值")
    if kind == "EMIT":
        if sources is not None or extrusion or distance:
            _invalid("source_uids", "自身 EMIT 不接受投射参数")
        return {}
    if type(sources) not in (tuple, list) or not 1 <= len(sources) <= 32:
        _invalid("source_uids", "投射需要 1 至 32 个高模 UID")
    for source in sources:
        _validate_uid("source_uids", source)
    if uid in sources or len(set(sources)) != len(sources):
        _invalid("source_uids", "高模之间及与低模不能重复")
    args = dict(bake_type=kind, source_uids=sorted(sources),
                cage_extrusion=float(extrusion), max_ray_distance=float(distance))
    if geometry_source == "EVALUATED":
        args["geometry_source"] = geometry_source
    if normal_y is not None:
        args["normal_y"] = normal_y
    if ao_samples is not None:
        args["ao_samples"] = ao_samples
    return args


def controls(args):
    """把通道和显式选项绑定进签名，区分随源采样和固定采样。"""
    return {key: args[key] for key in ("bake_type", "normal_y", "ao_samples") if key in args}


def describe(info, args, blockers):
    bpy, scene, _ = _host()
    if info["context"]["target"] == "IMAGE_TEXTURES" and info["context"]["save_mode"] == "INTERNAL":
        # 原现场的 selected_to_active 只影响自身 EMIT。投射在新场景显式覆盖此选项。
        blockers.discard("UNSUPPORTED_SETTINGS")
    if args["interactive"] or not bpy.app.background:
        blockers.add("BACKGROUND_PROJECTION_REQUIRED")
    sources = []
    if args.get("geometry_source") == "EVALUATED":
        blockers.discard("RENDER_MODIFIERS")
    for uid in checked(args["source_uids"]):
        try:
            obj = resolve(scene.objects, uid, "OBJECT")
        except QueryError as exc:
            if exc.code != "NOT_FOUND":
                raise
            blockers.add("SOURCE_NOT_FOUND")
            continue
        if obj.type != "MESH":
            blockers.add("SOURCE_NOT_MESH")
            continue
        sources.append(dict(_ref(obj), data_uid=_uid(obj.data), faces=len(obj.data.polygons)))
    kind = args["bake_type"]
    options = info["bake_options"]
    options.update(type=kind, use_selected_to_active=True, use_cage=False,
                   cage_extrusion=args["cage_extrusion"], max_ray_distance=args["max_ray_distance"])
    if kind == "NORMAL":
        options.update(normal_space="TANGENT", normal_r="POS_X", normal_g=args.get("normal_y", "POS_Y"),
                       normal_b="POS_Z")
    samples = args.get("ao_samples", getattr(getattr(scene, "cycles", None), "samples", None))
    info.update(bake_type=kind, projection=dict(
        sources=sources, geometry_only=True, isolated_scene=True, color_space="Non-Color",
        ray_hits_verified=False, samples=samples))
    if kind == "NORMAL":
        info["projection"]["normal_y"] = options["normal_g"]
    else:
        info["projection"]["ao_samples"] = samples
    if args.get("geometry_source") == "EVALUATED":
        info["projection"].update(geometry_source="EVALUATED", evaluation="VIEWPORT", evaluated=[],
                                  render_equivalence_verified=False)
        geometry.check_inputs(scene, args, blockers)


def _static(obj, *, evaluated=False):
    state._require(obj.type == "MESH" and obj.data.polygons and (evaluated or not obj.modifiers) and not obj.parent
                   and not obj.constraints and not obj.animation_data and not obj.data.animation_data
                   and not obj.data.shape_keys and not obj.data.is_editmode and obj.instance_type == "NONE"
                   and not obj.rigid_body and not obj.rigid_body_constraint
                   and obj.matrix_world.to_3x3().determinant() > 0, "STATIC_PROJECTION_REQUIRED")
    state.materials.local(obj)
    state.materials.local(obj.data)
    # 通道已修改但依赖图尚未刷新时，不使用滞后的世界矩阵投射。
    world, basis = obj.matrix_world, obj.matrix_basis
    state._require(all(abs(a-b) <= 1e-6 * max(1., abs(a), abs(b))
                       for u, v in zip(world, basis) for a, b in zip(u, v)),
                   "PROJECTION_TRANSFORM_PENDING")
    return state._object(obj), [list(v) for v in basis], geometry.normals(obj.data)


def signature(uid, sources, uv=None, report=None, *, atlas=False, controls=None):
    if not sources:
        return state.source(uid, atlas=True) if atlas else state.source(uid)
    bpy, scene, layer = _host()
    original_y = scene.render.bake.normal_g if controls and controls["bake_type"] == "NORMAL" else None
    if uv is not None:
        target = state.source(uid, evaluated=True, atlas=atlas)
        objects = [resolve(scene.objects, i, "OBJECT") for i in checked([uid, *sources])]
        original = [_static(obj, evaluated=True) for obj in checked(objects)]
        measured = geometry.inspect(bpy, scene, layer, objects, uv, report)
        return digest((target, original, measured, controls, original_y))
    target = state.source(uid, atlas=atlas)
    original = [_static(resolve(scene.objects, i, "OBJECT")) for i in checked([uid, *sources])]
    return digest((target, original, controls, original_y))


def recheck(record):
    return signature(record["uid"], record.get("sources"), record.get("projection_uv"),
                     atlas=bool(record.get("atlas_member")), controls=record.get("controls"))


def scene_for(record, bpy):
    scene, = copies._blocks(record, bpy, "scenes")
    return scene


def _guard(record):
    bpy, _, _ = _host()
    scene = scene_for(record, bpy)
    layer = scene.view_layers[0]
    objects = copies._blocks(record, bpy, "objects")
    meshes = copies._blocks(record, bpy, "meshes")
    images = copies.targets(record, bpy)
    mats = copies._blocks(record, bpy, "materials")
    state._require(len(scene.objects) == len(objects) == len(meshes)
                   and not scene.collection.children and len(scene.view_layers) == 1
                   and layer.objects.active == objects[0] and all(
                       scene.collection.objects.get(obj.name) == obj and obj.data == mesh
                       and obj.users == 1 and mesh.users == 1 and obj.select_get(view_layer=layer)
                       for obj, mesh in zip(objects, meshes)), "CHANGE_MISMATCH")
    fmt = scene.render.image_settings
    return digest((recheck(record), state.selection(),
                   fmt.file_format, fmt.color_mode, fmt.color_depth, scene.cycles.use_denoising,
                   scene.view_settings.exposure, scene.view_settings.gamma,
                   scene.name, scene.users, scene.render.engine, scene.cycles.samples, scene.cycles.device,
                   scene.render.bake.normal_g, scene.cycles.use_adaptive_sampling, scene.cycles.seed,
                   scene.view_settings.view_transform, scene.render.dither_intensity,
                   [_static(o) for o in objects], [state._material(m) for m in mats],
                   [(im.name, im.users, im.filepath, im.colorspace_settings.name,
                     im.source, list(im.size)) for im in images]))


def configure(scene, original, record):
    params = record.get("controls") or {}
    samples = params.get("ao_samples", original.cycles.samples)
    scene.cycles.samples = samples
    if "ao_samples" in params:
        scene.cycles.use_adaptive_sampling = False
        state._require(not scene.cycles.use_adaptive_sampling, "CHANGE_MISMATCH")
    state._require(scene.cycles.samples == samples, "CHANGE_MISMATCH")
    if params.get("bake_type") == "NORMAL":
        direction = params.get("normal_y", "POS_Y")
        scene.render.bake.normal_g = direction
        state._require(scene.render.bake.normal_g == direction, "CHANGE_MISMATCH")
        record["applied"] = dict(normal_y=direction)
    elif params.get("bake_type") == "AO":
        record["applied"] = dict(ao_samples=samples)


def create(record, plan):
    bpy, original, _ = _host()
    record["owned"]["scenes"] = []
    scene = copies._own(record, "scenes", bpy.data.scenes.new("BT_Projection"))
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_denoising = False
    configure(scene, original, record)
    scene.view_settings.view_transform = "Raw"
    scene.render.dither_intensity = 0
    fmt = scene.render.image_settings
    fmt.file_format, fmt.color_mode, fmt.color_depth = "PNG", "RGB", "8"
    images = {}
    for row in checked(plan["report"]["images"]):
        image = copies._own(record, "images", bpy.data.images.new(
            "BT_Data", *row["size"], alpha=bool(record.get("atlas_member"))))
        image.colorspace_settings.name = "Non-Color"
        images[row["uid"]] = image

    objects = []
    for index, uid in enumerate(checked([record["uid"], *record["sources"]])):
        obj = resolve(original.objects, uid, "OBJECT")
        if record.get("projection_uv") is not None:
            expected = plan["report"]["projection"]["evaluated"][index]
            mesh = geometry.freeze(record, bpy, obj, expected)
        else:
            mesh = copies._own(record, "meshes", obj.data.copy())
        if uid == record["uid"]:
            for slot in checked(plan["report"]["slots"]["items"]):
                if record.get("atlas_member") and not record["sources"]:
                    original_mat = obj.material_slots[slot["index"]].material
                    mat = copies._own(record, "materials", original_mat.copy())
                    tree = mat.node_tree
                    state._require(mat != original_mat and tree != original_mat.node_tree, "CHANGE_MISMATCH")
                    node = tree.nodes[slot["node"]]
                else:
                    mat = copies._own(record, "materials", bpy.data.materials.new("BT_Projection"))
                    tree = mat.node_tree
                    node = tree.nodes.new("ShaderNodeTexImage")
                node.image = images[slot["image_uid"]]
                tree.nodes.active = node
                mesh.materials[slot["index"]] = mat
        else:
            mesh.materials.clear()
        temp = copies._own(record, "objects", bpy.data.objects.new("BT_Projection", mesh))
        scene.collection.objects.link(temp)
        temp.matrix_world = obj.matrix_world
        objects.append(temp)
    layer = scene.view_layers[0]
    layer.update()
    for obj in objects:
        obj.select_set(True, view_layer=layer)
    layer.objects.active = objects[0]
    layer.update()
    record["expected"] = _guard(record)
    state._require(state.selection() == record["selection"]
                   and recheck(record) == record["source"], "SOURCE_CHANGED")
    return _uid(objects[0])


def verify(record):
    state._require(record["expected"] == _guard(record), "CHANGE_MISMATCH")


def restore(record):
    bpy, _, _ = _host()
    try:
        state._require(not bpy.app.is_job_running("OBJECT_BAKE") and not bpy.app.is_job_running("RENDER"))
        if "expected" in record:
            verify(record)
        scenes = copies._blocks(record, bpy, "scenes")
        objects = copies._blocks(record, bpy, "objects")
        meshes = copies._blocks(record, bpy, "meshes")
        mats = copies._blocks(record, bpy, "materials")
        images = copies.targets(record, bpy)
    except (Exception, KeyboardInterrupt) as exc:
        raise QueryError("RESTORE_CONFLICT", "投射来源或临时现场改变，保留副本待核对",
                         restored=False, recovery_started=False) from exc
    try:
        for scene in scenes:
            for obj in objects:
                if scene.collection.objects.get(obj.name) == obj:
                    scene.collection.objects.unlink(obj)
            bpy.data.scenes.remove(scene)
        for collection, blocks in ((bpy.data.objects, objects), (bpy.data.meshes, meshes),
                                   (bpy.data.materials, mats), (bpy.data.images, images)):
            for block in blocks:
                state._require(block.users == 0)
                collection.remove(block, do_unlink=False)
        state._require(state.selection() == record["selection"]
                       and recheck(record) == record["source"])
    except (Exception, KeyboardInterrupt) as exc:
        raise QueryError("RESTORE_FAILED", "已开始清场，无法确认投射恢复状态",
                         restored=False, recovery_started=True) from exc


def invoke(record, bpy, options, operator):
    scene = scene_for(record, bpy)
    layer = scene.view_layers[0]
    selected = copies._blocks(record, bpy, "objects")
    active = selected[0]
    with bpy.context.temp_override(scene=scene, view_layer=layer, active_object=active, object=active,
                                   selected_objects=selected, selected_editable_objects=selected):
        state._require(bpy.context.scene == scene and bpy.context.active_object == active
                       and list(bpy.context.selected_objects) == selected
                       and bpy.ops.object.bake.poll() and not bpy.app.is_job_running("OBJECT_BAKE"),
                       "BAKE_CONTEXT")
        return operator(bpy, options, False)
