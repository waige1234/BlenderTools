"""只读查询。入口先冻结已校验的参数，执行时再解析当前 Blender 上下文。"""

from collections import Counter
from hashlib import sha256
from itertools import chain

from ._core import QueryError, check_time


# Blender 5.1 RNA 的 Object.type。版本升级时与 object_type_items 复核。
OBJECT_TYPES = (
    "MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME",
    "GREASEPENCIL", "ARMATURE", "LATTICE", "EMPTY", "LIGHT", "LIGHT_PROBE", "CAMERA", "SPEAKER",
)
_IDENTITY = ("name", "uid", "data", "data_uid", "library_uid", "data_library_uid",
             "editable", "data_editable", "override", "data_override")
OBJECT_DEFAULT_FIELDS = ("name", "uid", "type", "data", "data_uid", "library_uid", "selected", "visible")
FIELDS = {
    "scene": (
        "scene", "scene_uid", "layer", "workspace", "mode", "engine", "file_objects",
        "scene_objects", "layer_objects", "types", "active", "selected", "selected_total",
        "selected_truncated", "frame", "subframe", "fps", "fps_base", "fps_effective",
        "units", "scale", "saved", "dirty", "background", "version", "file_id",
    ),
    "objects": _IDENTITY + (
        "type", "selected", "visible", "active", "in_view_layer", "parent", "collections",
        "collection_total", "collections_truncated", "hide_viewport", "hide_get",
        "hide_render", "hide_select", "modifiers", "constraints",
    ),
    "mesh": _IDENTITY + (
        "mode", "source", "users", "shared", "objects", "vertices", "edges",
        "polygons", "loops", "uv_layers", "slots", "modifiers", "constraints",
    ),
}
_EXAMPLE_LIMIT = 10


def _invalid(key, message):
    raise QueryError("INVALID_ARGUMENT", message, parameter=key)


