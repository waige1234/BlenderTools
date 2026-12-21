"""原始 ID 的 NLA 轨道、条带及条带控制曲线。只读，不切换帧或进入微调模式。"""

from itertools import islice

from ._animation import owner_info, resolve_owner, validate_owner
from ._core import checked
from ._queries import _invalid, _options, _page, _ref
from ._shape_drivers import _slot


NLA_DEFAULT_FIELDS = {
    "nla_tracks": (
        "track_index", "name", "mute", "is_solo", "lock", "strip_total", "top_level_total",
        "frame_start", "frame_end",
    ),
    "nla_strips": (
        "track_index", "track", "path", "name", "type", "action", "slot", "frame_start", "frame_end",
        "action_frame_start", "action_frame_end", "blend_type", "extrapolation", "scale", "repeat",
        "use_reverse", "mute", "track_mute", "track_solo", "use_animated_time", "use_animated_influence",
        "influence", "fcurve_total",
    ),
}
NLA_FIELDS = {
    "nla_tracks": NLA_DEFAULT_FIELDS["nla_tracks"] + ("active", "select"),
    "nla_strips": NLA_DEFAULT_FIELDS["nla_strips"] + (
        "active", "select", "blend_in", "blend_out", "use_auto_blend", "strip_time",
        "use_animated_time_cyclic", "use_sync_length", "modifier_total", "fcurves", "fcurves_truncated",
    ),
}


def _track_strips(track):
    # 一层一个迭代器。返回路径副本，不把整棵树或后续行留在当前页。
    stack = [enumerate(checked(track.strips))]
    path = []
    while stack:
        pair = next(stack[-1], None)
        if pair is None:
            stack.pop()
            if path:
                path.pop()
            continue
        index, strip = pair
        yield [*path, index], strip
        if strip.type == "META":
            path.append(index)
            stack.append(enumerate(checked(strip.strips)))


def iter_strips(ad):
    """依轨道原顺序和条带前序遍历，返回轨道索引、轨道、从顶层开始的索引路径、条带。"""
    if ad is not None:
        for index, track in enumerate(checked(ad.nla_tracks)):
            for path, strip in _track_strips(track):
                yield index, track, path, strip


def _binding(name, uid, owner):
    _, scene, _, obj, block = resolve_owner(name, uid, owner)
    ad = getattr(block, "animation_data", None)
    return owner_info(scene, obj, block, owner), ad


def nla_tracks(*, name=None, uid=None, owner="OBJECT", offset=0, limit=10, fields=None):
    """按原顺序分页读取 NLA 轨道。owner 可为 OBJECT、DATA、SHAPE_KEYS，无绑定返回空页。

    track_index 从零开始。strip_total 包括 META 本身和所有子条带，top_level_total 只计顶层。
    轨道范围取顶层条带的最早开始帧和最晚结束帧，空轨道为 null。静音和独奏保留各自原值。
    顶层 action 与 slot 指当前绑定，不代表轨道上的动作。查询不创建动画数据或切换帧。
    """
    validate_owner(name, uid, owner)
    keys = _options("nla_tracks", limit, fields, offset)

    def read():
        info, ad = _binding(name, uid, owner)
        tracks = ad.nla_tracks if ad is not None else ()
        page = []
        total = 0
        for index, track in enumerate(checked(tracks)):
            visible = offset <= index < offset + limit
            count, start, end = 0, None, None
            for path, strip in _track_strips(track):
                count += 1
                if visible and len(path) == 1:
                    if "frame_start" in keys:
                        start = strip.frame_start if start is None else min(start, strip.frame_start)
                    if "frame_end" in keys:
                        end = strip.frame_end if end is None else max(end, strip.frame_end)
            total += count
            if visible:
                values = dict(track_index=index, strip_total=count, top_level_total=len(track.strips),
                              frame_start=start, frame_end=end)
                page.append({k: values[k] if k in values else getattr(track, k) for k in keys})
        return dict(info, track_total=len(tracks), strip_total=total,
                    **_page(range(len(tracks)), offset, limit, lambda i: page[i - offset]))

    return read


def _control(index, curve):
    return dict(index=index, data_path=curve.data_path, array_index=curve.array_index,
                keyframe_total=len(curve.keyframe_points), sampled_total=len(curve.sampled_points),
                modifier_total=len(curve.modifiers), mute=curve.mute, extrapolation=curve.extrapolation)


def _row(index, track, path, strip, keys, limit):
    values = dict(track_index=index, path=path)
    for key in keys:
        if key in values:
            continue
        if key == "track":
            values[key] = track.name
        elif key == "track_mute":
            values[key] = track.mute
        elif key == "track_solo":
            values[key] = track.is_solo
        elif key == "action":
            values[key] = _ref(strip.action)
        elif key == "slot":
            values[key] = _slot(strip)
        elif key == "modifier_total":
            values[key] = len(strip.modifiers)
        elif key == "fcurve_total":
            values[key] = len(strip.fcurves)
        elif key == "fcurves_truncated":
            values[key] = len(strip.fcurves) > limit
        elif key == "fcurves":
            values[key] = [_control(i, curve) for i, curve in enumerate(islice(checked(strip.fcurves), limit))]
        else:
            values[key] = getattr(strip, key)
    return {k: values[k] for k in keys}


def nla_strips(*, name=None, uid=None, owner="OBJECT", track_index=None, offset=0, limit=10, fields=None):
    """按轨道分页读取 NLA 条带。owner 可为 OBJECT、DATA、SHAPE_KEYS。track_index 从零开始。

    META 先列自身，再列子条带。path 是从顶层开始的索引列表。track_total 和 strip_total
    始终按整个绑定统计，total 计筛选结果，未匹配时返回空页。行内 action、slot 属于条带。
    frame_start/end 为条带帧，action_frame_start/end 为动作帧。原始 influence、strip_time
    不代表最终混合贡献或映射结果。fcurves 只列条带控制曲线，受 limit 限制并附总数和截断标记。
    """
    validate_owner(name, uid, owner)
    if track_index is not None and (type(track_index) is not int or track_index < 0):
        _invalid("track_index", "轨道索引须为非负整数")
    keys = _options("nla_strips", limit, fields, offset)
    if "fcurves" in keys:
        keys += tuple(k for k in ("fcurve_total", "fcurves_truncated") if k not in keys)

    def read():
        info, ad = _binding(name, uid, owner)
        page = []
        total = matched = 0
        for index, track, path, strip in iter_strips(ad):
            total += 1
            if track_index is None or track_index == index:
                if offset <= matched < offset + limit:
                    page.append(_row(index, track, path, strip, keys, limit))
                matched += 1
        return dict(info, track_total=len(ad.nla_tracks) if ad is not None else 0, strip_total=total,
                    track_index=track_index, **_page(range(matched), offset, limit, lambda i: page[i - offset]))

    return read
