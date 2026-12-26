"""按已知源键区分真实拐点与采样键。压缩仅限修改器，绝不移除动作键。"""

from bisect import bisect_left
from math import isfinite

from ._clip_timing import NEAR
from ._core import QueryError, checked
from ._keyframe_values import _single
from ._source_window import boundary


def valid(entries):
    if type(entries) is not list or not 1 <= len(entries) <= 16:
        return False
    names = set()
    for entry in entries:
        if type(entry) is not dict or entry.keys() != {"bone", "holds", "linear"}:
            return False
        name = entry["bone"]
        if name is not None and (type(name) is not str or not name):
            return False
        if name in names:
            return False
        names.add(name)
        for points in (entry["holds"], entry["linear"]):
            if (type(points) is not list or len(points) > 16
                    or not all(type(t) in (float, int) and 0 < t <= 131072
                               and isfinite(t) and t*8 % 1 == 0 for t in points)
                    or points != sorted(set(points))):
                return False
        if not (entry["holds"] or entry["linear"]) or set(entry["holds"]).intersection(entry["linear"]):
            return False
    return True


def prepare(entries, context, clock, channels):
    narrow, anchors, samples, _ = context
    for entry in entries:
        if entry["bone"] not in channels:
            raise QueryError("ADAPTIVE_CHANNELS", "拐点目标不属于当前补采通道")
        for t in entry["holds"]+entry["linear"]:
            if (t not in anchors or t in (min(anchors), max(anchors))
                    or any(a-.001 <= t <= b+.001 for a, b in narrow+clock[0])
                    or any(abs(t-s) < .001 for s in samples)):
                raise QueryError("ADAPTIVE_CHANNELS", "拐点须为峰段外的独立片内原键", frame=t)
    return {e["bone"]: e for e in entries}


def simplify(points, samples, threshold, sample_limit=1e-6):
    """逐段检验删点后每个原结点的纵向偏差。补采键使用更严的上限。"""
    kept = {0, len(points)-1}
    todo = [(0, len(points)-1)]
    while todo:
        left, right = todo.pop()
        x, y = points[left]
        u, v = points[right]
        worst, split = 1., None
        for i in checked(range(left+1, right)):
            t, w = points[i]
            limit = min(threshold/100, sample_limit) if t in samples else threshold/100
            error = abs(y+(v-y)*((t-x)/(u-x))-w)/limit
            if error > worst:
                worst, split = error, i
        if split is not None:
            kept.add(split)
            todo.extend(((left, split), (split, right)))
    return [points[i] for i in sorted(kept)]


def local(entry, rows, extras, ratio, width, anchors, threshold=0.):
    """真拐点补足源平台。连续段仅在接收原键附近还原两侧斜率。"""
    if not entry:
        return []
    values = {r["frame"]: r["value"] for r in rows}
    values.update(extras)
    ticks = sorted(values)
    result = []
    for t in sorted(entry["holds"]+entry["linear"]):
        x = rows[anchors[t]]["frame"]
        i = bisect_left(ticks, x)
        a, b = ticks[i-1], ticks[i+1]
        slope = max(abs(values[x]-values[a])/(x-a), abs(values[b]-values[x])/(b-x))
        if t in entry["holds"]:
            low, high = boundary(t, -width, ratio), boundary(t, width, ratio)
            if ratio*width < 1 or not a+NEAR < low < x < high < b-NEAR:
                raise QueryError("FRAME_PRECISION", "真实平台与接收端键距或时钟不兼容", frame=t)
            if slope*max(x-low, high-x) <= threshold/50:
                continue
            if low < x-NEAR or high > x+NEAR:
                result.append((low, high, 0., values[x]))
            continue
        low, high = _single(x-2*NEAR), _single(x+2*NEAR)
        if not a+NEAR < low < x-NEAR < x+NEAR < high < b-NEAR:
            raise QueryError("FRAME_PRECISION", "连续段接收键距过小", frame=t)
        # 连续段只在接收曲线的直接取键范围内产生误差。不超过通道容限的六分之一时沿用原曲线。
        if slope*NEAR <= threshold/30:
            continue
        y = values[x]
        before = _single(y+(values[a]-y)*((x-low)/(x-a)))
        after = _single(y+(values[b]-y)*((high-x)/(b-x)))
        if before == y == after:
            continue
        if x-low == high-x and before+after == 2*y:
            # 对称且中值精确一致，两个常量淡入已能经过存键。
            result.extend(((low, high, 0., before), (low, high, high-low, after)))
        else:
            result.extend(((low, x, 0., before), (low, high, x-low, y), (x, high, high-x, after)))
    return result
