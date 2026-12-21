"""按原始顶层动作条带计算时间。静音、轨道选择和最终混合由使用者另行判定。"""

from math import floor, fmod, isclose, isfinite

from ._animation import owner_info, resolve_owner, validate_owner
from ._core import QueryError, checked
from ._queries import _invalid, _page, _ref
from ._shape_drivers import _slot


def _time(name, value):
    bound = float.fromhex("0x1.fffffep127")
    if type(value) not in (int, float) or not -bound <= value <= bound:
        _invalid(name, "须为单精度范围内的有限帧数")
    return float(value)


def _mode(strip):
    if not strip.use_animated_time:
        return "LINEAR"
    return "ANIMATED_CYCLIC" if strip.use_animated_time_cyclic else "ANIMATED"


def _layout_error(strip):
    start, end = strip.frame_start, strip.frame_end
    a, b = strip.action_frame_start, strip.action_frame_end
    if not all(map(isfinite, (start, end, a, b, strip.scale, strip.repeat))):
        raise QueryError("INVALID_RESULT", "条带时间设置含非有限数值")
    if start >= end:
        return "INVALID_STRIP_RANGE"
    if strip.use_animated_time and not strip.use_animated_time_cyclic:
        return None
    if a >= b:
        return "INVALID_ACTION_RANGE"
    if not strip.use_animated_time:
        if strip.scale <= 0 or strip.repeat <= 0:
            return "INVALID_SCALE_REPEAT"
        # 原始起止帧可与 scale、repeat 独立改写。矛盾时不能保证周期数和端点。
        if not isclose(end, start + (b-a)*strip.scale*strip.repeat, rel_tol=2e-7, abs_tol=1e-5):
            return "INCONSISTENT_DURATION"


def _animated(strip, frame):
    curves = [c for c in checked(strip.fcurves) if c.data_path == "strip_time" and c.array_index == 0]
    if len(curves) != 1:
        return None, "AMBIGUOUS_TIME_CURVE" if curves else "MISSING_TIME_CURVE"
    curve = curves[0]
    group = getattr(curve, "group", None)
    if curve.mute or (group and group.mute) or not curve.is_valid or curve.driver is not None or curve.is_empty:
        return None, "UNSUPPORTED_TIME_CURVE"
    value = curve.evaluate(frame)
    if not isfinite(value):
        raise QueryError("INVALID_RESULT", "条带时间控制曲线返回非有限数值")
    if strip.use_animated_time_cyclic:
        start = strip.action_frame_start
        value = fmod(value - start, strip.action_frame_end - start)
    return value, None


def _linear(strip, frame):
    a, b = strip.action_frame_start, strip.action_frame_end
    period = (b-a) * strip.scale
    # 完整重复的最后一帧归前一周期末端，内部接点归下一周期首端。
    if frame == strip.frame_end and strip.repeat == floor(strip.repeat):
        return (a if strip.use_reverse else b), int(strip.repeat) - 1
    elapsed = frame - strip.frame_start
    # 先按场景帧检查精确接点。非整数周期先减起点再取余可能落到上一周期尾部。
    nearest = round(elapsed / period)
    if 0 < nearest < strip.repeat and frame == strip.frame_start + nearest * period:
        return (b if strip.use_reverse else a), nearest
    cycle, remainder = divmod(elapsed, period)
    phase = remainder / strip.scale
    return (b - phase if strip.use_reverse else a + phase), int(cycle)


def map_time(strip, frame):
    """只计算单条 CLIP 的时间映射。held 表示因该条带的延伸设置而采样边界。"""
    start, end = strip.frame_start, strip.frame_end
    region = "BEFORE" if frame < start else "AFTER" if frame > end else "INSIDE"
    sample = min(end, max(start, frame))
    held = region != "INSIDE" and (strip.extrapolation == "HOLD"
                                   or region == "AFTER" and strip.extrapolation == "HOLD_FORWARD")
    reason = _layout_error(strip)
    value = cycle = None
    if region != "INSIDE" and not held:
        sample, reason = None, "OUTSIDE"
    elif not reason:
        if strip.use_animated_time:
            value, reason = _animated(strip, sample)
        else:
            value, cycle = _linear(strip, sample)
    return dict(scene_frame=frame, sample_frame=sample, action_frame=value, cycle=cycle,
                region=region, held=held, mode=_mode(strip), reason=reason)


