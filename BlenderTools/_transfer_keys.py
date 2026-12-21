"""跨角色动作传递的源键网格与整条目标曲线替换。输入和输出均为普通 Python 值。"""

from copy import deepcopy

from ._core import QueryError, check_time, checked
from ._keyframe_data import _POINT
from ._keyframe_values import _EPS, _MAX_FLOAT, _MAX_FRAME, _read, _single


_FIELDS = frozenset(_POINT)
_SELECTION = ("select_control_point", "select_left_handle", "select_right_handle")
_ENUMS = ("type", "interpolation", "easing", "handle_left_type", "handle_right_type")


def _stored(x):
    if type(x) not in (int, float) or not -_MAX_FLOAT <= x <= _MAX_FLOAT:
        return None
    value = _single(x)
    if x and value == 0:
        return None
    return value


def _valid(point):
    if type(point) is not dict or point.keys() != _FIELDS:
        return False
    if any(type(point[k]) is not bool for k in _SELECTION):
        return False
    if any(type(point[k]) is not str or not point[k] for k in _ENUMS):
        return False
    try:
        _read(point, 0)  # 与区间编辑共用坐标、手柄和缓动参数检查。
    except QueryError as exc:
        if exc.code != "INVALID_RESULT":
            raise
        return False
    return _stored(point["frame"]) is not None and _stored(point["value"]) is not None


def _frames(raw, blockers):
    result = []
    previous = None
    for value in checked(raw):
        frame = _stored(value)
        if frame is None or abs(value) > _MAX_FRAME or abs(frame - value) > _EPS:
            blockers.append("TIME_PRECISION")
            return []
        if previous is not None and (value - previous <= _EPS or frame - result[-1] <= _EPS):
            blockers.append("TIME_PRECISION")
            return []
        result.append(frame)
        previous = value
    return result


def grid(point_lists):
    """所有源曲线必须各含至少两个 LINEAR 键，时间一一相同，间隔严格大于 0.0001 帧。"""
    check_time()
    if not point_lists:
        return [], ["SOURCE_KEYS"]
    blockers = []
    reference = frames = None
    for points in checked(point_lists):
        if len(points) < 2:
            blockers.append("SOURCE_KEYS")
        times = []
        for point in checked(points):
            if not _valid(point):
                blockers.append("INVALID_SOURCE_KEY")
                continue
            if point["interpolation"] != "LINEAR":
                blockers.append("NON_LINEAR_SOURCE")
            times.append(point["frame"])
        if len(times) != len(points):
            continue
        stored = _frames(times, blockers)
        if reference is None:
            reference, frames = times, stored
        elif times != reference:
            blockers.append("SOURCE_GRID_MISMATCH")
    return ([] if blockers else frames), list(dict.fromkeys(blockers))


def build(frames, values, original):
    """按目标单值生成整条曲线，区间外的旧键也会被替换。失败时不返回可写的部分计划。

    同帧优先继承目标原键的类型、选择和缓动设置。新增时刻取目标首键为模板。
    有变化时统一 LINEAR 和双 VECTOR。完全等价时保留原始手柄和所有设置。
    """
    check_time()
    blockers = []
    if not original:
        blockers.append("TARGET_KEYS")
    templates = {}
    for point in checked(original):
        if not _valid(point):
            blockers.append("INVALID_TARGET_KEY")
        else:
            templates.setdefault(_single(point["frame"]), point)
    if len(frames) < 2 or len(frames) != len(values):
        blockers.append("INVALID_TRANSFER_GRID")
    times = _frames(frames, blockers)
    stored = [_stored(value) for value in checked(values)]
    if None in stored:
        blockers.append("VALUE_PRECISION")
    if blockers:
        return [], list(dict.fromkeys(blockers))

    if len(original) == len(times) and all(
        point["interpolation"] == "LINEAR"
        and _single(point["frame"]) == frame and _single(point["value"]) == value
        for point, frame, value in checked(zip(original, times, stored, strict=True))
    ):
        return [deepcopy(point) for point in checked(original)], []

    planned = []
    for frame, value in checked(zip(times, stored, strict=True)):
        row = deepcopy(templates.get(frame, original[0]))
        # VECTOR 坐标由副本的 FCurve.update() 按新邻域重新计算，不继承旧曲线的绝对手柄。
        row.update(frame=frame, value=value, interpolation="LINEAR",
                   handle_left_type="VECTOR", handle_right_type="VECTOR",
                   handle_left=[frame, value], handle_right=[frame, value])
        planned.append(row)
    return planned, []
