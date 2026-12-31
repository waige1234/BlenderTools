"""对象级建模预检。所有计划只含 JSON 值，不保留 RNA 或临时求值网格。"""

from array import array
from hashlib import sha256
import json
import os

from ._core import QueryError, check_time, checked
from ._geometry import mesh_view
from ._modifiers import _settings
from ._queries import _host, _invalid, _target


OPERATIONS = ("DIFFERENCE", "UNION", "INTERSECT")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode()).hexdigest()


def _geometry_id(mesh):
    """原始坐标与拓扑的精确指纹，保留顶点顺序，避免把等数量当作等几何。"""
    h = sha256()
    for items, attr, dtype, size in (
        (mesh.vertices, "co", "f", 3), (mesh.edges, "vertices", "i", 2),
        (mesh.polygons, "loop_start", "i", 1), (mesh.loops, "vertex_index", "i", 1),
        (mesh.polygons, "material_index", "i", 1)
    ):
        check_time()
        h.update(len(items).to_bytes(8, "little"))
        if len(items):
            values = array(dtype, [0]) * (size * len(items))
            items.foreach_get(attr, values)
            h.update(values)
    return h.hexdigest()


def measure_view(view):
    result = view.counts(("triangles", "loops", "bounds", "world_bounds"))
    result["geometry_id"] = _geometry_id(view.data)
    return result


def measure(bpy, layer, obj):
    with mesh_view(bpy, layer, obj, "EVALUATED") as view:
        return measure_view(view)


def _identity(block):
    return block.session_uid, block.as_pointer(), block.name


def _modifier_id(mod):
    return mod.persistent_uid, mod.as_pointer(), mod.type, mod.name


def stack(obj):
    """每项包含宿主身份和配置指纹。活动状态单列，避免移动时混入身份。"""
    rows = []
    for mod in checked(obj.modifiers):
        settings = _settings(mod) or {}
        # 置换等修改器的引用可能未列入简要查询，未启用的外部输入也要保护。
        for key in _STATIC_INPUTS.get(mod.type, ()):
            if key not in settings and (block := getattr(mod, key)) is not None:
                settings[key] = _identity(block)
        # 只在建模预检与恢复中核对其他标量属性，避免漏掉禁用项的配置变化。
        for prop in checked(mod.bl_rna.properties):
            if (prop.is_readonly or prop.identifier in ("is_active", "show_expanded")
                    or prop.type not in ("FLOAT", "INT", "BOOLEAN", "ENUM", "STRING")):
                continue
            value = getattr(mod, prop.identifier)
            if isinstance(value, set):
                value = sorted(value)
            elif getattr(prop, "is_array", False):
                value = value.to_tuple() if hasattr(value, "to_tuple") else list(value)
            settings[prop.identifier] = value
        if mod.type == "BEVEL" and mod.custom_profile is not None:
            profile = mod.custom_profile
            settings["custom_profile"] = (
                profile.preset, profile.use_clip, profile.use_sample_even_lengths,
                profile.use_sample_straight_edges,
                [(tuple(p.location), p.handle_type_1, p.handle_type_2) for p in checked(profile.points)])
        flags = (mod.show_viewport, mod.show_render, mod.show_in_editmode,
                 mod.show_on_cage, mod.use_pin_to_last)
        rows.append((*_modifier_id(mod), digest((flags, settings))))
    return rows


def active(obj):
    mod = obj.modifiers.active
    return _modifier_id(mod) if mod is not None else None


def _restore_active(obj, previous):
    if active(obj) == previous:
        return
    if previous is None:
        obj.modifiers.active = None
    else:
        candidate = next((m for m in obj.modifiers if _modifier_id(m) == previous), None)
        if candidate is None:
            raise QueryError("RESTORE_CONFLICT", "原活动修改器已改变，未继续覆盖")
        obj.modifiers.active = candidate
    if active(obj) != previous:
        raise QueryError("RESTORE_CONFLICT", "原活动修改器已改变，未继续覆盖")


def _validate_uid(key, value):
    if type(value) is not int or value <= 0:
        _invalid(key, "对象 UID 须为正整数")


