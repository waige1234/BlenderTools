"""只读查询。入口先冻结已校验的参数，执行时再解析当前 Blender 上下文。"""

from collections import Counter
from hashlib import sha256
from itertools import chain, islice
from math import sqrt
from sys import float_info

from ._core import QueryError, check_time, checked as _checked
from ._geometry import SOURCES, mesh_view
from ._topology import TOPOLOGY_FIELDS, inspect_topology
from ._uv import UV_FIELDS, inspect_uv, marked_seams
from ._uv_islands import analyze as analyze_islands


# Blender 5.1 RNA 的 Object.type。版本升级时与 object_type_items 复核。
OBJECT_TYPES = (
    "MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME",
    "GREASEPENCIL", "ARMATURE", "LATTICE", "EMPTY", "LIGHT", "LIGHT_PROBE", "CAMERA", "SPEAKER",
)
_IDENTITY = ("name", "uid", "data", "data_uid", "library_uid", "data_library_uid",
             "editable", "data_editable", "override", "data_override")
OBJECT_DEFAULT_FIELDS = ("name", "uid", "type", "data", "data_uid", "library_uid", "selected", "visible")
_MESH_DEFAULT = _IDENTITY + (
    "mode", "source", "users", "shared", "objects", "vertices", "edges",
    "polygons", "loops", "uv_layers", "slots", "modifiers", "constraints",
)
_CONTEXT = ("frame", "subframe", "scope", "index_basis")
_DIAGNOSTIC = ("name", "uid", "data_uid", "source", "mode", "epsilon") + _CONTEXT
DEFAULT_FIELDS = {"objects": OBJECT_DEFAULT_FIELDS, "mesh": _MESH_DEFAULT}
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
    "mesh": _MESH_DEFAULT + _CONTEXT + ("units", "scale", "bounds", "world_bounds", "triangles"),
    "topology": _DIAGNOSTIC + ("units", "scale") + TOPOLOGY_FIELDS,
    "uv": _DIAGNOSTIC + ("layer", "uv_layers", "loops", "layer_names", "layers_truncated") + UV_FIELDS,
    "uv_islands": _DIAGNOSTIC + (
        "layer", "uv_layers", "total", "offset", "limit", "next_offset", "truncated", "items",
        "pinned_loops", "invalid_faces", "tiles", "tiles_complete", "tiles_truncated", "tile_count",
        "unknown_tile_faces", "cross_tile_islands", "cross_tile_faces", "tile_offset",
        "next_tile_offset"),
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
        return DEFAULT_FIELDS.get(tool, FIELDS[tool])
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
    if tool == "uv" and "layer_names" in names:
        names.extend(k for k in ("uv_layers", "layers_truncated") if k not in names)
    if tool == "uv_islands":
        if "tiles" in names:
            names.extend(k for k in ("tile_count", "tiles_complete", "tiles_truncated",
                                     "tile_offset", "next_tile_offset") if k not in names)
        if "items" in names:
            names.extend(k for k in ("total", "offset", "next_offset", "truncated") if k not in names)
    return tuple(names)


def _text(key, value):
    if value is not None and (type(value) is not str or not value.strip()):
        _invalid(key, f"{key} 须为非空字符串")


def _host():
    import bpy

    if bpy.context.scene is None or bpy.context.view_layer is None:
        raise QueryError("NO_CONTEXT", "当前缺少场景或视图层")
    return bpy, bpy.context.scene, bpy.context.view_layer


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


def _target(s, layer, name, uid, *, expected="MESH"):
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
    if expected is None:
        return obj
    if obj.type != expected or obj.data is None:
        if expected == "ARMATURE":
            raise QueryError("NOT_ARMATURE", "需要 ARMATURE 骨架对象", type=obj.type)
        if expected == "CURVE":
            raise QueryError("NOT_CURVE", "需要传统 CURVE 对象", type=obj.type)
        raise QueryError("NOT_MESH", "目标没有网格数据", type=obj.type)
    return obj


def _mesh_options(tool, name, uid, source, limit, fields, offset=0):
    _text("name", name)
    if uid is not None and (type(uid) is not int or uid <= 0):
        _invalid("uid", "uid 须为正整数")
    if type(source) is not str or source not in SOURCES:
        _invalid("source", "来源须为 ORIGINAL、EDIT 或 EVALUATED")
    return _options(tool, limit, fields, offset)


def _context(s, obj, source):
    return {
        "name": obj.name, "uid": obj.session_uid, "data_uid": obj.data.session_uid,
        "mode": obj.mode, "source": source, "frame": s.frame_current, "subframe": s.frame_subframe,
        "scope": "ALL", "index_basis": "ITERATION" if source == "EDIT" else "MESH",
        "units": s.unit_settings.system, "scale": s.unit_settings.scale_length,
    }


def mesh(*, name=None, uid=None, source="ORIGINAL", offset=0, limit=20, fields=None):
    """读取当前场景的网格。省略 name 和 uid 时读取活动对象，同时指定时交叉核对。

    ORIGINAL 和 EVALUATED 要求对象模式。EDIT 仅读取正在编辑的 BMesh。默认保持原有
    的轻量统计。通过 fields 可选 triangles、局部 bounds 和世界 world_bounds，单位为 BU。
    users、objects、shared、data_uid 始终按原始数据统计，objects 在全文件范围分页。
    """
    keys = _mesh_options("mesh", name, uid, source, limit, fields, offset)

    def read():
        bpy, s, layer = _host()
        obj = _target(s, layer, name, uid)
        data = obj.data
        with mesh_view(bpy, layer, obj, source) as view:
            counts = view.counts(keys)
        values = {**_identity(obj), **_context(s, obj, source), **counts, "users": data.users,
                  "modifiers": len(obj.modifiers), "constraints": len(obj.constraints)}
        if "shared" in keys or "objects" in keys:
            owners = _ordered(o for o in _checked(bpy.data.objects) if o.data == data)
            values["shared"] = len(owners) > 1
            if "objects" in keys:
                values["objects"] = _page(owners, offset, limit, _ref)
        return {k: values[k] for k in keys}

    return read


