"""导出范围和动画采样的只读报告。绝不派发格式写入，也不改变当前选区、时间与模式。"""

from collections import Counter

from ._animation import owner_info
from ._bindings import armature_modifiers, target_status
from ._core import checked
from ._exchange_formats import SCOPES, inspect_format, on_grid, profile, sampling
from ._fcurves import _curves
from ._plans import _validate_uid, digest
from ._queries import _host, _identity, _invalid, _ordered, _ref, _text, _uid
from ._retarget_values import axes


def _animation(scene, obj, owner, kind, grid, root, warnings):
    info = owner_info(scene, obj, owner, kind)
    ad = owner.animation_data
    slot = info["slot"]
    row = {k: info[k] for k in ("owner_kind", "action", "slot", "slot_status", "use_nla")}
    row.update(tracks=len(ad.nla_tracks), drivers=len(ad.drivers), curves=0, keys=0, root_keys=0,
               outside=0, off_grid=0, fractional=0, key_range=None, examples=[])
    if row["tracks"] or row["drivers"] or info["use_tweak_mode"]:
        warnings.add("EVALUATED_ANIMATION")
    if ad.action and not slot:
        warnings.add("UNASSIGNED_SLOT")
    if not ad.action or not slot:
        return row
    if ad.action.users > 1 or len(ad.action.slots) > 1:
        warnings.add("SHARED_ACTION_OR_SLOTS")
    prefix = obj.pose.bones[root].path_from_id() + "." if root and kind == "OBJECT" else None
    first = last = None
    for _, curve in _curves(ad.action, slot["handle"], None, None):
        row["curves"] += 1
        if curve.mute or curve.modifiers or curve.sampled_points or (curve.group and curve.group.mute):
            warnings.add("EVALUATED_ANIMATION")
        for key in checked(curve.keyframe_points):
            frame = key.co.x
            row["keys"] += 1
            if prefix and curve.data_path.startswith(prefix):
                row["root_keys"] += 1
            first = frame if first is None else min(first, frame)
            last = frame if last is None else max(last, frame)
            if not frame.is_integer():
                row["fractional"] += 1
            if grid["count"]:
                if frame < grid["start"] or frame > grid["end"]:
                    row["outside"] += 1
                elif not on_grid(frame, grid):
                    row["off_grid"] += 1
                    if len(row["examples"]) < 5 and frame not in row["examples"]:
                        row["examples"].append(frame)
    if first is not None:
        row["key_range"] = [first, last]
    if row["off_grid"]:
        warnings.add("KEYS_OFF_GRID")
    if row["outside"]:
        warnings.add("KEYS_OUTSIDE_RANGE")
    if not grid["count"] and row["curves"]:
        warnings.add("ANIMATION_DISABLED")
    return row


def _materials(obj, warnings):
    materials = {m.material for m in checked(obj.material_slots) if m.material}
    todo = [m.node_tree for m in materials if m.node_tree]
    seen, images = set(), set()
    while todo:
        tree = todo.pop()
        if tree in seen:
            continue
        seen.add(tree)
        for node in checked(tree.nodes):
            if node.type == "GROUP" and node.node_tree:
                todo.append(node.node_tree)
            image = getattr(node, "image", None)
            if image is not None:
                images.add(image)
    external = _ordered(im for im in images if im.source != "GENERATED" and not im.packed_file)
    if external:
        warnings.add("EXTERNAL_IMAGES")
    if materials:
        warnings.add("CHECK_MATERIALS")
    return dict(total=len(materials), images=len(images), external=len(external),
                examples=[_ref(im) for im in external[:5]])


