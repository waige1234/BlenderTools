"""只读核对 Cycles 自身网格 EMIT 烘焙的来源与独立图像目标。"""

from array import array
from hashlib import sha256
from itertools import chain
from math import isfinite

from . import _bake_output
from ._core import QueryError, check_time, checked
from ._materials import material_slots, material_users, paging
from ._plans import _validate_uid
from ._queries import _host, _invalid, _ref, _target, _uid, uv
from ._render import _render_members
from ._shader_graph import Graph
from ._shaders import _text
from ._textures import _metadata, texture_dependencies


def _uv(obj, requested, limit, blockers, warnings):
    mesh = obj.data
    if mesh.is_editmode:
        blockers.add("EDIT_MESH")
        return None
    layers = mesh.uv_layers
    active = layers.active.name if layers.active else None
    render = next((layer.name for layer in layers if layer.active_render), None)
    target = requested or render
    result = dict(active=active, render=render, requested=requested, target=target, count=len(layers),
                  layers=[layer.name for layer in layers][:limit], diagnostic=None)
    if not target or layers.get(target) is None:
        blockers.add("MISSING_UV")
        return result
    if target != active:
        warnings.add("UV_DIFFERS_ACTIVE")
    if target != render:
        warnings.add("UV_DIFFERS_RENDER")
    data = uv(uid=obj.session_uid, layer=target, source="ORIGINAL", limit=limit)()
    result["diagnostic"] = data
    for key, code in (("nonfinite_loops", "NONFINITE_UV"), ("zero_area_faces", "DEGENERATE_UV"),
                      ("outside_loops", "OUTSIDE_UV")):
        if data[key]["count"]:
            blockers.add(code)
    if data["mirrored_faces"]["count"]:
        warnings.add("MIRRORED_UV")
    return result


def pixel_budget(atlas):
    if atlas:
        from ._atlas_limits import MAX_PIXELS
        return [4 * MAX_PIXELS]
    return [4194304]