def _options(tool, limit, fields, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    if type(offset) is not int or offset < 0:
        _invalid("offset", "offset 须为非负整数")
    if fields is None:
        return OBJECT_DEFAULT_FIELDS if tool == "objects" else FIELDS[tool]
    if type(fields) not in (list, tuple) or not 1 <= len(fields) <= len(FIELDS[tool]):
        _invalid("fields", "fields 须为非空字段列表，长度不能超过可选字段数")
    if any(type(k) is not str or k not in FIELDS[tool] for k in fields):
        _invalid("fields", "字段必须是当前查询支持的名称")
    if len(set(fields)) != len(fields):
        _invalid("fields", "字段不能重复")
    names = list(fields)
    if tool == "scene" and "selected" in names:
        names.extend(k for k in ("selected_total", "selected_truncated") if k not in names)
    if tool == "objects" and "collections" in names:
        names.extend(k for k in ("collection_total", "collections_truncated") if k not in names)
    return tuple(names)


def _text(key, value):
    if value is not None and (type(value) is not str or not value.strip()):
        _invalid(key, f"{key} 须为非空字符串")


def _host():
    import bpy

    if bpy.context.scene is None or bpy.context.view_layer is None:
        raise QueryError("NO_CONTEXT", "当前缺少场景或视图层")
    return bpy, bpy.context.scene, bpy.context.view_layer


def _checked(items):
    for item in items:
        check_time()
        yield item


def _uid(block):
    return block.session_uid if block is not None else None


def _ref(block):
    if block is None:
        return None
    return {"name": block.name, "uid": block.session_uid, "library_uid": _uid(block.library)}


def _identity(obj):
    data = obj.data
    return {
        **_ref(obj), "editable": obj.is_editable, "override": obj.override_library is not None,
        "data": data.name if data is not None else None, "data_uid": _uid(data),
        "data_library_uid": _uid(data.library) if data is not None else None,
        "data_editable": data.is_editable if data is not None else None,
        "data_override": data.override_library is not None if data is not None else None,
    }


def _ordered(blocks):
    def key(block):
        check_time()
        return block.name, block.session_uid

    unique = {x.session_uid: x for x in _checked(blocks)}
    ordered = sorted(unique.values(), key=key)
    check_time()
    return ordered


def _page(ordered, offset, limit, describe):
    stop = offset + limit
    more = stop < len(ordered)
    return {
        "total": len(ordered), "offset": offset, "limit": limit,
        "next_offset": stop if more else None, "truncated": more,
        "items": [describe(x) for x in _checked(ordered[offset:stop])],
    }


def _unique(matches):
    if len(matches) > 1:
        raise QueryError("AMBIGUOUS", "名称对应多个数据块，请核对候选身份",
                         total=len(matches), candidates=[_ref(x) for x in matches[:_EXAMPLE_LIMIT]])
    return matches[0] if matches else None


def scene(*, limit=20, fields=None):
    """读当前场景与视图层。类型按场景计数，活动对象独立于选择。选择最多返回 limit 个引用。

    帧率按 fps / fps_base 计算，scale 是场景长度比例。file_id 是路径指纹，未保存时为空。
    指定 selected 时附总数与截断标记，更多选择可用 objects(selected=True) 翻页。
    """
    keys = _options("scene", limit, fields)

    def read():
        bpy, s, layer = _host()
        c, d = bpy.context, bpy.data
        render = s.render
        values = {
            "scene": s.name, "scene_uid": s.session_uid, "layer": layer.name,
            "workspace": c.workspace.name if c.workspace is not None else None,
            "mode": c.mode, "engine": render.engine, "file_objects": len(d.objects),
            "scene_objects": len(s.objects), "layer_objects": len(layer.objects),
            "active": _ref(layer.objects.active), "frame": s.frame_current, "subframe": s.frame_subframe,
            "fps": render.fps, "fps_base": render.fps_base, "fps_effective": render.fps / render.fps_base,
            "units": s.unit_settings.system, "scale": s.unit_settings.scale_length,
            "saved": d.is_saved, "dirty": d.is_dirty, "background": bpy.app.background,
            "version": bpy.app.version_string,
        }
        if "file_id" in keys:
            values["file_id"] = sha256(d.filepath.encode("utf-8")).hexdigest() if d.filepath else None
        if "types" in keys:
            values["types"] = dict(Counter(o.type for o in _checked(s.objects)))
        if {"selected", "selected_total", "selected_truncated"}.intersection(keys):
            selected = _ordered(o for o in _checked(layer.objects) if o.select_get(view_layer=layer))
            values.update(selected=[_ref(o) for o in selected[:limit]], selected_total=len(selected),
                          selected_truncated=len(selected) > limit)
        return {k: values[k] for k in keys}

    return read


def _row(obj, layer, in_layer, keys):
    values = {
        **_identity(obj), "type": obj.type, "active": obj == layer.objects.active,
        "in_view_layer": in_layer, "parent": _ref(obj.parent),
        "hide_viewport": obj.hide_viewport, "hide_render": obj.hide_render,
        "hide_select": obj.hide_select, "modifiers": len(obj.modifiers), "constraints": len(obj.constraints),
    }
    for key, method in (("selected", obj.select_get), ("visible", obj.visible_get), ("hide_get", obj.hide_get)):
        if key in keys:
            values[key] = method(view_layer=layer) if in_layer else None
    if {"collections", "collection_total", "collections_truncated"}.intersection(keys):
        # users_collection 会扫描整个文件，仅在当前页显式请求时访问。
        collections = _ordered(obj.users_collection)
        values.update(collections=[_ref(x) for x in collections[:_EXAMPLE_LIMIT]],
                      collection_total=len(collections), collections_truncated=len(collections) > _EXAMPLE_LIMIT)
    return {k: values[k] for k in keys}


def objects(*, scope="VIEW_LAYER", type=None, name=None, selected=None, visible=None,
            collection=None, offset=0, limit=20, fields=None):
    """按名称、UID 排序后分页。scope 为 VIEW_LAYER 或 SCENE，type 用大写 RNA 枚举。

    name 忽略大小写匹配子串。collection 精确匹配当前场景中的直接集合，跨库同名报歧义。
    排除在视图层外的对象没有选中或可见读数，不匹配布尔筛选。collections 显示全文件
    最多十个直接集合并附总数与截断标记。offset 从零开始，无后续页时 next_offset 为空。
    """
    keys = _options("objects", limit, fields, offset)
    if not isinstance(scope, str) or scope not in ("VIEW_LAYER", "SCENE"):
        _invalid("scope", "scope 须为 VIEW_LAYER 或 SCENE")
    if type is not None and (not isinstance(type, str) or type not in OBJECT_TYPES):
        _invalid("type", "type 须为 Blender 5.1 的对象类型")
    for key, value in (("selected", selected), ("visible", visible)):
        if value is not None and not isinstance(value, bool):
            _invalid(key, f"{key} 须为布尔值")
    _text("name", name)
    _text("collection", collection)
    needle = name.casefold() if name is not None else None

    def read():
        _, s, layer = _host()
        source = layer.objects if scope == "VIEW_LAYER" else s.objects
        layer_ids = None
        if scope == "SCENE" or collection is not None:
            layer_ids = {o.session_uid for o in _checked(layer.objects)}
        if collection is not None:
            groups = chain((s.collection,), s.collection.children_recursive)
            group = _unique(_ordered(g for g in _checked(groups) if g.name == collection))
            source = group.objects if group is not None else ()

        def in_layer(o):
            return layer_ids is None or o.session_uid in layer_ids

        def matches(o):
            if type is not None and o.type != type:
                return False
            if needle is not None and needle not in o.name.casefold():
                return False
            if not in_layer(o):
                return scope == "SCENE" and selected is None and visible is None
            if selected is not None and o.select_get(view_layer=layer) != selected:
                return False
            return visible is None or o.visible_get(view_layer=layer) == visible

        rows = _ordered(o for o in _checked(source) if matches(o))
        page = _page(rows, offset, limit, lambda o: _row(o, layer, in_layer(o), keys))
        return {"scope": scope, **page}

    return read


def _target(s, layer, name, uid):
    if uid is None and name is None:
        obj = layer.objects.active
        if obj is None:
            raise QueryError("NO_ACTIVE", "当前视图层没有活动对象")
    elif uid is not None:
        obj = next((o for o in _checked(s.objects) if o.session_uid == uid), None)
        if obj is not None and name is not None and obj.name != name:
            raise QueryError("IDENTITY_MISMATCH", "名称与 UID 指向不同对象")
    else:
        obj = _unique(_ordered(o for o in _checked(s.objects) if o.name == name))
    if obj is None:
        raise QueryError("NOT_FOUND", "当前场景中没有指定对象")
    if obj.type != "MESH" or obj.data is None:
        raise QueryError("NOT_MESH", "目标没有网格数据", type=obj.type)
    return obj


def mesh(*, name=None, uid=None, offset=0, limit=20, fields=None):
    """读取当前场景的原始网格，要求对象模式。省略 name 和 uid 时读取活动对象。

    name 是精确对象名，uid 是本会话对象 UID。同时指定时交叉核对。数量不含修改器。
    users 是数据块用户数，objects 分页列出全文件直接引用对象，shared 表示引用对象多于一个。
    """
    keys = _options("mesh", limit, fields, offset)
    _text("name", name)
    if uid is not None and (type(uid) is not int or uid <= 0):
        _invalid("uid", "uid 须为正整数")

    def read():
        bpy, s, layer = _host()
        obj = _target(s, layer, name, uid)
        data = obj.data
        if obj.is_evaluated or data.is_evaluated:
            raise QueryError("EVALUATED", "仅支持原始对象与网格")
        if bpy.context.mode != "OBJECT" or obj.mode != "OBJECT" or data.is_editmode:
            raise QueryError("WRONG_MODE", "须在对象模式读取未编辑的原始网格",
                             context_mode=bpy.context.mode, object_mode=obj.mode)
        values = {
            **_identity(obj), "source": "ORIGINAL", "mode": obj.mode, "users": data.users,
            "vertices": len(data.vertices), "edges": len(data.edges), "polygons": len(data.polygons),
            "loops": len(data.loops), "uv_layers": len(data.uv_layers), "slots": len(obj.material_slots),
            "modifiers": len(obj.modifiers), "constraints": len(obj.constraints),
        }
        if "shared" in keys or "objects" in keys:
            owners = _ordered(o for o in _checked(bpy.data.objects) if o.data == data)
            values["shared"] = len(owners) > 1
            if "objects" in keys:
                values["objects"] = _page(owners, offset, limit, _ref)
        return {k: values[k] for k in keys}

    return read


QUERIES = {"scene": scene, "objects": objects, "mesh": mesh}
