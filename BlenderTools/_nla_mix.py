"""原始 NLA 轨道的标量通道模型。当前依赖图只读一次，不切换到请求的场景帧。"""

from math import isfinite

from ._animation import owner_info, resolve_owner, validate_owner
from ._core import QueryError, checked
from ._fcurves import _curves
from ._nla_time import _time, map_time
from ._queries import _invalid, _ref


_CHANNELS = ("location", "rotation_euler", "scale")
_BLEND_TYPES = ("REPLACE", "ADD", "SUBTRACT", "MULTIPLY")
_MAX_FLOAT = float.fromhex("0x1.fffffep127")


def _channel(obj, path):
    """只认公开的局部向量和宿主转义的姿势路径，不执行任意表达式。"""
    if path in _CHANNELS:
        return obj, path
    prefix, _, prop = path.rpartition(".")
    if prop in _CHANNELS and obj.type == "ARMATURE" and obj.pose:
        for p in checked(obj.pose.bones):
            if p.path_from_id() == prefix:
                return p, prop
    return None, None


def _muted(curve):
    return curve.mute or (curve.group is not None and curve.group.mute)


def _curve(strip, path, index):
    action, slot = strip.action, strip.action_slot
    if action is None:
        return None, "MISSING_ACTION"
    if slot is None or slot.target_id_type != "OBJECT" or not any(s == slot for s in checked(action.slots)):
        return None, "INVALID_SLOT"
    if (len(action.layers) != 1 or len(action.layers[0].strips) != 1
            or action.layers[0].strips[0].type != "KEYFRAME"):
        return None, "ACTION_LAYOUT"
    matches = _curves(action, slot.handle, path, index)
    match = next(matches, None)
    if match is None:
        return None, None
    if next(matches, None) is not None:
        return None, "AMBIGUOUS_FCURVE"
    curve = match[1]
    if _muted(curve) or curve.is_empty:
        return None, None
    if not curve.is_valid or curve.driver is not None:
        return None, "INVALID_FCURVE"
    return curve, None


def _tracks(ad, path, index, reasons):
    # 独奏优先于轨道静音。条带静音在按时间确定唯一候选后才判断，不能让邻居跨过它延伸。
    solo = any(t.is_solo for t in checked(ad.nla_tracks))
    if ad.action and not solo:
        reasons.append("ACTIVE_ACTION")
    tracks, bound = [], False
    for ti, track in enumerate(checked(ad.nla_tracks)):
        enabled = track.is_solo if solo else not track.mute
        if not enabled:
            continue
        entries = []
        for si, strip in enumerate(checked(track.strips)):
            if entries and entries[-1][1].frame_end > strip.frame_start:
                reasons.append("OVERLAPPING_STRIPS")
            if strip.type == "CLIP":
                curve, issue = _curve(strip, path, index)
            else:
                curve, issue = None, "UNSUPPORTED_STRIP"
            # 即使条带在指定帧没有影响，启用轨道上的通道仍有 RNA 默认底值。
            bound |= curve is not None
            entries.append((si, strip, curve, issue))
        if entries:
            tracks.append((ti, track, entries))
    return tracks, bound


def _candidate(entries, frame):
    """同轨端点相接时左侧优先。间隙仅检查前一条的延伸，第一条允许向前保持。"""
    previous = None
    for entry in checked(entries):
        strip = entry[1]
        if frame < strip.frame_start:
            return previous or entry
        if frame <= strip.frame_end:
            return entry
        previous = entry
    return previous


def _weight(strip, frame):
    if strip.use_animated_influence:
        controls = [c for c in checked(strip.fcurves) if c.data_path == "influence" and c.array_index == 0]
        if len(controls) != 1:
            return None, "AMBIGUOUS_INFLUENCE_CURVE" if controls else "MISSING_INFLUENCE_CURVE"
        curve = controls[0]
        if _muted(curve) or not curve.is_valid or curve.is_empty or curve.driver is not None:
            return None, "UNSUPPORTED_INFLUENCE_CURVE"
        value = curve.evaluate(frame)
        if not isfinite(value):
            raise QueryError("INVALID_RESULT", "影响曲线返回非有限数值")
        return min(1.0, max(0.0, value)), None
    # 未启用控制曲线时，RNA influence 常为 0。宿主按淡入淡出区间逐帧生成权重。
    start, end = strip.frame_start, strip.frame_end
    fade_in, fade_out = abs(strip.blend_in), abs(strip.blend_out)
    if fade_in and frame <= start + fade_in:
        return (frame - start) / fade_in, None
    if fade_out and frame >= end - fade_out:
        return (end - frame) / fade_out, None
    return 1.0, None


