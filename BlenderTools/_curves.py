"""传统 CURVE 的原始样条和控制点。按需单独获取整个对象的求值网格摘要。"""

from collections import Counter
from math import dist, fsum

from ._core import QueryError, checked
from ._queries import _IDENTITY, _context, _host, _identity, _invalid, _mesh_options, _page, _target


_PAGE = ("total", "offset", "limit", "next_offset", "truncated", "items")
CURVE_DEFAULT_FIELDS = _IDENTITY + (
    "mode", "source", "frame", "subframe", "units", "scale", "dimensions", "resolution_u",
    "bevel_depth", "extrude", "users", "owner_total", "shared", "shape_keys", "modifiers",
    "points", "types", "cyclic_splines",
) + _PAGE
_POINT_FIELDS = ("index", "co", "weight", "radius", "tilt", "hide", "selected")
_HANDLE_FIELDS = tuple("handle_" + side + suffix for side in ("left", "right")
                       for suffix in ("", "_type", "_length", "_zero", "_used", "_selected"))
CURVE_FIELDS = {
    "curve": CURVE_DEFAULT_FIELDS + ("evaluated",),
    "curve_points": _POINT_FIELDS + _HANDLE_FIELDS,
}


def resolve_curve(scene, layer, name, uid):
    obj = _target(scene, layer, name, uid, expected="CURVE")
    if obj.is_evaluated or obj.data.is_evaluated:
        raise QueryError("EVALUATED", "须从原始对象定位曲线")
    bpy, _, _ = _host()
    if bpy.context.mode != "OBJECT" or obj.mode != "OBJECT" or obj.data.is_editmode:
        raise QueryError("WRONG_MODE", "传统曲线查询与编辑需要对象模式",
                         context_mode=bpy.context.mode, object_mode=obj.mode)
    return obj


def _points(spline):
    return spline.bezier_points if spline.type == "BEZIER" else spline.points


def _used(side, i, count, cyclic):
    return count > 1 and (cyclic or (i > 0 if side == "left" else i < count - 1))


def _summary(index, spline):
    points = _points(spline)
    count = len(points)
    cyclic = spline.use_cyclic_u
    handles = Counter()
    zero = used_zero = 0
    gap = dist(points[0].co[:3], points[count - 1].co[:3]) if count > 1 else None

    def lengths():
        nonlocal zero, used_zero
        previous = None
        for i, p in enumerate(checked(points)):
            co = tuple(p.co[:3])
            if spline.type == "BEZIER":
                for side in ("left", "right"):
                    handles[getattr(p, f"handle_{side}_type")] += 1
                    if tuple(getattr(p, f"handle_{side}")) == co:
                        zero += 1
                        used_zero += _used(side, i, count, cyclic)
            if previous is not None:
                yield dist(previous, co)
            previous = co
        if cyclic and gap is not None:
            yield gap

    length = fsum(lengths())
    return {"index": index, "type": spline.type, "points": count, "cyclic": cyclic,
            "control_length": length, "endpoint_gap": gap,
            "coincident_endpoints": gap == 0 if gap is not None else None,
            "resolution_u": spline.resolution_u, "material_index": spline.material_index,
            "hide": spline.hide, "handle_types": dict(handles),
            "zero_handles": zero, "zero_used_handles": used_zero}


