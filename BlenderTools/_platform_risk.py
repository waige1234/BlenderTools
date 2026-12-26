"""交接前定位源键平台与原中点的时间冲突，以及两种补采方案的形变取舍。"""

from bisect import bisect_left

from ._clip_timing import NEAR
from ._core import checked
from ._source_refine import _METRICS


_LIMIT = 16


def _summary(rows, code):
    return dict(count=len(rows), examples=rows[:_LIMIT], truncated=len(rows) > _LIMIT,
                warnings=[code] if rows else [])


def _interval(left, right, ratio):
    return dict(scene_range=[left, right], midpoint=(left+right)*.5,
                target_range=[left*ratio, right*ratio])


def preflight(clip, hints, anchors):
    """只使用源键的有效方向和首轮候选。后续局部加密会改变中点位置。"""
    clock = clip["timing_risk"]
    ratio = clock["target_rate"]/clock["source_rate"]
    target_radius = NEAR/ratio
    rows = {}
    for (owner, t, direction), key in checked(anchors.items()):
        # 在包含源键的粗格内查相邻候选，避免为预警展开整条曲线。
        i = bisect_left(hints, t)
        if direction < 0:
            other = (int(t*128)-int(t*128 % 1 == 0))/128
            if i:
                other = max(other, hints[i-1])
        else:
            other = (int(t*128)+1)/128
            i += int(i < len(hints) and hints[i] == t)
            if i < len(hints):
                other = min(other, hints[i])
        if not clip["start"] <= other <= clip["end"]:
            continue
        left, right = sorted((t, other))
        mid = (left+right)*.5
        radius = NEAR*(clip.get("scale", 1.) if owner == "pose" else 1.)
        distance = abs(t-mid)
        # 在同一源时标上估计直接取到键值的范围。时钟舍入仍由原 timing_risk 分项报告。
        if distance <= radius:
            if distance <= target_radius:
                continue
            reason = "SOURCE_HOLD"
        elif distance <= target_radius:
            reason = "TARGET_HOLD"
        elif distance-radius <= target_radius and radius > target_radius:
            reason = "EDGE_OVERLAP"
        else:
            continue
        item = dict(_interval(left, right, ratio), **key, owner=owner, scene_frame=t,
                    side="LEFT" if direction < 0 else "RIGHT", reason=reason,
                    source_radius=radius, target_radius=target_radius, edge=t+direction*radius,
                    clearance=distance-radius-target_radius)
        if mid not in rows or rows[mid]["clearance"] > item["clearance"]:
            rows[mid] = item
    ordered = sorted(rows.values(), key=lambda x: (x["clearance"], x["midpoint"]))
    return dict(_summary(ordered, "PLATFORM_MIDPOINT_RISK"), basis="INITIAL_GRID",
                source_rate=clock["source_rate"], target_rate=clock["target_rate"])


def compare(fit, protected, ordinary, probes, ratio):
    """两种方案都已定稿。仅用实测数据复算，不改变选点或增加源求值次数。"""
    keys = sorted(fit.base+[fit.index[t] for t in ordinary])
    shifts = fit.shifts
    try:
        fit.shifts = {}
        plain = fit._measure(keys, fit.bounds)
    finally:
        fit.shifts = shifts
    guarded = fit._measure(protected, fit.bounds)
    rows = []
    for j, i in checked(enumerate(fit.bounds)):
        old, final, trial = fit.before[i], guarded[i], plain[i]
        limits = {k: max(old[k], fit.options[k]) for k in _METRICS}
        metrics = [k for k in _METRICS if trial[k] > limits[k]]
        if not metrics:
            continue
        k = max(metrics, key=lambda m: trial[m]/limits[m])
        t = fit.evaluated[i]
        pos = bisect_left(keys, i)
        pair = [fit.stored[p] for p in keys[pos-1:pos+1]]
        gap = min(abs(t-x) for x in pair)
        rows.append(dict(_interval(probes[j]["frame"], probes[j+1]["frame"], ratio),
                         metrics=metrics, worst=k, factor=trial[k]/limits[k], before=old[k],
                         corrected=trial[k], protected=final[k], limit=limits[k],
                         evaluated=t, target_keys=pair, nearest_gap=gap, snap=gap <= NEAR))
    rows.sort(key=lambda row: (-row["factor"], row["midpoint"]))
    return dict(_summary(rows, "CORRECTION_MIDPOINT_RISK"), basis="TARGET_MODEL",
                midpoints=len(fit.bounds), corrected=len(ordinary),
                protected=len(protected)-len(fit.base), snap_count=sum(r["snap"] for r in rows))