def _validate_name(key, value):
    try:
        size = len(value.encode("utf-8")) if type(value) is str else 0
    except UnicodeEncodeError:
        _invalid(key, "修改器名称须能编码为 UTF-8")
    if not 1 <= size <= 63 or not value.strip() or "\0" in value:
        _invalid(key, "修改器名须为非空文本，UTF-8 最多 63 字节")


def _object(scene, layer, uid, *, writable):
    obj = _target(scene, layer, None, uid)
    data = obj.data
    if obj.mode != "OBJECT" or data.is_editmode:
        raise QueryError("WRONG_MODE", "建模仅支持对象模式")
    if obj.is_evaluated or data.is_evaluated:
        raise QueryError("EVALUATED", "须从原始对象定位")
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "目标或操作数不在当前视图层")
    if writable and (obj.library or obj.override_library or not obj.is_editable):
        raise QueryError("READ_ONLY", "建模目标需要可编辑的本地对象，不支持库覆盖")
    return obj


def _dependencies(obj):
    """检查常见反向对象依赖，含父级、约束、修改器引用及驱动目标。"""
    yield obj.parent
    for item in (*obj.constraints, *obj.modifiers):
        for prop in checked(item.bl_rna.properties):
            if prop.type != "POINTER" or prop.identifier == "rna_type":
                continue
            if prop.fixed_type.identifier == "Object":
                yield getattr(item, prop.identifier)
            elif prop.fixed_type.identifier == "Collection":
                group = getattr(item, prop.identifier)
                if group is not None:
                    yield from checked(group.all_objects)
    if obj.animation_data:
        for curve in checked(obj.animation_data.drivers):
            for var in curve.driver.variables:
                for target in var.targets:
                    if target.id_type == "OBJECT":
                        yield target.id


def _cycle(obj, operand):
    visited = set()
    pending = [operand]
    while pending:
        check_time()
        node = pending.pop()
        if node == obj:
            raise QueryError("DEPENDENCY_CYCLE", "布尔操作数反向依赖目标")
        if node is not None and node.session_uid not in visited:
            visited.add(node.session_uid)
            pending.extend(_dependencies(node))


def resolve(spec):
    bpy, scene, layer = _host()
    if bpy.context.mode != "OBJECT":
        raise QueryError("WRONG_MODE", "预检和建模需要对象模式")
    obj = _object(scene, layer, spec["uid"], writable=True)
    operand = None
    if spec["action"] == "BOOLEAN":
        operand = _object(scene, layer, spec["operand_uid"], writable=False)
        _cycle(obj, operand)
    return bpy, scene, layer, obj, operand


def _move(obj, modifier, to_index):
    mods = list(obj.modifiers)
    source = next((i for i, m in enumerate(mods) if m.name == modifier), None)
    if source is None:
        raise QueryError("MODIFIER_NOT_FOUND", "未找到指定修改器")
    if to_index >= len(mods):
        raise QueryError("INDEX_OUT_OF_RANGE", "目标索引超出当前栈", total=len(mods))
    if source == to_index:
        raise QueryError("NO_CHANGE", "修改器已在目标位置")
    lo, hi = sorted((source, to_index))
    if any(m.use_pin_to_last for m in mods[lo:hi+1]):
        raise QueryError("PINNED", "移动涉及固定在末尾的修改器")
    item = mods[source]
    return {"from_index": source, "to_index": to_index, "persistent_uid": item.persistent_uid,
            "type": item.type, "show_viewport": item.show_viewport,
            "crossed": hi - lo, "destination": mods[to_index].name}


def _bindings(obj):
    """只读已有动画路径。新增修改器不能承接遗留通道，恢复也不能移除后来绑定的项。"""
    ad = obj.animation_data
    if ad is None:
        return []
    actions = {ad.action} if ad.action is not None else set()
    pending = [s for track in checked(ad.nla_tracks) for s in track.strips]
    while pending:
        strip = pending.pop()
        if strip.action is not None:
            actions.add(strip.action)
        if strip.type == "META":
            pending.extend(strip.strips)
    paths = [(0, c.data_path, c.array_index) for c in checked(ad.drivers)
             if c.data_path.startswith("modifiers[")]
    for action in actions:
        for layer in checked(action.layers):
            for strip in checked(layer.strips):
                for bag in checked(strip.channelbags):
                    paths.extend((action.session_uid, c.data_path, c.array_index)
                                 for c in checked(bag.fcurves) if c.data_path.startswith("modifiers["))
    return sorted(paths)