def _describe(obj, scene, layer, ids, grid, root_bone):
    reasons, warnings = set(), set()
    out = dict(_identity(obj), type=obj.type, parent=_ref(obj.parent), selected=obj.select_get(view_layer=layer),
               visible=obj.visible_get(view_layer=layer), hide_render=obj.hide_render, animation=[])
    if obj.parent and _uid(obj.parent) not in ids:
        reasons.add("PARENT_OUTSIDE_SCOPE")
    if not out["visible"] or obj.hide_render:
        warnings.add("VISIBILITY")
    if out["library_uid"] or out["data_library_uid"]:
        warnings.add("LINKED_DATA")
    if obj.data and obj.data.users > 1:
        warnings.add("SHARED_DATA")
    if obj.instance_type != "NONE":
        reasons.add("INSTANCE_SCOPE")
    if obj.constraints:
        warnings.add("CONSTRAINTS")
    world = [list(r) for r in obj.matrix_world]
    scale, _, problem = axes(world)
    out.update(world_scale=scale, transform_issue=problem)
    if problem:
        warnings.add(problem)
    elif abs(scale-1) > 1e-6:
        warnings.add("OBJECT_SCALE")
    root = None
    keys = getattr(obj.data, "shape_keys", None)
    if obj.type == "ARMATURE":
        roots = sorted(b.name for b in checked(obj.data.bones) if not b.parent)
        root = root_bone if root_bone in roots else roots[0] if len(roots) == 1 and not root_bone else None
        if root is None:
            reasons.add("ROOT_BONE")
        if len(roots) > 1:
            warnings.add("MULTIPLE_ROOTS")
        if obj.data.pose_position != "POSE" and grid["count"]:
            reasons.add("REST_DISPLAY")
        out.update(bones=len(obj.data.bones), root_bone=root, root_total=len(roots), roots=roots[:10])
        if any(p.constraints for p in checked(obj.pose.bones)):
            warnings.add("CONSTRAINTS")
    elif obj.type == "MESH":
        rigs = []
        for _, modifier in armature_modifiers(obj):
            target = modifier.object
            status = target_status(target)
            rigs.append(dict(target=_ref(target), status=status, viewport=modifier.show_viewport,
                             render=modifier.show_render))
            if status != "OK":
                reasons.add("INVALID_ARMATURE")
            elif _uid(target) not in ids:
                reasons.add("ARMATURE_OUTSIDE_SCOPE")
            if not modifier.show_viewport or not modifier.show_render:
                warnings.add("MODIFIER_VISIBILITY")
        if len(obj.modifiers) != len(rigs) or len(rigs) > 1:
            warnings.add("CHECK_EVALUATED_MESH")
        if keys:
            warnings.add("CHECK_SHAPE_KEYS")
        out.update(vertices=len(obj.data.vertices), polygons=len(obj.data.polygons), uv_layers=len(obj.data.uv_layers),
                   shape_keys=len(keys.key_blocks) if keys else 0, materials=_materials(obj, warnings),
                   armature_total=len(rigs), armatures=rigs[:5])
    elif obj.type != "EMPTY":
        warnings.add("CHECK_OBJECT_TYPE")
    for owner, kind in ((obj, "OBJECT"), (obj.data, "DATA"), (keys, "SHAPE_KEYS")):
        if owner is not None and getattr(owner, "animation_data", None):
            out["animation"].append(_animation(scene, obj, owner, kind, grid, root, warnings))
    out.update(blockers=sorted(reasons), warnings=sorted(warnings))
    return out


def _scope(scene, layer, scope, root_uid, blockers):
    layer_ids = {_uid(o) for o in checked(layer.objects)}
    selected = {_uid(o) for o in checked(layer.objects) if o.select_get(view_layer=layer)}
    ids = set(selected) if scope == "SELECTED" else set(layer_ids)
    if scope == "HIERARCHY":
        children = {}
        for obj in checked(scene.objects):
            children.setdefault(_uid(obj.parent), []).append(obj.session_uid)
        ids = set()
        todo = [root_uid] if root_uid in layer_ids else []
        if not todo:
            blockers.add("ROOT_NOT_IN_VIEW_LAYER")
        while todo:
            uid = todo.pop()
            if uid in ids:
                continue
            ids.add(uid)
            todo.extend(children.get(uid, ()))
        if ids-layer_ids:
            blockers.add("EXCLUDED_DESCENDANT")
            ids &= layer_ids
    if not ids:
        blockers.add("EMPTY_SCOPE")
    if ids != selected:
        blockers.add("SELECTION_MISMATCH")
    return ids, selected


