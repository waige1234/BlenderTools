"""按动作、槽、图层和条带只读定位 FCurve。采样使用动作时间，不切换场景帧。"""

from itertools import islice
from math import isfinite

from ._animation import require_slot, resolve_action, validate_handle
from ._core import QueryError, checked
from ._plans import _validate_uid
from ._queries import _invalid, _options, _page, _ref, _text


_CURVE_ID = ("layer_index", "layer", "strip_index", "slot_handle", "index", "data_path", "array_index")
CURVE_DEFAULT_FIELDS = {
    "fcurves": (*_CURVE_ID, "keyframe_total", "sampled_total", "keyframe_range", "modifier_total",
                "modifiers", "modifiers_truncated", "mute", "extrapolation", "samples"),
    "keyframes": ("index", "frame", "value", "interpolation", "easing", "type", "handle_left",
                  "handle_right", "handle_left_type", "handle_right_type"),
}
CURVE_FIELDS = {
    "fcurves": (*CURVE_DEFAULT_FIELDS["fcurves"], "sampled_range", "is_valid", "lock", "group"),
    "keyframes": (*CURVE_DEFAULT_FIELDS["keyframes"], "amplitude", "back", "period",
                  "select_control_point", "select_left_handle", "select_right_handle"),
}


def _index(key, value):
    if value is not None and (type(value) is not int or value < 0):
        _invalid(key, "索引须为非负整数")


def _filters(action_uid, slot_handle, data_path, array_index, *, exact=False):
    _validate_uid("action_uid", action_uid)
    if exact:
        for key, value in (("slot_handle", slot_handle), ("data_path", data_path), ("array_index", array_index)):
            if value is None:
                _invalid(key, "须指定完整曲线标识")
    if slot_handle is not None:
        validate_handle(slot_handle)
    _text("data_path", data_path)
    if data_path is not None:
        if "\0" in data_path:
            _invalid("data_path", "属性路径不能包含空字符")
        try:
            data_path.encode("utf-8")
        except UnicodeEncodeError:
            _invalid("data_path", "属性路径须可编码为 UTF-8")
    _index("array_index", array_index)


def _times(frames):
    if frames is None:
        return ()
    if type(frames) not in (tuple, list) or not 1 <= len(frames) <= 100:
        _invalid("frames", "须提供 1 至 100 个动作帧组成的列表或元组")
    bound = float.fromhex("0x1.fffffep127")
    if any(type(x) not in (int, float) or not -bound <= x <= bound for x in checked(frames)):
        _invalid("frames", "动作帧须为单精度范围内的有限数")
    return tuple(map(float, frames))


def _curves(action, slot_handle, data_path, array_index, layer_index=None, strip_index=None):
    if slot_handle is not None:
        require_slot(action, slot_handle)
    for li, layer in enumerate(checked(action.layers)):
        if layer_index is not None and li != layer_index:
            continue
        for si, strip in enumerate(checked(layer.strips)):
            if strip_index is not None and si != strip_index:
                continue
            # 仅读取实际存在的通道包，不对空槽调用创建接口。
            for bag in checked(getattr(strip, "channelbags", ())):
                if slot_handle is not None and bag.slot_handle != slot_handle:
                    continue
                for i, curve in enumerate(checked(bag.fcurves)):
                    if data_path is not None and curve.data_path != data_path:
                        continue
                    if array_index is not None and curve.array_index != array_index:
                        continue
                    identity = dict(layer_index=li, layer=layer.name, strip_index=si, slot_handle=bag.slot_handle,
                                    index=i, data_path=curve.data_path, array_index=curve.array_index)
                    yield identity, curve


def _range(points):
    # 不调用 update 排序或重算手柄，允许检查尚未排序的原始点。
    if not len(points):
        return None
    low, high = float("inf"), float("-inf")
    for point in checked(points):
        frame = point.co[0]
        if not isfinite(frame):
            raise QueryError("INVALID_RESULT", "曲线的帧坐标不是有限数")
        low, high = min(low, frame), max(high, frame)
    return [low, high]


