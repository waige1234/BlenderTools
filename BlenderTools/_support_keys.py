"""支撑区间的保护时刻、线性采样与增量键。只处理脱离宿主的快照。"""

from bisect import bisect_left
from copy import deepcopy
from operator import itemgetter

from ._core import check_time, checked
from ._transfer_keys import _frames, _stored, _valid


_MAX_SAMPLES = 4096
_time = itemgetter("frame")


def _curve(points, side, blockers):
    if not isinstance(points, (tuple, list)) or len(points) < 2:
        blockers.append(side + "_KEYS")
        return []
    raw = []
    for point in checked(points):
        if not _valid(point):
            blockers.append("INVALID_" + side + "_KEY")
            return []
        if point["interpolation"] != "LINEAR":
            blockers.append("NON_LINEAR_" + side)
            return []
        raw.append(point["frame"])
    return _frames(raw, blockers)


def schedule(source, target, start, end, subdivisions):
    """两端每条曲线须在起止时刻有键。并集中的每两个相邻时刻之间再等分。

    返回保护时刻、内部采样时刻和阻止码。保护时刻与采样时刻合计至多 4096 个。
    """
    check_time()
    if (type(subdivisions) is not int or not 2 <= subdivisions <= 16
            or _stored(start) is None or _stored(end) is None or start >= end):
        return [], [], ["INVALID_SUPPORT_GRID"]
    blockers, anchors = [], set()
    for side, channels in (("SOURCE", source), ("TARGET", target)):
        if not isinstance(channels, dict) or not channels:
            blockers.append(side + "_KEYS")
            continue
        for points in checked(channels.values()):
            frames = _curve(points, side, blockers)
            if not frames:
                continue
            if start not in frames or end not in frames:
                blockers.append("MISSING_BOUNDARY_KEY")
                continue
            # 同一时刻的多个通道共用保护点，不能合并单精度存储后才重合的不同原时刻。
            for row, frame in checked(zip(points, frames, strict=True)):
                if start <= frame <= end:
                    anchors.add(row["frame"])
                    if (len(anchors) - 1) * subdivisions + 1 > _MAX_SAMPLES:
                        return [], [], ["SAMPLE_LIMIT"]
    ordered = _frames(sorted(anchors), blockers)
    if blockers:
        return [], [], list(dict.fromkeys(blockers))

    raw = [ordered[0]]
    for a, b in checked(zip(ordered, ordered[1:])):
        raw.extend(a + (b - a) * i / subdivisions for i in range(1, subdivisions))
        raw.append(b)
    times = _frames(raw, blockers)
    if blockers:
        return [], [], blockers
    return ordered, [t for i, t in enumerate(times) if i % subdivisions], []


def evaluate(points, frame):
    """对已核准的 LINEAR 键按动作时间求值，区间外采用常量外推。"""
    check_time()
    i = bisect_left(points, frame, key=_time)
    if i == len(points):
        return points[-1]["value"]
    right = points[i]
    if not i or right["frame"] == frame:
        return right["value"]
    left = points[i - 1]
    factor = (frame - left["frame"]) / (right["frame"] - left["frame"])
    return left["value"] + factor * (right["value"] - left["value"])


def insert(original, additions):
    """保留全部旧键，在原曲线内部补入未选中的线性键。任何碰撞都阻止整条曲线。"""
    check_time()
    blockers = []
    frames = _curve(original, "TARGET", blockers)
    if blockers:
        return [], blockers
    if not isinstance(additions, dict):
        return [], ["INVALID_SUPPORT_GRID"]
    if len(additions) > _MAX_SAMPLES:
        return [], ["SAMPLE_LIMIT"]
    new = []
    for time, raw in checked(additions.items()):
        frame, value = _stored(time), _stored(raw)
        if frame is None:
            return [], ["TIME_PRECISION"]
        if value is None:
            return [], ["VALUE_PRECISION"]
        if frame < frames[0] or frame > frames[-1]:
            return [], ["OUTSIDE_CURVE"]
        row = deepcopy(original[0])
        row.update(frame=frame, value=value, type="KEYFRAME", interpolation="LINEAR",
                   handle_left_type="VECTOR", handle_right_type="VECTOR",
                   handle_left=[frame, value], handle_right=[frame, value],
                   select_control_point=False, select_left_handle=False, select_right_handle=False)
        new.append(row)

    # 在原始时间与实际单精度时间上分别保护新增键和保留键之间的最小间距。
    _frames(sorted([p["frame"] for p in checked(original)] + list(additions)), blockers)
    if blockers:
        return [], blockers
    return sorted([deepcopy(p) for p in checked(original)] + new, key=_time), []