def _pixels(image, size, budget):
    count = len(image.pixels)
    if count > budget[0]:
        return dict(status="LIMIT")
    if not count or count != size[0]*size[1]*4:
        return dict(status="UNSUPPORTED")
    budget[0] -= count
    values = array("f", [0])*count
    image.pixels.foreach_get(values)
    first, last = values[:4], values[-4:]
    if not all(map(isfinite, last)):
        return dict(status="NONFINITE")
    uniform = first == last
    # 常见目标为大片同色的新图。等字节块直接复用已知的有限性，仍对全部像素计算摘要。
    tile = (last * min(16384, count//4)).tobytes()
    for start in range(0, count, 65536):
        check_time()
        part = values[start:start+65536]
        if part.tobytes() == tile[:len(part)*part.itemsize]:
            continue
        if not all(map(isfinite, part)):
            return dict(status="NONFINITE")
        if uniform and part != first*(len(part)//4):
            uniform = False
    return dict(status="UNIFORM" if uniform else "VARIED", first=list(first),
                sha256=sha256(values).hexdigest())


def _image(bpy, image, indices, inspect_pixels, budget, limit, blockers, warnings):
    data = _metadata(bpy, image, True)
    refs = texture_dependencies(image_uid=image.session_uid, limit=limit)()
    links = [dict(material=_ref_row(row["material"]), node=row["node"], path=row["path"],
                  connection=row["connection"]) for row in refs["items"]]
    data.update(slots=indices, type=image.type, references=links, reference_warnings=refs["warnings"], references_total=refs["total"], nodes=refs["nodes"],
                references_complete=refs["complete"], references_truncated=refs["truncated"],
                size=None, editable=image.is_editable, pixels=dict(status="NOT_REQUESTED"),
                original_policy="PRESERVE")
    if not refs["complete"]:
        warnings.add("REFERENCE_SCAN_INCOMPLETE")
    if len(indices) > 1:
        warnings.add("SAME_TARGET_MULTIPLE_SLOTS")
    if image.users > 1 or refs["total"] > 1:
        warnings.add("SHARED_IMAGE")
    if not image.is_editable or image.library or image.override_library:
        warnings.add("READ_ONLY_OR_LINKED_IMAGE")
    if data["dirty"]:
        warnings.add("UNSAVED_PIXELS")
    if data["packed"]:
        warnings.add("PACKED_IMAGE")
    # 此构建中连普通空白生成图的 RNA type 也是 UV_TEST。
    if (image.source not in ("FILE", "GENERATED") or image.type not in ("IMAGE", "UV_TEST")
            or image.use_multiview):
        blockers.add("UNSUPPORTED_IMAGE")
    elif data["has_data"]:
        data["size"] = list(image.size)
        if min(data["size"]) < 1:
            blockers.add("EMPTY_IMAGE")
        elif inspect_pixels:
            data["pixels"] = _pixels(image, data["size"], budget)
            if data["pixels"]["status"] not in ("UNIFORM", "VARIED"):
                warnings.add("PIXELS_NOT_VERIFIED")
    else:
        # image.size 及 pixels 会触发加载。未缓存时不猜测尺寸，也不尝试解码。
        blockers.add("IMAGE_NOT_LOADED")
        data["pixels"] = dict(status="NOT_LOADED")
    if data["missing"]:
        blockers.add("IMAGE_MISSING")
    elif data["external"] and data["status"] != "EXISTS":
        blockers.add("IMAGE_PATH_UNVERIFIED")
    if data["has_data"] or data["dirty"] or data["packed"] or data["status"] == "EXISTS":
        warnings.add("EXISTING_CONTENT")
    return data


def _ref_row(row):
    return {k: row[k] for k in ("uid", "name", "library_uid")}


def _material(mat, limit, warnings):
    users = material_users(material_uid=mat.session_uid, limit=limit)()
    if users["effective_objects"] > 1 or mat.users > 1:
        warnings.add("SHARED_MATERIAL")
    data = dict(material=_ref(mat), objects=users["effective_objects"], effective_slots=users["effective_slots"],
                overridden=users["overridden"], truncated=users["truncated"],
                references=[dict(object=_ref_row(r["object"]), slot=r["index"], effective=r["effective"],
                                 backing=r["backing"]) for r in users["items"]])
    return data


def _slot(slot, mat, blockers, warnings):
    reasons = set()
    tree = mat.node_tree if mat else None
    node = tree.nodes.active if tree else None
    image = None
    slot.update(node=node.name if node else None, type=node.type if node else None,
                selected=node.select if node else None, image_uid=None, connection=None)
    if not mat:
        reasons.add("EMPTY_SLOT")
    elif not tree:
        reasons.add("NO_NODE_TREE")
    elif not node or node.type != "TEX_IMAGE":
        reasons.add("NO_ACTIVE_IMAGE_NODE")
    elif not node.image:
        reasons.add("NO_TARGET_IMAGE")
    else:
        image = node.image
        slot["image_uid"] = image.session_uid
        if node.mute or not node.select:
            reasons.add("INACTIVE_TARGET")
        graph = Graph(tree, 8, "CYCLES")
        slot["connection"] = graph.status((), chain(node.inputs, node.outputs))
        if graph.warnings or graph.invalid or not graph.output:
            reasons.add("UNVERIFIED_SHADER")
        if slot["connection"] != "UNUSED":
            reasons.add("TARGET_IN_SHADER")
        if graph.output and not tree.nodes[graph.output].inputs["Surface"].is_linked:
            reasons.add("NO_SURFACE")
    if slot["faces"] == 0:
        warnings.add("UNUSED_SLOT")
    slot["blockers"] = sorted(reasons)
    blockers.update(reasons)
    return image


def _context(bpy, scene, layer, obj, blockers, warnings):
    selected = sorted(o.session_uid for o in checked(bpy.context.selected_objects))
    settings = scene.render.bake
    ctx = dict(mode=bpy.context.mode, layer=layer.name, active=_ref(layer.objects.active),
               selected_count=len(selected), selected=selected[:10], engine=scene.render.engine,
               background=bpy.app.background, device=scene.cycles.device if hasattr(scene, "cycles") else None,
               poll=bpy.ops.object.bake.poll(), target=settings.target, save_mode=settings.save_mode,
               clear=settings.use_clear, selected_to_active=settings.use_selected_to_active,
               scene_bake_type=getattr(getattr(scene, "cycles", None), "bake_type", None),
               margin=settings.margin, frame=scene.frame_current, subframe=scene.frame_subframe)
    if ctx["mode"] != "OBJECT" or not ctx["poll"]:
        blockers.add("BAKE_CONTEXT")
    if ctx["engine"] != "CYCLES" or ctx["device"] != "CPU":
        blockers.add("CPU_CYCLES_REQUIRED")
    if ctx["target"] != "IMAGE_TEXTURES" or ctx["save_mode"] != "INTERNAL" or ctx["selected_to_active"]:
        blockers.add("UNSUPPORTED_SETTINGS")
    if ctx["clear"]:
        warnings.add("CLEAR_ENABLED")
    if layer.objects.active != obj or selected != [obj.session_uid]:
        blockers.add("ACTIVE_SELECTION")
    if obj.hide_render or obj.session_uid not in _render_members(layer, "MESH"):
        blockers.add("NOT_RENDERABLE")
    if any(m.show_render for m in checked(obj.modifiers)):
        blockers.add("RENDER_MODIFIERS")
    if bpy.app.is_job_running("OBJECT_BAKE") or bpy.app.is_job_running("RENDER"):
        blockers.add("BUSY")
    return ctx


def plan_bake(*, object_uid, uv_layer=None, output_dir=None, filenames=None, inspect_pixels=False, limit=5):
    """只读预检 CPU Cycles、单网格自身 EMIT、根层活动图像纹理和独立新图。ready 仅适用于隔离副本。

    uv_layer 默认渲染 UV。检查所有原始材质槽，最多 32 个。limit 限制每组引用和 UV 证据。
    inspect_pixels 只核对已载入的常规图像，整次最多 4194304 个浮点分量。原图始终保护。
    可传已有绝对 output_dir，按槽顺序为每个不同目标给一个新 PNG 名。只查权限与占用，不预留。
    不切换模式、不加载或保存图像、不调用烘焙。未检测 UV 重叠。不能传给 model。
    """
    _validate_uid("object_uid", object_uid)
    paging(0, limit)
    if uv_layer is not None:
        _text("uv_layer", uv_layer)
    if type(inspect_pixels) is not bool:
        _invalid("inspect_pixels", "需要布尔值")
    filenames = _bake_output.options(output_dir, filenames)

    def read(*, atlas=False):
        bpy, scene, layer = _host()
        obj = _target(scene, layer, None, object_uid)
        blockers, warnings = set(), set()
        if len(obj.material_slots) > 32:
            raise QueryError("BAKE_LIMIT", "单次最多检查 32 个材质槽")
        context = _context(bpy, scene, layer, obj, blockers, warnings)
        target = _uv(obj, uv_layer, limit, blockers, warnings)
        slots = material_slots(object_uid=object_uid, limit=32)()
        if not obj.data.is_editmode and len(obj.data.polygons) == 0:
            blockers.add("NO_FACES")
        if not slots["total"] or slots["faces_without_slot"]:
            blockers.add("UNASSIGNED_MATERIAL")
        mesh_users = [_ref(o) for o in checked(bpy.data.objects) if o.data == obj.data]
        if obj.data.users > 1:
            warnings.add("SHARED_MESH")
        materials, images, indices = {}, {}, {}
        for row in checked(slots["items"]):
            mat = obj.material_slots[row["index"]].material
            if mat and _uid(mat) not in materials:
                materials[_uid(mat)] = _material(mat, limit, warnings)
            image = _slot(row, mat, blockers, warnings)
            if image:
                images[image.session_uid] = image
                indices.setdefault(image.session_uid, []).append(row["index"])
        if not images:
            blockers.add("NO_BAKE_TARGET")
        budget = pixel_budget(atlas)
        targets = [_image(bpy, image, indices[uid], inspect_pixels, budget, limit, blockers, warnings)
                   for uid, image in checked(images.items())]
        output = _bake_output.inspect(output_dir, filenames, list(images), blockers)
        return dict(ready=not blockers, blockers=sorted(blockers), warnings=sorted(warnings),
                    bake_options=dict(type="EMIT", target="IMAGE_TEXTURES", save_mode="INTERNAL",
                                      use_selected_to_active=False, use_clear=True, margin=0,
                                      uv_layer=target["target"] if target else None),
                    scope="ISOLATED_COPY", bake_type="EMIT", in_place_allowed=False, uv_overlap_checked=False,
                    scene=_ref(scene), context=context, uv=target, slots=slots, materials=list(materials.values()),
                    mesh_users=mesh_users[:limit], mesh_user_count=len(mesh_users), images=targets, output=output)
    return read