def plan_export(*, format, scope="SELECTED", root_uid=None, root_bone=None, animation=True,
                start=None, end=None, sample_step=1, axis_forward=None, axis_up=None, offset=0, limit=10):
    """只读导出预检，支持 FBX、GLTF、GLB、USD。不会选物体、切帧、创建动作、读写交换文件或返回写入凭据。

    scope 指定 SELECTED、VIEW_LAYER 或 HIERARCHY（必填根对象 root_uid，取父子树）。
    对照实际选区，不自动扩展绑定范围。root_bone 可指定根骨。axis_forward 与 axis_up 同时指定。
    start/end 默认场景范围，指定时核对是否一致。sample_step 以帧为单位，FBX 可为小数。读取实际绑定槽的原键，
    另报 NLA、驱动及采样风险。offset、limit 仅分页展示，检查始终覆盖完整范围。
    """
    settings = profile(format, animation, sample_step, axis_forward, axis_up)
    if type(scope) is not str or scope not in SCOPES:
        _invalid("scope", "须指定 SELECTED、VIEW_LAYER 或 HIERARCHY")
    if scope == "HIERARCHY":
        _validate_uid("root_uid", root_uid)
    elif root_uid is not None:
        _invalid("root_uid", "仅 HIERARCHY 需要根对象 UID")
    if root_bone is not None:
        _text("root_bone", root_bone)
    if start is not None or end is not None:
        if type(start) is not int or type(end) is not int or not -1048574 <= start <= end <= 1048574:
            _invalid("start", "须同时指定有序的整数起止帧")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        _invalid("offset", "offset 须非负，limit 须为 1 至 100 的整数")

    def read():
        bpy, scene, layer = _host()
        details = inspect_format(bpy, settings)
        blockers, warnings = set(details["blockers"]), set()
        if details["exporter"]["dynamic"]:
            warnings.add("DYNAMIC_ENUM")
        if bpy.context.mode != "OBJECT":
            blockers.add("OBJECT_MODE_REQUIRED")
        ids, selected = _scope(scene, layer, scope, root_uid, blockers)
        render, units = scene.render, scene.unit_settings
        scene_range = [scene.frame_start, scene.frame_end]
        requested = scene_range if start is None else [start, end]
        grid = sampling(*requested, sample_step, render.fps, render.fps_base, animation)
        if animation:
            if grid["count"] > 1 and sample_step < max(abs(t) for t in requested)*2**-23:
                warnings.add("FRAME_PRECISION")
            if any(reader.get("anim_offset_default") for reader in details["importers"]):
                warnings.add("IMPORT_FRAME_OFFSET")
            if requested != scene_range:
                blockers.add("SCENE_RANGE_MISMATCH")
            if render.frame_map_old != render.frame_map_new:
                blockers.add("TIME_REMAP")
            if not grid["end_on_grid"]:
                warnings.add("END_OFF_GRID")
            if scene.frame_step != 1:
                warnings.add("SCENE_FRAME_STEP")
            if scene.use_preview_range:
                warnings.add("PREVIEW_RANGE")
        if units.system == "NONE" or units.scale_length != 1:
            warnings.add("CHECK_UNITS")
        objects = _ordered(o for o in layer.objects if _uid(o) in ids)
        counts = Counter(o.type for o in objects)
        if root_bone and not counts["ARMATURE"]:
            blockers.add("ROOT_BONE")
        rows, stats = [], Counter()
        for i, obj in enumerate(checked(objects)):
            row = _describe(obj, scene, layer, ids, grid, root_bone)
            blockers.update(row["blockers"])
            warnings.update(row["warnings"])
            for item in row["animation"]:
                stats.update({k: item[k] for k in ("keys", "curves", "outside", "off_grid", "fractional",
                                                   "root_keys", "tracks", "drivers")})
            if offset <= i < offset+limit:
                rows.append(row)
        roots = [o for o in objects if _uid(o.parent) not in ids]
        return dict(scene=_ref(scene), layer=layer.name, mode=bpy.context.mode, version=bpy.app.version_string,
                    frame=scene.frame_current, subframe=scene.frame_subframe, active=_ref(layer.objects.active),
                    scope=scope, root_uid=root_uid, roots=[_ref(o) for o in roots[:limit]], root_total=len(roots),
                    selected_total=len(selected), excluded_total=len(scene.objects)-len(ids),
                    missing_selection=len(ids-selected), extra_selection=len(selected-ids), types=dict(counts),
                    scope_id=digest((scene.session_uid, layer.name, sorted(ids))), format=format, profile=details,
                    units=dict(system=units.system, scale_length=units.scale_length, length_unit=units.length_unit),
                    animation=animation, scene_range=scene_range, scene_step=scene.frame_step, sampling=grid,
                    channel_counts=dict(stats), blockers=sorted(blockers), warnings=sorted(warnings),
                    status="BLOCKED" if blockers else "REVIEW" if warnings else "CLEAR",
                    total=len(ids), items=rows, limit=limit, offset=offset, truncated=offset+limit < len(ids),
                    next_offset=offset+limit if offset+limit < len(ids) else None)
    return read