def curve(*, name=None, uid=None, offset=0, limit=10, fields=None):
    """分页检查对象模式下传统 CURVE 的原始样条。items 附带页信息，points 为总控制点数。

    cyclic 是闭合开关，endpoint_gap 是首末点距离。control_length 为控制多边形长度，
    闭合时含末点到首点。zero_handles 包含开放样条未使用的端部手柄，zero_used_handles
    只计作用于线段的零长手柄。以上均在局部空间以 BU 计。按需指定 evaluated 读取整个
    对象的求值网格。users 为数据用户数，owner_total 为全文件直接使用对象数。
    """
    keys = _mesh_options("curve", name, uid, "ORIGINAL", limit, fields, offset)
    if "items" in keys:
        keys += tuple(k for k in _PAGE if k not in keys)

    def read():
        bpy, scene, layer = _host()
        obj = resolve_curve(scene, layer, name, uid)
        if "evaluated" in keys:
            from ._curve_data import measure

            # 求值可能触发回调。只保留标识与数值，回调后重新定位，再取原始摘要。
            def identity(s, view, target):
                return (s.session_uid, view.as_pointer(), s.frame_current, s.frame_subframe,
                        target.session_uid, target.data.session_uid)

            original = identity(scene, layer, obj)
            evaluated = measure(bpy, layer, obj)
            bpy, scene, layer = _host()
            obj = resolve_curve(scene, layer, name, uid)
            if original != identity(scene, layer, obj):
                raise QueryError("CONTEXT_CHANGED", "曲线求值期间场景、帧或目标已改变")
        data = obj.data
        splines = data.splines
        result = {**_identity(obj), **_context(scene, obj, "ORIGINAL"),
                  "dimensions": data.dimensions, "resolution_u": data.resolution_u,
                  "bevel_depth": data.bevel_depth, "extrude": data.extrude,
                  "modifiers": len(obj.modifiers), "users": data.users,
                  "shape_keys": len(data.shape_keys.key_blocks) if data.shape_keys else 0}
        if "owner_total" in keys or "shared" in keys:
            owners = sum(other.data == data for other in checked(bpy.data.objects))
            result.update(owner_total=owners, shared=owners > 1)
        if {"points", "types", "cyclic_splines"}.intersection(keys):
            types = Counter()
            points = cyclic = 0
            for spline in checked(splines):
                types[spline.type] += 1
                points += len(_points(spline))
                cyclic += spline.use_cyclic_u
            result.update(points=points, types=dict(types), cyclic_splines=cyclic)
        page = _page(range(len(splines)), offset, limit,
                     lambda i: _summary(i, splines[i]) if "items" in keys else None)
        result.update(page)
        if "evaluated" in keys:
            result["evaluated"] = evaluated
        return {key: result[key] for key in keys}

    return read


def _point(i, points, bezier, cyclic, keys):
    p = points[i]
    co = list(p.co)
    values = {"index": i, "co": co[:3], "weight": None if bezier else co[3],
              "radius": p.radius, "tilt": p.tilt, "hide": p.hide,
              "selected": p.select_control_point if bezier else p.select}
    if bezier and set(keys).intersection(_HANDLE_FIELDS):
        for side in ("left", "right"):
            key = "handle_" + side
            handle = list(getattr(p, key))
            values[key] = handle
            values[key + "_type"] = getattr(p, key + "_type")
            values[key + "_length"] = dist(handle, co)
            values[key + "_zero"] = handle == co
            values[key + "_used"] = _used(side, i, len(points), cyclic)
            values[key + "_selected"] = getattr(p, f"select_{side}_handle")
    return {key: values.get(key) for key in keys}


def curve_points(*, name=None, uid=None, spline=0, offset=0, limit=10, fields=None):
    """对象模式读取传统曲线指定样条的原始控制点。spline 与点 index 均从零开始。

    fields 筛选 items。co 是局部 XYZ，非贝塞尔点的第四个坐标单列为 weight。
    左右手柄按绝对局部坐标报告，长度以 BU 计，zero 为完全重合，used 按闭合状态和
    端点判断。非贝塞尔点无手柄，对应字段为空。tilt 以弧度计。
    """
    keys = _mesh_options("curve_points", name, uid, "ORIGINAL", limit, fields, offset)
    if type(spline) is not int or spline < 0:
        _invalid("spline", "spline 须为非负整数")

    def read():
        _, scene, layer = _host()
        obj = resolve_curve(scene, layer, name, uid)
        splines = obj.data.splines
        if spline >= len(splines):
            raise QueryError("INDEX_OUT_OF_RANGE", "样条序号超出范围", total=len(splines))
        row = splines[spline]
        points = _points(row)
        cyclic = row.use_cyclic_u
        page = _page(range(len(points)), offset, limit,
                     lambda i: _point(i, points, row.type == "BEZIER", cyclic, keys))
        return {**_context(scene, obj, "ORIGINAL"), "index_basis": "SPLINE", "spline": spline,
                "type": row.type, "cyclic": cyclic, **page}

    return read