def _mix(before, value, weight, mode):
    """返回混合结果及下层变化传递到本层的比例。"""
    if mode == "REPLACE":
        return before * (1 - weight) + value * weight, 1 - weight
    if mode == "MULTIPLY":
        factor = 1 - weight + weight * value
        return before * factor, factor
    return before + value * (weight if mode == "ADD" else -weight), 1.0


def _apply(entry, frame, before):
    si, strip, curve, issue = entry
    if strip.mute:
        return None, None
    if frame < strip.frame_start and strip.extrapolation != "HOLD":
        return None, None
    if frame > strip.frame_end and strip.extrapolation == "NOTHING":
        return None, None
    if issue or curve is None:
        return None, issue
    if strip.modifiers:
        return None, "STRIP_MODIFIERS"
    if any(c.data_path not in ("influence", "strip_time") or c.array_index != 0 for c in checked(strip.fcurves)):
        return None, "UNSUPPORTED_CONTROL"
    mapping = map_time(strip, frame)
    if mapping["reason"]:
        return None, mapping["reason"]
    weight, issue = _weight(strip, mapping["sample_frame"])
    if issue or not weight:
        return None, issue
    if strip.blend_type not in _BLEND_TYPES:
        return None, "UNSUPPORTED_BLEND"
    value = curve.evaluate(mapping["action_frame"])
    after, factor = _mix(before, value, weight, strip.blend_type)
    if not -_MAX_FLOAT <= after <= _MAX_FLOAT or not all(map(isfinite, (factor, value, weight))):
        raise QueryError("INVALID_RESULT", "NLA 混合出现非有限值")
    return dict(strip_index=si, strip=strip.name, action=_ref(strip.action), slot_handle=strip.action_slot.handle,
                blend_type=strip.blend_type, action_frame=mapping["action_frame"], cycle=mapping["cycle"],
                held=mapping["held"], weight=weight, value=value, before=before, after=after,
                delta=after - before, lower_factor=factor), None


def _sample(frame, tracks, base, reasons, limit):
    result = dict(scene_frame=frame, supported=False, reasons=reasons.copy(), predicted=None, base_value=base,
                  layers=[], layer_total=0, layers_truncated=False)
    if reasons:
        return result
    layers, current, total, factor = [], base, 0, 1.0
    for ti, track, entries in checked(tracks):
        row, issue = _apply(_candidate(entries, frame), frame, current)
        if issue:
            result["reasons"].append(issue)
            return result
        if row is not None:
            current = row["after"]
            total += 1
            if total <= limit:
                row.update(track_index=ti, track=track.name)
                layers.append(row)
            else:
                factor *= row["lower_factor"]
    # 单独移除此层后的差值会被其上每次混合继续改变，不能把逐层 delta 当成最终影响。
    for row in checked(reversed(layers)):
        row["final_delta"] = row["delta"] * factor
        factor *= row["lower_factor"]
    return dict(result, supported=True, predicted=current, layers=layers,
                layer_total=total, layers_truncated=total > limit)