_STATIC_INPUTS = {
    "ARRAY": ("curve", "offset_object", "start_cap", "end_cap"),
    "MIRROR": ("mirror_object",),
    "DISPLACE": ("texture", "texture_coords_object"),
    "BEVEL": (), "SUBSURF": (), "SOLIDIFY": (), "WEIGHTED_NORMAL": (),
    "TRIANGULATE": (), "EDGE_SPLIT": (),
}


def static_stack_blockers(obj, *, require_render_match=False):
    """仅支持原网格和局部配置即可描述的栈。依赖外部对象、纹理或动画时不能复用。"""
    reasons = set()
    if _bindings(obj):
        reasons.add("ANIMATED_MODIFIER")
    for mod in checked(obj.modifiers):
        if mod.type not in _STATIC_INPUTS:
            reasons.add("UNSUPPORTED_MODIFIER")
            continue
        if (any(getattr(mod, field) is not None for field in _STATIC_INPUTS[mod.type])
                or (mod.type == "ARRAY" and (mod.use_object_offset or mod.fit_type == "FIT_CURVE"))
                or (mod.type == "DISPLACE" and mod.texture_coords == "OBJECT")):
            reasons.add("EXTERNAL_MODIFIER_INPUT")
        if require_render_match and mod.show_render != mod.show_viewport:
            reasons.add("MODIFIER_VISIBILITY_MISMATCH")
        if mod.type == "SUBSURF":
            if mod.use_adaptive_subdivision:
                reasons.add("ADAPTIVE_SUBDIVISION")
            if require_render_match and mod.levels != mod.render_levels:
                reasons.add("SUBDIVISION_LEVEL_MISMATCH")
    return sorted(reasons)


def _base(bpy, scene, layer, obj, operand):
    # 不保存对象或路径。只在当前实例、文件、场景、视图层与帧使用。
    def stamp(o):
        return (_identity(o), _identity(o.data), _geometry_id(o.data),
                [list(row) for row in o.matrix_world])
    owners = sorted(o.session_uid for o in checked(bpy.data.objects) if o.data == obj.data)
    context = (os.getpid(), bpy.data.filepath, _identity(scene), layer.name, layer.as_pointer(),
               scene.frame_current, scene.frame_subframe, owners, stamp(obj), _bindings(obj),
               (stamp(operand), stack(operand)) if operand is not None else None)
    return digest(context), owners


def inspect(spec):
    bpy, scene, layer, obj, operand = resolve(spec)
    mods = obj.modifiers
    action = spec["action"]
    if action == "MOVE":
        change = _move(obj, spec["modifier"], spec["to_index"])
    else:
        if mods.get(spec["name"]) is not None:
            raise QueryError("NAME_CONFLICT", "修改器名已存在，拒绝隐式改名")
        path = 'modifiers["' + bpy.utils.escape_identifier(spec["name"]) + '"]'
        if any(p.startswith(path) for _, p, _ in _bindings(obj)):
            raise QueryError("ANIMATED_PATH", "该名称已有动画或驱动路径，拒绝复用")
        if any(m.use_pin_to_last for m in mods):
            raise QueryError("PINNED", "无法在固定末尾之后追加修改器")
        change = {"type": action, "to_index": len(mods)}
    before = measure(bpy, layer, obj)
    other = None
    if operand is not None:
        other = measure(bpy, layer, operand)
        if not before["polygons"] or not other["polygons"]:
            raise QueryError("EMPTY_MESH", "布尔双方求值后都需要有面")
        if any(o.matrix_world.to_3x3().determinant() == 0 for o in (obj, operand)):
            raise QueryError("SINGULAR_TRANSFORM", "布尔对象世界变换不可逆")
        change.update(solver="EXACT", operand_data_uid=operand.data.session_uid)
    if action == "BEVEL" and not before["edges"]:
        raise QueryError("EMPTY_MESH", "倒角需要边")
    base, owners = _base(bpy, scene, layer, obj, operand)
    rows, current = stack(obj), active(obj)
    plan = {"action": action, "uid": obj.session_uid, "data_uid": obj.data.session_uid,
            "target": obj.name, "args": spec, "change": change, "before": before,
            "shared": len(owners) > 1, "owner_total": len(owners), "owner_uids": owners[:10],
            "owners_truncated": len(owners) > 10, "users": obj.data.users,
            "data_linked": obj.data.library is not None, "data_editable": obj.data.is_editable,
            "shape_keys": len(obj.data.shape_keys.key_blocks) if obj.data.shape_keys else 0,
            "vertex_groups": len(obj.vertex_groups), "frame": scene.frame_current,
            "subframe": scene.frame_subframe, "stack_size": len(mods),
            "guard": digest((spec, base, rows, current, other))}
    if other is not None:
        plan.update(operand=operand.name, operand_before=other)
    return plan


