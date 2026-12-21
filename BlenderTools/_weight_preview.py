"""预览单个顶点的变形权重归一化。只对已验证的值计算，不持有宿主对象。"""

from math import fsum
from struct import pack, unpack

from ._core import checked


def preview(entries, max_influences, tolerance):
    """输入为该点的完整分组记录。只调整已有的正变形权重，不增加或裁剪影响。"""
    active = [e for e in checked(entries) if e["kind"] == "DEFORM" and e["weight"] > 0]
    proposed = [e["weight"] for e in checked(active) if e["locked"]]
    free = [e for e in checked(active) if not e["locked"]]
    before = fsum(e["weight"] for e in checked(active))
    locked = fsum(proposed)
    blockers = []
    result = dict(status="BLOCKED", blockers=blockers, before_sum=before, after_sum=None,
                  locked_sum=locked, changes=[])
    if not active:
        blockers.append("UNBOUND")
    if len(active) > max_influences:
        blockers.append("OVER_LIMIT")
    if abs(before - 1.0) <= tolerance:
        if not blockers:
            result.update(status="NO_CHANGE", after_sum=before)
        return result

    if locked > 1.0:
        blockers.append("LOCKED_SUM_EXCEEDED")
    elif locked == 1.0:
        blockers.append("NO_REMAINDER")
    elif active and not free:
        blockers.append("NO_ADJUSTABLE")
    if blockers:
        return result

    # 单独累加可调部分，避免从总和减去锁定值时丢掉很小的正权重。
    free_sum = fsum(e["weight"] for e in checked(free))
    changes = []
    for entry in checked(free):
        weight = entry["weight"]
        share = (weight / free_sum) * (1.0 - locked)
        rounded = unpack("!f", pack("!f", share))[0]
        if rounded == 0.0:
            blockers.append("ROUNDING_LOSS")
            return result
        proposed.append(rounded)
        if rounded != weight:
            changes.append(dict(index=entry["index"], name=entry["name"], before=weight, after=rounded))
    after = fsum(proposed)
    if abs(after - 1.0) > tolerance:
        blockers.append("ROUNDING_LOSS")
        return result
    result.update(status="READY", after_sum=after, changes=changes)
    return result
