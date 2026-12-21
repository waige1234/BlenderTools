"""单条动作曲线上的时间平移。只处理快照，不读取宿主或修改输入。"""

from bisect import bisect_left
from copy import deepcopy
from struct import Struct

from ._core import QueryError, checked
from ._queries import _invalid


_MAX_FRAME = 1048574
_MAX_FLOAT = float.fromhex("0x1.fffffep127")
_FLOAT = Struct("!f")
# 工具的保守保护距离，单位为帧。选区端点仍按存储坐标精确比较。
_EPS = 1e-4
_HANDLES = ("handle_left", "handle_right")


def _single(x):
    return _FLOAT.unpack(_FLOAT.pack(x))[0]


def _frame(name, value):
    if type(value) not in (int, float) or not -_MAX_FRAME <= value <= _MAX_FRAME:
        _invalid(name, "动作帧须为 ±1048574 范围内的有限数")
    stored = _single(value)
    if (value and not stored) or abs(stored - value) > _EPS:
        _invalid(name, "单精度动作帧不能下溢为零或偏差超过 0.0001 帧")
    return stored


def validate_interval(start, end, destination, operation, include_start, include_end):
    """起止帧及目标起点转换为单精度。单帧区间需同时包含两端才能选中该键。"""
    a, b, dest = _frame("start", start), _frame("end", end), _frame("destination", destination)
    if start > end or (start != end and a == b):
        _invalid("end", "结束帧不能早于起始帧，不同端点须能在单精度下区分")
    if destination != start and dest == a:
        _invalid("destination", "不同起点须能在单精度下区分")
    if dest + (b-a) > _MAX_FRAME:
        _invalid("destination", "目标区间超出动作帧范围")
    if type(operation) is not str or operation not in ("COPY", "MOVE"):
        _invalid("operation", "须为 COPY 或 MOVE")
    for name, value in (("include_start", include_start), ("include_end", include_end)):
        if type(value) is not bool:
            _invalid(name, "是否包含端点须为布尔值")
    return dict(start=a, end=b, destination=dest, operation=operation,
                include_start=include_start, include_end=include_end)


def destination_end(spec):
    """计划和曲线采样共用与关键帧存储精度一致的目标终点。"""
    return _single(spec["destination"] + (spec["end"] - spec["start"]))


def _read(point, index):
    def valid(x):
        return type(x) in (int, float) and -_MAX_FLOAT <= x <= _MAX_FLOAT

    if (not isinstance(point, dict) or not valid(point.get("frame"))
            or abs(point["frame"]) > _MAX_FRAME or not valid(point.get("value"))
            or any(type(point.get(k)) not in (tuple, list) or len(point[k]) != 2
                   or not all(map(valid, point[k])) for k in _HANDLES)
            or any(k in point and not valid(point[k]) for k in ("amplitude", "back", "period"))):
        raise QueryError("INVALID_RESULT", "关键帧或手柄的坐标异常", index=index)
    return _single(point["frame"]), deepcopy(point)


def _inside(frame, a, b, spec):
    return ((frame > a or (frame == a and spec["include_start"]))
            and (frame < b or (frame == b and spec["include_end"])))


def _relation(a, b, dest, stop):
    if dest == a:
        return "SAME"
    if dest > b or stop < a:
        return "DISJOINT"
    if dest == b or stop == a:
        return "TOUCH"
    return "OVERLAP"


def _nearest(ordered, frame):
    index = bisect_left(ordered, frame)
    if index and (index == len(ordered) or frame - ordered[index-1] <= ordered[index] - frame):
        index -= 1
    return index


def arrange(points, spec, limit):
    """按快照选键，平移键和两侧手柄的横坐标。阻止时返回原副本及候选变化。

    目标区间沿用源端点开闭。每个保留键只计一次，报告最近的目标及对应源帧。
    即使在目标区间外，距新键不超过 0.0001 帧也可能发生碰撞。limit 只限制回传样例。
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 到 100 的整数")
    a, b, dest = spec["start"], spec["end"], spec["destination"]
    delta, stop = dest - a, destination_end(spec)
    relation = _relation(a, b, dest, stop)
    copy = spec["operation"] == "COPY"
    original, source, kept = [], [], []
    ordered, previous = True, None
    for index, point in enumerate(checked(points)):
        frame, row = _read(point, index)
        original.append(row)
        if previous is not None and frame <= previous:
            ordered = False
        previous = frame
        selected = _inside(frame, a, b, spec)
        if selected:
            source.append((frame, row))
        if copy or not selected:
            kept.append((frame, row))

    summary = dict(before_total=len(original), after_total=len(original), source_total=len(source),
                   relation=relation, delta=delta, destination_end=stop, tolerance=_EPS,
                   blockers=[], changed_count=0, changes=[], changes_truncated=False,
                   conflict_total=0, conflicts=[], conflicts_truncated=False, max_time_error=0.0)
    if not source or not delta:
        return summary, original

    blockers = summary["blockers"]
    if not ordered:
        blockers.append("UNSORTED_KEYS")
        source.sort(key=lambda pair: pair[0])
    if copy and relation == "OVERLAP":
        blockers.append("COPY_OVERLAP")

    # 先得到所有目标坐标，再对保留键检查，避免 MOVE 时拿已移动的键重复参与计算。
    targets, translated = [], []
    summary["max_time_error"] = abs((stop-dest) - (b-a))
    precision = (a < b and dest == stop) or summary["max_time_error"] > _EPS

    def shift(x):
        nonlocal precision
        raw = dest + (x-a)
        stored = _single(raw)
        error = abs((stored-x) - delta)
        summary["max_time_error"] = max(summary["max_time_error"], error)
        if error > _EPS or stored == x or (raw and not stored):
            precision = True
        return stored

    for frame, row in checked(source):
        target = shift(frame)
        # 大帧号附近即使绝对误差很小，舍入也可能把内部键推到排除的端点。
        if not _inside(target, dest, stop, spec):
            precision = True
        targets.append(target)
        moved = deepcopy(row)
        moved["frame"] = target
        for key in _HANDLES:
            x, y = row[key]
            moved[key] = [shift(x), y]
        translated.append(moved)
        if len(summary["changes"]) < limit:
            summary["changes"].append(dict(before=frame, after=target))
    summary.update(changed_count=len(source), changes_truncated=len(source) > limit)

    def conflict(kind, index, existing):
        summary["conflict_total"] += 1
        if len(summary["conflicts"]) < limit:
            target = targets[index]
            summary["conflicts"].append(dict(kind=kind, source_frame=source[index][0],
                                             target_frame=target, existing_frame=existing,
                                             endpoint=existing in (dest, stop), target_endpoint=target in (dest, stop)))

    for i in checked(range(1, len(targets))):
        if targets[i] - targets[i-1] <= _EPS:
            precision = True
            conflict("COLLAPSED" if targets[i] == targets[i-1] else "NEAR_TARGET", i, targets[i-1])
    if precision:
        blockers.append("TIME_PRECISION")
    for frame, _ in checked(kept):
        i = _nearest(targets, frame)
        distance = abs(targets[i] - frame)
        if distance <= _EPS:
            conflict("EXACT" if not distance else "NEAR", i, frame)
        elif _inside(frame, dest, stop, spec):
            conflict("OCCUPIED", i, frame)
    summary["conflicts_truncated"] = summary["conflict_total"] > limit
    if summary["conflict_total"]:
        blockers.append("KEY_CONFLICT")
    if blockers:
        return summary, original
    planned = [row for _, row in checked(kept)] + translated
    planned.sort(key=lambda row: row["frame"])
    summary["after_total"] = len(planned)
    return summary, planned