def plan_move(*, uid, modifier, to_index):
    """只读预检。按对象 UID 和精确修改器名称移动到零基索引，检查越界、原位及固定项。

    返回原位置、跨越数量、目标位置当前项和求值基线。实际排列仍需由 model 预演核实。
    """
    _validate_uid("uid", uid)
    _validate_name("modifier", modifier)
    if type(to_index) is not int or to_index < 0:
        _invalid("to_index", "to_index 须为非负整数")
    return lambda: inspect(dict(action="MOVE", uid=uid, modifier=modifier, to_index=to_index))


def plan_boolean(*, uid, operand_uid, operation="DIFFERENCE", name="BT Boolean"):
    """只读预检。为当前层两个网格规划一个 EXACT 布尔修改器，保留两个原对象。

    operation 为 DIFFERENCE、UNION 或 INTERSECT。检查常见反向引用，不保证任意节点图无环。
    """
    _validate_uid("uid", uid)
    _validate_uid("operand_uid", operand_uid)
    _validate_name("name", name)
    if uid == operand_uid:
        _invalid("operand_uid", "布尔操作数不能是目标自身")
    if type(operation) is not str or operation not in OPERATIONS:
        _invalid("operation", "operation 须为 DIFFERENCE、UNION 或 INTERSECT")
    return lambda: inspect(dict(action="BOOLEAN", uid=uid, operand_uid=operand_uid,
                                operation=operation, name=name))


def plan_bevel(*, uid, width, segments=2, name="BT Bevel", edge_indices=None, stack_position=None):
    """只读预检。默认全边倒角，width 为局部 BU 偏移，segments 为 1 至 1000。

    传 edge_indices 指定 1 至 4096 条原始网格零基边序号，默认要求空栈及可独立复制的网格。
    指定 stack_position="FIRST" 或 0 至原栈长度的整数可选择插入位置，末位表示追加。
    前置仅支持固定份数的无合并阵列、无合并无切割镜像、置换和加权法向。model 核验权重传播。
    不支持外部输入、修改器动画、自适应细分等。检查 blockers 与 render_warnings。
    局部倒角要求 ready=True，model 在独立副本上新增边权重和可编辑的 WEIGHT 修改器。
    使用 OFFSET、EDGES 和重叠限制，实际宽度可能受邻边长度约束。
    """
    _validate_uid("uid", uid)
    _validate_name("name", name)
    if type(width) not in (int, float) or not 0 < width <= 3.4028234663852886e38:
        _invalid("width", "width 须为有限正数且能表示为单精度")
    if array("f", [width])[0] == 0:
        _invalid("width", "width 小于单精度可表示范围")
    if type(segments) is not int or not 1 <= segments <= 1000:
        _invalid("segments", "segments 须为 1 至 1000 的整数")
    spec = dict(action="BEVEL", uid=uid, width=float(width), segments=segments, name=name)
    if stack_position is not None:
        if edge_indices is None or not ((type(stack_position) is str and stack_position == "FIRST")
                                        or (type(stack_position) is int and stack_position >= 0)):
            _invalid("stack_position", "仅指定 edge_indices 时可传 FIRST 或零基非负整数")
        spec["stack_position"] = stack_position
    if edge_indices is not None:
        from ._bevel_edges import EdgeBevelPlan, indices
        return EdgeBevelPlan(dict(spec, edge_indices=indices(edge_indices)))
    return lambda: inspect(spec)


PLANNERS = {"plan_move": plan_move, "plan_boolean": plan_boolean, "plan_bevel": plan_bevel}