def _curve(identity, curve, keys, times, limit):
    row = {}
    for key in keys:
        if key in identity:
            row[key] = identity[key]
        elif key == "keyframe_total":
            row[key] = len(curve.keyframe_points)
        elif key == "sampled_total":
            row[key] = len(curve.sampled_points)
        elif key == "keyframe_range":
            row[key] = _range(curve.keyframe_points)
        elif key == "sampled_range":
            row[key] = _range(curve.sampled_points)
        elif key == "modifier_total":
            row[key] = len(curve.modifiers)
        elif key == "modifiers":
            row[key] = [m.type for m in islice(checked(curve.modifiers), limit)]
        elif key == "modifiers_truncated":
            row[key] = len(curve.modifiers) > limit
        elif key == "group":
            row[key] = curve.group.name if curve.group else None
        elif key == "samples":
            row[key] = [dict(frame=x, value=curve.evaluate(x)) for x in checked(times)]
        else:
            row[key] = getattr(curve, key)
    return row


def fcurves(*, action_uid, slot_handle=None, data_path=None, array_index=None,
            frames=None, offset=0, limit=10, fields=None):
    """分页检查指定动作的原始曲线，可按槽句柄、精确属性路径及数组索引独立筛选。

    按图层、条带、通道包和曲线的存储顺序返回。index 是包内序号。keyframe_range 为键的
    最小和最大动作帧，无键时为 None。sampled_total 统计曲线已存储的采样点。modifiers 列出
    前 limit 个修改器类型。frames 可给 1 至 100 个单精度范围内的有限动作帧，支持小数与重复。
    samples 仅对本页按输入顺序调用 FCurve.evaluate，未给帧时为空。省略此字段可跳过求值。
    不切换场景帧。单条曲线采样不代表槽绑定、NLA 混合或约束后的最终姿势。
    """
    _filters(action_uid, slot_handle, data_path, array_index)
    times = _times(frames)
    keys = _options("fcurves", limit, fields, offset)
    if "modifiers" in keys:
        keys += tuple(k for k in ("modifier_total", "modifiers_truncated") if k not in keys)

    def read():
        action = resolve_action(action_uid)
        page, total = [], 0
        for item in _curves(action, slot_handle, data_path, array_index):
            if offset <= total < offset + limit:
                page.append(item)
            total += 1
        result = _page(range(total), offset, limit, lambda i: _curve(*page[i - offset], keys, times, limit))
        return dict(action_uid=action_uid, action=_ref(action), slot_handle=slot_handle, time_basis="ACTION",
                    **result)

    return read


def _key(index, point, keys):
    row = {}
    for key in keys:
        if key == "index":
            row[key] = index
        elif key in ("frame", "value"):
            row[key] = point.co[0 if key == "frame" else 1]
        elif key in ("handle_left", "handle_right"):
            row[key] = list(getattr(point, key))
        else:
            row[key] = getattr(point, key)
    return row


def keyframes(*, action_uid, slot_handle, data_path, array_index, layer_index=None,
              strip_index=None, offset=0, limit=10, fields=None):
    """按槽、精确属性路径和数组索引定位一条动作曲线，按存储顺序分页读取原始关键帧。

    同路径同分量跨层或条带重名时可指定从零开始的 layer_index 和 strip_index。
    找不到曲线返回 FCURVE_NOT_FOUND，多条匹配返回 AMBIGUOUS_FCURVE。顶层 index 为包内
    曲线序号，行 index 为键序号。frame 和手柄横坐标均为动作时间。仅有采样点的曲线可有
    sampled_total 而没有关键帧，不转换或重算手柄。
    """
    _filters(action_uid, slot_handle, data_path, array_index, exact=True)
    _index("layer_index", layer_index)
    _index("strip_index", strip_index)
    keys = _options("keyframes", limit, fields, offset)

    def read():
        action = resolve_action(action_uid)
        matches = _curves(action, slot_handle, data_path, array_index, layer_index, strip_index)
        match = next(matches, None)
        if match is None:
            raise QueryError("FCURVE_NOT_FOUND", "指定槽及路径下没有匹配的曲线")
        if next(matches, None) is not None:
            raise QueryError("AMBIGUOUS_FCURVE", "曲线不唯一，请核对图层和条带序号")
        identity, curve = match
        points = curve.keyframe_points
        result = _page(range(len(points)), offset, limit, lambda i: _key(i, points[i], keys))
        return dict(action_uid=action_uid, action=_ref(action), time_basis="ACTION",
                    sampled_total=len(curve.sampled_points), **identity, **result)

    return read