def _epsilon(epsilon):
    if type(epsilon) not in (int, float) or not 0 <= epsilon <= sqrt(float_info.max):
        _invalid("epsilon", "容差须为非负数且平方必须有限")
    return float(epsilon)


def _diagnostic(tool, name, uid, source, epsilon, limit, fields, uv_name=None):
    keys = _mesh_options(tool, name, uid, source, limit, fields)
    epsilon = _epsilon(epsilon)
    _text("layer", uv_name)
    is_topology = tool == "topology"
    requested = set(keys).intersection(TOPOLOGY_FIELDS if is_topology else UV_FIELDS)

    def read():
        bpy, s, layer = _host()
        obj = _target(s, layer, name, uid)
        values = {**_context(s, obj, source), "epsilon": epsilon}
        geo = None
        with mesh_view(bpy, layer, obj, source) as view:
            if is_topology:
                if requested:
                    geo = view.snapshot(topology=True)
            else:
                selected = view.uv_layer(uv_name)
                layers = view.layers
                values.update(layer=selected.name if selected is not None else None,
                              uv_layers=len(layers), layers_truncated=len(layers) > limit)
                if "layer_names" in keys:
                    values["layer_names"] = [x.name for x in islice(layers, limit)]
                if "loops" in keys:
                    values["loops"] = view.counts(("loops",))["loops"]
                if selected is not None and requested - {"marked_seams"}:
                    geo = view.snapshot(topology=False, layer=selected)
                else:
                    values.update(dict.fromkeys(requested))
                    if "marked_seams" in requested:
                        values["marked_seams"] = marked_seams(view.seams(), limit)
        # 释放宿主临时求值资源后再进行纯数值计算。
        if geo is not None:
            inspect = inspect_topology if is_topology else inspect_uv
            values.update(inspect(geo, epsilon, limit))
        return {k: values[k] for k in keys}

    return read


def topology(*, name=None, uid=None, source="ORIGINAL", epsilon=1e-6, limit=10, fields=None):
    """检查全部几何。epsilon 为局部长度容差（BU），退化面面积阈值为其平方。

    邻面数不为 2 的边归入 non_manifold_edges。相邻两面同向使用公共边另列。
    每项最多返回 limit 个当前来源的零基序号，编辑态按遍历顺序。不会修复几何。
    """
    return _diagnostic("topology", name, uid, source, epsilon, limit, fields)


def uv(*, name=None, uid=None, source="ORIGINAL", layer=None, epsilon=1e-6, limit=10, fields=None):
    """按全部面角检查活动 UV 层或精确指定的 layer。没有活动层时 UV 诊断为空。

    epsilon 是各轴 UV 容差。区分标记缝、实际断开、岛、越界、退化和负绕序。
    每项最多返回 limit 个当前来源的零基序号。不创建 UV，不改变活动层。
    """
    return _diagnostic("uv", name, uid, source, epsilon, limit, fields, layer)


def uv_islands(*, name=None, uid=None, source="ORIGINAL", layer=None, epsilon=1e-6,
               offset=0, tile_offset=0, limit=10, fields=None):
    """分页检查活动或指定层的岛、固定面角与正面积覆盖的整数块。不会创建缺失属性。

    id 为当前来源、图层与容差下该岛的最小面序号。area 为各面有向面积绝对值之和。
    tiles 按 V、U 排序，UDIM 范围外编号为空。无法核实覆盖时 tiles_complete=False。
    全层 tiles 分块统计面数和岛数，用 tile_offset 单独翻页。limit 同时限制页长及每项证据。
    无活动层返回空页，指定缺层报错。
    """
    keys = _mesh_options("uv_islands", name, uid, source, limit, fields, offset)
    if type(tile_offset) is not int or tile_offset < 0:
        _invalid("tile_offset", "tile_offset 须为非负整数")
    _text("layer", layer)
    epsilon = _epsilon(epsilon)

    def read():
        bpy, s, view_layer = _host()
        obj = _target(s, view_layer, name, uid)
        values = {**_context(s, obj, source), "epsilon": epsilon}
        with mesh_view(bpy, view_layer, obj, source) as view:
            selected = view.uv_layer(layer)
            values.update(layer=selected.name if selected is not None else None, uv_layers=len(view.layers))
            geo = (view.snapshot(topology=False, layer=selected, pins=True)
                   if selected is not None else None)
        if geo is None:
            values.update(dict.fromkeys(set(keys) - values.keys()))
            values.update(total=0, items=[], offset=offset, limit=limit, next_offset=None,
                          truncated=False, tile_offset=tile_offset, tiles=[], tiles_truncated=False)
        else:
            values.update(analyze_islands(geo, epsilon, limit).page(offset, limit, tile_offset))
        return {k: values[k] for k in keys}

    return read


QUERIES = {"scene": scene, "objects": objects, "mesh": mesh, "topology": topology,
           "uv": uv, "uv_islands": uv_islands}
