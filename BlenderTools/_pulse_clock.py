"""在接收曲线副本上按源浮点时钟重建拐点之间的分段线性插值。"""

from bisect import bisect_right
from math import ceil, frexp, isfinite

from ._clip_timing import NEAR
from ._core import QueryError, checked
from ._keyframe_values import _single
from ._source_window import boundary


def valid(centers):
    return (type(centers) is list and 1 <= len(centers) <= 4
            and all(type(t) in (float, int) and 0 < t <= 131072 and isfinite(t) and t*8 % 1 == 0 for t in centers)
            and all(b-a > .25 for a, b in zip(centers, centers[1:])))


def project(t, ratio):
    x = t*ratio
    return _single(int(x)+_single(x-int(x)))


def _breaks(a, b, ratio):
    # 跨越一个源时间最小步时，接收端可能走两步或不动。仅用时钟，不访问复核读数。
    exponent = frexp(a)[1]
    if a <= 0 or b > 2.**exponent:
        raise QueryError("FRAME_PRECISION", "窄峰须处于源时钟步长固定的正帧区间")
    unit = 2.**(exponent-24)
    n = (b-a)/unit
    if n > 16384 or n < 1 or not n.is_integer() or _single(a) != a or _single(b) != b:
        raise QueryError("FRAME_PRECISION", "窄峰不在支持的源浮点时钟范围")
    times = [a+i*unit for i in checked(range(int(n)+1))]
    ticks = [project(t, ratio) for t in times]
    if any(x > y for x, y in zip(ticks, ticks[1:])):
        raise QueryError("FRAME_PRECISION", "接收时钟不单调")
    # 重合时取同一接收时刻所代表的源时刻中心，绝不写入重合的键。
    indexes = [0]
    for i in range(1, len(times)):
        if ticks[i] != ticks[i-1]:
            indexes.append(i)
    if len(indexes) < 2 or indexes[1] != 1 or indexes[-1] != len(times)-1:
        raise QueryError("FRAME_PRECISION", "源拐点与相邻时刻在接收端重合")
    pairs = [(ticks[i], (times[i]+times[j-1])/2) for i, j in zip(indexes, indexes[1:]+[len(times)])]
    changes = []
    for (x, t), (y, u), (z, v) in zip(pairs, pairs[1:], pairs[2:]):
        if (u-t)*(z-y) != (v-u)*(y-x):
            changes.append((y, u))
            if len(changes) > 40:
                raise QueryError("FRAME_PRECISION", "窄峰内时钟比例变化过密，无法安全合并")
    return changes, len(times)-len(pairs)


def prepare(context, centers, ratio):
    narrow, anchors, samples, _ = context
    wide = []
    for c in centers:
        if (not all(t in anchors for t in (c-.125, c, c+.125))
                or any(a <= c+.125 and b >= c-.125 for a, b in narrow)
                or not any(c-.125 < t < c+.125 for t in samples)):
            raise QueryError("ADAPTIVE_CHANNELS", "宽峰须有八倍原键、内部补采且与窄峰分离", center=c)
        wide.extend(((c-.125, c), (c, c+.125)))
    breaks, collisions = {}, 0
    for a, b in narrow:
        breaks[a], count = _breaks(a, b, ratio)
        collisions += count
    return wide, breaks, collisions


def _append(blends, points):
    for i, (x, v) in enumerate(points):
        start = points[i-1][0] if i else x
        end = points[i+1][0] if i+1 < len(points) else x
        if not i and blends and blends[-1][1] == x and blends[-1][3] == v:
            blends[-1] = (blends[-1][0], end, blends[-1][2], v)
        else:
            blends.append((start, end, x-start, v))


def schedule(context, clock, rows, extras, ratio, width, threshold, *, compact=False, sample_limit=1e-6):
    narrow, anchors, samples, protected = context
    wide, breaks, _ = clock
    blends, holds = [], {}

    def point(t):
        if t in anchors:
            row = rows[anchors[t]]
            return row["frame"], row["value"]
        return samples[t], extras[samples[t]]

    for a, b in sorted(narrow+wide):
        # 宽峰平台中的辅助键仍留在动作上。先按斜坡端点插值，最后按各通道原平台覆盖。
        inside = [t for t in samples if a+width*NEAR < t < b-width*NEAR]
        times = [a, *inside, b]
        knots = dict(map(point, times))
        if len(knots) != len(times):
            raise QueryError("FRAME_PRECISION", "相邻校时键不能重合")
        if max(knots.values())-min(knots.values()) < threshold:
            continue
        # 相邻骨骼不一定也有平台。慢速分量的近键偏差较小时保留原曲线。
        speed = max(abs(point(v)[1]-point(u)[1])/(v-u) for u, v in zip(times, times[1:]))
        if speed*NEAR*max(width, 1/ratio) <= threshold/50:
            continue
        left, right = point(a)[0], point(b)[0]
        low, high = boundary(a, width, ratio), boundary(b, -width, ratio)
        if (not left < low < high < right or any(not low < point(t)[0] < high for t in inside)
                or any(not low < x < high for x in protected.get(a, ()))):
            raise QueryError("FRAME_PRECISION", "原中点或斜坡键进入平台", start=a, end=b)
        if a in breaks:
            for x, t in breaks[a]:
                i = bisect_right(times, t)
                u, v = times[i-1:i+1]
                y, z = point(u)[1], point(v)[1]
                if x not in knots and left < x < right:
                    knots[x] = _single(y+(z-y)*((t-u)/(v-u)))
        points = sorted(knots.items())
        if compact:
            from ._clip_corners import simplify
            points = simplify(points, extras, threshold, sample_limit)
        _append(blends, points)
        for t, edge in ((a, low), (b, high)):
            x, value = point(t)
            lo, hi, _, _ = holds.get(x, (x, x, 0., value))
            # 峰的首尾也是源拐点。平台须覆盖外侧，不能越过相邻补采键。
            outer = boundary(t, -width if t == a else width, ratio)
            if not any(min(outer, x) <= y <= max(outer, x) and y != x for y in samples.values()):
                lo, hi = min(lo, outer), max(hi, outer)
            holds[x] = (min(lo, edge), max(hi, edge), 0., value)
    return blends+list(holds.values())


def integer_spans(spans):
    """所有修改器均限制作用区间。只裁掉不含任何整数帧的完整区间。"""
    return [row for row in spans if ceil(row[0]) <= row[1]]
