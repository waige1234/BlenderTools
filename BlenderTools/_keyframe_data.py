"""动作数据的可移植快照及独立副本中的整条曲线写入。只操作已有曲线。"""

from math import isfinite

from ._core import QueryError, checked
from ._fcurves import CURVE_FIELDS, _key
from ._mesh_data import _properties, _value
from ._plans import digest
from ._queries import _uid


_POINT = tuple(k for k in CURVE_FIELDS["keyframes"] if k != "index")
_HANDLES = ("handle_left", "handle_right")
_POINT_SETTINGS = tuple(k for k in _POINT if k not in ("frame", "value", *_HANDLES))
_RECALCULATED = ("AUTO", "AUTO_CLAMPED", "VECTOR", "ALIGNED")
_SLOT = ("handle", "identifier", "name_display", "target_id_type", "active", "select", "show_expanded")
_LAYER = ("name", "influence", "mix_mode", "mute", "lock", "select", "show_expanded")
_GROUP = ("name", "color_set", "lock", "mute", "select", "show_expanded", "show_expanded_graph", "use_pin")
_CURVE = ("data_path", "array_index", "extrapolation", "auto_smoothing", "color_mode", "color",
          "hide", "is_valid", "lock", "mute", "select")


def _settings(block, keys):
    return {k: _value(getattr(block, k)) for k in keys if hasattr(block, k)}


def _finite(point):
    return all(isfinite(x) for x in (point["frame"], point["value"], point["amplitude"], point["back"],
                                     point["period"], *point["handle_left"], *point["handle_right"]))


def points(curve):
    """脱离 RNA，保留存储顺序和全部公开键属性。手柄是动作时间中的绝对坐标。"""
    rows = []
    for index, p in enumerate(checked(curve.keyframe_points)):
        row = _key(index, p, _POINT)
        if not _finite(row):
            raise QueryError("INVALID_RESULT", "关键帧含非有限数", index=index)
        rows.append(row)
    return rows


def _group(group):
    colors = _settings(group.colors, ("normal", "select", "active", "show_colored_constraints"))
    return _settings(group, _GROUP), colors


def _curve(curve, handle, exclude, blockers, seen):
    identity = (handle, curve.data_path, curve.array_index)
    if identity in seen:
        blockers.append("DUPLICATE_CURVE")
    seen.add(identity)
    if curve.modifiers:
        blockers.append("FCURVE_MODIFIERS")
    if curve.sampled_points:
        blockers.append("SAMPLED_POINTS")
    if curve.driver is not None:
        blockers.append("FCURVE_DRIVER")
    # 即使排除目标键，曲线自身的标识、顺序、组和外推设置仍受保护。
    return (_settings(curve, _CURVE), curve.group.name if curve.group else None,
            [m.type for m in checked(curve.modifiers)], len(curve.sampled_points), curve.driver is not None,
            None if identity in exclude else digest(points(curve)))


def _layout(action, exclude, blockers):
    slots = [_settings(s, _SLOT) for s in checked(action.slots)]
    handles = {s["handle"] for s in slots}
    if not handles or len(handles) != len(slots):
        blockers.append("INVALID_SLOT")
    layers, seen, bags = [], set(), set()
    if len(action.layers) != 1:
        blockers.append("ACTION_LAYOUT")
    for layer in checked(action.layers):
        strips = []
        if len(layer.strips) != 1:
            blockers.append("ACTION_LAYOUT")
        for strip in checked(layer.strips):
            channels = []
            if strip.type != "KEYFRAME":
                blockers.append("ACTION_LAYOUT")
            else:
                for bag in checked(strip.channelbags):
                    handle = bag.slot_handle
                    if handle not in handles or handle in bags:
                        blockers.append("INVALID_SLOT")
                    bags.add(handle)
                    groups = [_group(g) for g in checked(bag.groups)]
                    curves = [_curve(c, handle, exclude, blockers, seen) for c in checked(bag.fcurves)]
                    channels.append((handle, groups, curves))
            strips.append((strip.type, channels))
        layers.append((_settings(layer, _LAYER), strips))
    return slots, layers


