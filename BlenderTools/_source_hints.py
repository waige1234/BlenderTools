"""将已核准片段内实际绑定槽的键时刻映射到源场景。只读，不切帧。"""

from math import isfinite

from ._core import QueryError, check_time, checked
from ._fcurves import _curves
from ._keyframe_values import _single
from ._nla_time import _inverse, map_time
from ._queries import _ref
from ._shape_drivers import _slot


def _strip(ad, clip):
    if clip["kind"] == "ACTIVE":
        return None
    if clip["kind"] != "NLA" or len(clip["path"]) != 1:
        raise QueryError("UNSUPPORTED_SOURCE", "源键提示仅支持活动动作和顶层动作条带")
    strip = ad.nla_tracks[clip["track_index"]].strips[clip["path"][0]]
    if strip.type != "CLIP" or strip.use_animated_time or strip.repeat != 1:
        raise QueryError("UNSUPPORTED_SOURCE", "源键提示要求单次播放且无时间控制曲线的动作条带")
    # 片段可能只占条带的一部分。先正查两个端点，避免用已变化的条带筛掉关键帧。
    bounds = [map_time(strip, t)["action_frame"] for t in clip["scene_range"]]
    if None in bounds or bounds != clip["action_range"]:
        raise QueryError("STALE_PLAN", "条带时间映射与片段预检不符")
    return strip


def _scene_time(strip, frame):
    hit = _inverse(strip, frame, 0, 1)
    if hit["status"] != "UNIQUE":
        raise QueryError("UNSUPPORTED_SOURCE", "片段内的动作键没有唯一场景时刻",
                         action_frame=frame, reason=hit["reason"] or hit["status"])
    t = hit["items"][0]
    if map_time(strip, t)["action_frame"] != frame:
        raise QueryError("FRAME_PRECISION", "条带逆查时刻不能精确回到源键", action_frame=frame, frame=t)
    return float(t)


def mapping(rig, mesh, plan, clip, *, anchors=None):
    """返回所有粗格外的场景帧和小型摘要。提示只安排实测，不从曲线复制值。"""
    check_time()
    ad = rig.animation_data
    strip = _strip(ad, clip)
    start, end = clip["scene_range"]
    # 每增加一个不同候选还需多测一个独立中点。此处先限制最小开销，
    # 局部加密和几何开销由实际探测流程合并核准。
    limit = 16384 - (end-start)*128
    if limit < 0:
        raise QueryError("SOURCE_SAMPLE_LIMIT", "粗探测与独立复核已超过单片段时刻上限")
    times = set()

    def scan(owner, binding, row, bounds, nla=None):
        if _ref(binding.action) != row["action"] or _slot(binding) != row["slot"]:
            raise QueryError("STALE_PLAN", "动作或绑定槽已变化", owner=owner)
        low, high = sorted(bounds)
        seen, examples = set(), []
        sign = -1 if bounds[0] > bounds[1] else 1
        for _, curve in _curves(binding.action, row["slot"]["handle"], None, None):
            previous = None
            for point in checked(curve.keyframe_points):
                co = point.co
                frame = float(co.x if hasattr(co, "x") else co[0])
                if not isfinite(frame):
                    raise QueryError("INVALID_RESULT", "动作键帧号必须有限")
                if anchors is not None:
                    # 只标出朝向变化区间的一侧，反向条带将动作左右互换。
                    if previous and previous[0] < frame and (previous[1] != co[1]
                            or previous[2] not in ("LINEAR", "CONSTANT")):
                        for key, direction in ((previous[0], sign), (frame, -sign)):
                            if not low <= key <= high:
                                continue
                            if key == bounds[0] or key == bounds[1]:
                                t = start if key == bounds[0] else end
                            else:
                                t = _scene_time(nla, key) if nla is not None else key
                            anchors.setdefault((owner, t, direction), dict(action_frame=key, path=curve.data_path,
                                               index=curve.array_index, slot_handle=row["slot"]["handle"]))
                    previous = frame, co[1], point.interpolation
                if not low < frame < high:
                    continue
                t = _scene_time(nla, frame) if nla is not None else frame
                if not start < t < end or _single(t) != t:
                    raise QueryError("FRAME_PRECISION", "场景时钟无法精确定位片段内部的源键",
                                     action_frame=frame, frame=t)
                if (t*128).is_integer() or t in seen:
                    continue
                seen.add(t)
                times.add(t)
                if len(times) > limit:
                    raise QueryError("SOURCE_SAMPLE_LIMIT", "源键提示和独立中点超过单片段时刻上限",
                                     hints=len(times), limit=limit)
                if len(examples) < 8:
                    examples.append(dict(owner=owner, path=curve.data_path, index=curve.array_index,
                                         action_frame=frame, scene_frame=t))
        return len(seen), examples

    pose, poses = scan("pose", strip if strip is not None else ad, clip, clip["action_range"], strip)
    shape, shapes = 0, []
    if plan["shape"]["action"]:
        # 交换预检只允许形态的活动动作。骨架条带的缩放与反向不影响其时间轴。
        shape, shapes = scan("shape", mesh.data.shape_keys.animation_data, plan["shape"], (start, end))
    examples = (poses[:4]+shapes[:4]+poses[4:]+shapes[4:])[:8]
    examples.sort(key=lambda item: item["scene_frame"])
    return sorted(times), dict(count=len(times), pose=pose, shape=shape, examples=examples)