def contributions(scene, obj, data_path, array_index, frames, base_value=None, limit=10):
    """仅使用原始动作、轨道和曲线。供查询和预检共用，调用方校验传入时间和索引。"""
    target, prop = _channel(obj, data_path)
    reasons = []
    if target is None:
        reasons.append("UNSUPPORTED_CHANNEL")
    elif prop == "rotation_euler" and target.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
        reasons.append("INACTIVE_ROTATION")
    if scene.render.frame_map_old != scene.render.frame_map_new:
        reasons.append("TIME_REMAP")
    ad = obj.animation_data
    tracks, bound = [], False
    if ad is None or not ad.use_nla:
        reasons.append("NO_ANIMATION" if ad is None else "NLA_DISABLED")
    else:
        if ad.use_tweak_mode:
            reasons.append("TWEAK_MODE")
        if ad.drivers:
            reasons.append("DRIVER")
        tracks, bound = _tracks(ad, data_path, array_index, reasons)
    if not bound and base_value is None and not reasons:
        # 无任何声明该通道的条带时，无法从当前帧逆推出任意场景帧的底值。
        reasons.extend(issue for _, _, entries in checked(tracks) for _, _, _, issue in checked(entries) if issue)
        if not reasons:
            reasons.append("NO_CHANNEL")
    base = (1.0 if prop == "scale" else 0.0) if base_value is None else base_value
    reasons = list(dict.fromkeys(reasons))
    return [_sample(frame, tracks, base, reasons, limit) for frame in checked(frames)]


def _actual(bpy, layer, obj, path, index):
    if not any(o == obj for o in checked(layer.objects)):
        return None, "NOT_IN_VIEW_LAYER"
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if not evaluated.is_evaluated or evaluated.original != obj:
        return None, "EVALUATION_UNAVAILABLE"
    target, prop = _channel(evaluated, path)
    if target is None:
        return None, "UNSUPPORTED_CHANNEL"
    return getattr(target, prop)[index], None


def nla_contributions(*, data_path, array_index, frames=None, name=None, uid=None,
                      owner="OBJECT", base_value=None, limit=10):
    """按场景帧分析对象或姿势骨的 location、rotation_euler、scale 单一分量。仅支持 OBJECT。

    data_path 使用精确 RNA 路径，array_index 为 0 至 2。frames 默认当前帧含子帧，最多 100 个。
    predicted 是按轨道顺序混合的通道预测。底值默认为位置、欧拉 0 或缩放 1，可用 base_value
    指定假设值。actual 只读取当前场景求值通道，不表示最终姿势、世界坐标或其他帧的实测。
    支持 REPLACE、ADD、SUBTRACT、MULTIPLY。只列有对应曲线且权重非零的层。delta 是本层
    前后差，final_delta 是去掉本层混合后最终值会减少的量。limit 只截断每帧明细。
    活动动作叠加、驱动、微调及无法可靠归因的条带返回 supported=False、reasons。不切帧。
    """
    validate_owner(name, uid, owner)
    if owner != "OBJECT":
        _invalid("owner", "仅支持 OBJECT")
    if type(data_path) is not str or not data_path.strip() or "\0" in data_path:
        _invalid("data_path", "须指定非空的精确属性路径")
    try:
        data_path.encode("utf-8")
    except UnicodeEncodeError:
        _invalid("data_path", "属性路径须可编码为 UTF-8")
    if type(array_index) is not int or not 0 <= array_index < 3:
        _invalid("array_index", "分量须为 0 至 2 的整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 至 100 的整数")
    if frames is not None:
        if type(frames) not in (list, tuple) or not 1 <= len(frames) <= 100:
            _invalid("frames", "须提供 1 至 100 个场景帧")
        frames = tuple(_time("frames", x) for x in checked(frames))
    if base_value is not None:
        if type(base_value) not in (int, float) or not -_MAX_FLOAT <= base_value <= _MAX_FLOAT:
            _invalid("base_value", "底值须为单精度范围内的有限数")
        base_value = float(base_value)

    def read():
        bpy, scene, layer, obj, _ = resolve_owner(name, uid, owner)
        actual, problem = _actual(bpy, layer, obj, data_path, array_index)
        current = scene.frame_current + scene.frame_subframe
        items = contributions(scene, obj, data_path, array_index, frames or (current,), base_value, limit)
        for row in checked(items):
            row["actual"] = actual if row["scene_frame"] == current else None
        info = owner_info(scene, obj, obj, owner)
        return dict(info, current_frame=current, actual=actual, actual_reason=problem, data_path=data_path,
                    array_index=array_index, base_value=items[0]["base_value"],
                    base_override=base_value is not None, total=len(items), limit=limit, items=items)

    return read