def snapshot(action, exclude=()):
    """返回动作内容指纹与不可安全编辑的结构。exclude 中的三元组仅排除对应键集合。

    不含动作本身的名字、UID、用户数或文件身份。未启用手动范围时，动作首尾随键变化，
    不把派生的 frame_range 或 curve_frame_range 误判为外部修改。
    """
    blockers = []
    props = _properties(action)
    if props:
        blockers.append("ACTION_PROPERTIES")
    if action.asset_data is not None:
        blockers.append("ACTION_ASSET")
    markers = [(m.name, m.frame, m.select, _uid(m.camera)) for m in checked(action.pose_markers)]
    if markers:
        blockers.append("ACTION_MARKERS")
    manual = tuple(action.frame_range) if action.use_frame_range else None
    settings = (action.use_frame_range, manual, action.use_cyclic, props, markers, action.asset_data is not None)
    layout = _layout(action, set(exclude), blockers)
    return digest((settings, layout)), list(dict.fromkeys(blockers))


def _check_points(planned, actual):
    if len(actual) != len(planned):
        raise QueryError("CHANGE_MISMATCH", "副本关键帧总数不符")
    for index, (expected, result) in enumerate(checked(zip(planned, actual, strict=True))):
        for key in _POINT:
            if key in _HANDLES and expected[key + "_type"] in _RECALCULATED:
                continue
            if result[key] != expected[key]:
                raise QueryError("CHANGE_MISMATCH", "副本关键帧读回与计划不符", index=index, field=key)


def _writable(curve, planned_points):
    action = curve.id_data
    if (action.users or action.library or action.override_library or not action.is_editable or action.is_evaluated
            or curve.modifiers or curve.sampled_points or curve.driver is not None):
        raise QueryError("CHANGE_MISMATCH", "无法核准独立动作副本或目标曲线")
    previous = None
    for index, row in enumerate(checked(planned_points)):
        if (set(row) != set(_POINT) or any(len(row[k]) != 2 for k in _HANDLES) or not _finite(row)
                or previous is not None and row["frame"] <= previous):
            raise QueryError("INVALID_RESULT", "计划关键帧不完整、非有限或未严格递增", index=index)
        previous = row["frame"]


def _write_point(p, row):
    p.co = (row["frame"], row["value"])
    for name in _HANDLES:
        setattr(p, name, row[name])
    for name in _POINT_SETTINGS:
        setattr(p, name, row[name])


def insert_points(curve, planned_points):
    """只追加新线性键并排序，避免 update 重算已有键的自动手柄。逐字段核准所有旧键。"""
    _writable(curve, planned_points)
    original = points(curve)
    frames = {row["frame"] for row in original}
    new = [row for row in checked(planned_points) if row["frame"] not in frames]
    if (not new or any(row["interpolation"] != "LINEAR" for row in checked(planned_points))
            or [r for r in checked(planned_points) if r["frame"] in frames] != original):
        raise QueryError("CHANGE_MISMATCH", "插入计划未能保护全部原始线性键")
    curve.keyframe_points.add(len(new))
    for i, row in enumerate(checked(new), len(original)):
        _write_point(curve.keyframe_points[i], row)
    curve.keyframe_points.sort()
    written = points(curve)
    if digest([r for r in written if r["frame"] in frames]) != digest(original):
        raise QueryError("CHANGE_MISMATCH", "已有关键帧或手柄改变")
    _check_points(planned_points, written)
    for row in checked(new):
        if curve.evaluate(row["frame"]) != row["value"]:
            raise QueryError("CHANGE_MISMATCH", "新增关键帧求值不符", frame=row["frame"])
    return written


def patch_curve(curve, planned_points):
    """重写未挂接动作副本中的现有曲线。调用方先核准副本身份、通道范围和预检指纹。"""
    _writable(curve, planned_points)
    keys = curve.keyframe_points
    delta = len(planned_points) - len(keys)
    if delta > 0:
        keys.add(delta)
    else:
        for _ in checked(range(-delta)):
            keys.remove(keys[len(keys) - 1], fast=True)
    for p, row in checked(zip(curve.keyframe_points, planned_points, strict=True)):
        _write_point(p, row)
    curve.update()
    # 增减键及更新后不能复用旧键引用。允许自动手柄随新邻域重算，FREE 必须完全一致。
    written = points(curve)
    _check_points(planned_points, written)
    return written