def _inverse(strip, value, offset, limit):
    """普通条带每周期至多一个候选。按周期直接分页，不展开所有重复次数。"""
    reason = _layout_error(strip)
    if reason or strip.use_animated_time:
        return dict(action_frame=value, status="UNSUPPORTED", reason=reason or "ANIMATED_TIME",
                    total=None, offset=offset, limit=limit, items=[], next_offset=None, truncated=False)
    a, b = strip.action_frame_start, strip.action_frame_end
    first, last = (b, a) if strip.use_reverse else (a, b)
    whole = floor(strip.repeat)
    partial = strip.repeat > whole
    period = (b-a)*strip.scale
    count, at_end = 0, False
    if not a <= value <= b:
        reason = "OUTSIDE_ACTION"
    elif value == last:
        if not partial:
            count, at_end = 1, True
    else:
        count = whole
        if partial:
            tail, _ = _linear(strip, strip.frame_end)
            if (value >= tail if strip.use_reverse else value <= tail):
                count += 1
                at_end = value == tail

    def scene_time(cycle):
        if at_end and cycle == count - 1:
            return strip.frame_end
        return strip.frame_start + cycle * period + abs(value - first)*strip.scale

    # 条带帧范围可能经单精度舍入。最后一项不能落到结束帧以外或冒充尾端。
    if count and not at_end and scene_time(count - 1) >= strip.frame_end:
        count -= 1
    status = "MULTIPLE" if count > 1 else "UNIQUE" if count else "NONE"
    if not count and reason is None:
        reason = "UNREACHED_PHASE"
    return dict(action_frame=value, status=status, reason=reason,
                **_page(range(count), offset, limit, scene_time))


def nla_time(*, track_index, strip_index, frames=None, action_frame=None, name=None, uid=None,
             owner="OBJECT", limit=10, offset=0):
    """读取顶层 CLIP 的场景帧到动作帧映射。轨道与条带索引从零开始，owner 可为 OBJECT、DATA、SHAPE_KEYS。

    frames 为 1 至 100 个场景帧，默认当前帧含子帧，保持输入次序。仅按该条带判断延伸，
    不判断静音、相邻条带或最终混合贡献。普通映射 cycle 从零开始，内部周期接点归下一周期，
    完整重复末帧归最后一周期末端。动画时间直接读 strip_time 控制曲线，不再叠加普通映射。
    时间循环按控制值减动作起点后取带符号余数，不加回起点。暂不支持场景时间重映射。
    指定 action_frame 时 inverse 只统计条带内部解，含起止帧，不计外部保持。offset、limit
    仅对逆查分页。动画时间不作通用逆查，status 为 UNSUPPORTED。查询不切帧、不创建曲线。
    """
    validate_owner(name, uid, owner)
    for key, index in (("track_index", track_index), ("strip_index", strip_index), ("offset", offset)):
        if type(index) is not int or index < 0:
            _invalid(key, "须为非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 至 100 的整数")
    if frames is not None:
        if type(frames) not in (list, tuple) or not 1 <= len(frames) <= 100:
            _invalid("frames", "须提供 1 至 100 个场景帧")
        frames = tuple(_time("frames", f) for f in checked(frames))
    if action_frame is not None:
        action_frame = _time("action_frame", action_frame)

    def read():
        _, scene, _, obj, block = resolve_owner(name, uid, owner)
        if scene.render.frame_map_old != scene.render.frame_map_new:
            raise QueryError("TIME_REMAP", "暂不支持场景时间重映射")
        ad = getattr(block, "animation_data", None)
        if ad is None or track_index >= len(ad.nla_tracks):
            raise QueryError("TRACK_NOT_FOUND", "没有指定的 NLA 轨道", track_index=track_index)
        track = ad.nla_tracks[track_index]
        if strip_index >= len(track.strips):
            raise QueryError("STRIP_NOT_FOUND", "没有指定的顶层条带", strip_index=strip_index)
        strip = track.strips[strip_index]
        if strip.type != "CLIP":
            raise QueryError("UNSUPPORTED_STRIP", "仅支持顶层 CLIP 条带", type=strip.type)
        current = scene.frame_current + scene.frame_subframe
        times = frames if frames is not None else (current,)
        rows = [map_time(strip, t) for t in checked(times)]
        inverse = None if action_frame is None else _inverse(strip, action_frame, offset, limit)
        return dict(owner_info(scene, obj, block, owner), track_index=track_index, track=track.name,
                    strip_index=strip_index, strip=strip.name, strip_action=_ref(strip.action), strip_slot=_slot(strip),
                    frame_start=strip.frame_start, frame_end=strip.frame_end, action_frame_start=strip.action_frame_start,
                    action_frame_end=strip.action_frame_end, extrapolation=strip.extrapolation,
                    use_reverse=strip.use_reverse, scale=strip.scale, repeat=strip.repeat,
                    use_animated_time=strip.use_animated_time, use_animated_time_cyclic=strip.use_animated_time_cyclic,
                    current_frame=current, total=len(rows), items=rows, inverse=inverse)

    return read
