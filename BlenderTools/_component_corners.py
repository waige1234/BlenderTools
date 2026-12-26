"""接收端按静止轴对应根平移分量。形态贝塞尔直接由动作手柄决定，独立网格不参与拟合。"""

from bisect import bisect_right
from math import isfinite
from struct import pack, unpack

from ._core import QueryError
from ._keyframe_values import _single
from ._retarget_map import _dot
from ._source_window import boundary


def bezier(left, right):
    # 只允许单调时间且无需 Blender 缩短手柄的短段。
    controls = [list(v) for v in (left.co, left.handle_right, right.handle_left, right.co)]
    a, b, c, d = [p[0] for p in controls]
    if (not all(isfinite(v) for p in controls for v in p) or not a < b <= c < d
            or a*8 % 1 or d*8 % 1 or d-a not in (.125, .25)):
        raise QueryError("UNSUPPORTED_SOURCE", "形态贝塞尔须为八倍网格上时间严格向前的短段")
    return controls


def valid_segments(segments, meta):
    if type(segments) is not list or len(segments) > 8 or segments and not meta["adaptive"]["shape"]:
        return False
    last = meta["start"]
    for curve in segments:
        if (type(curve) is not list or len(curve) != 4
                or any(type(p) is not list or len(p) != 2 or
                       any(type(v) not in (float, int) or not isfinite(v) for v in p) for p in curve)):
            return False
        a, b, c, d = (p[0] for p in curve)
        if (not meta["start"] < a < b <= c < d < meta["end"] or a < last
                or a*8 % 1 or d*8 % 1 or d-a not in (.125, .25)):
            return False
        last = d
    return True


def _value(points, x):
    def cubic(i, t):
        u = 1-t
        a, b, c, d = (p[i] for p in points)
        return a*u**3 + 3*b*u*u*t + 3*c*u*t*t + d*t**3
    lo, hi = 0., 1.
    for _ in range(40):
        t = (lo+hi)/2
        if cubic(0, t) < x:
            lo = t
        else:
            hi = t
    return cubic(1, (lo+hi)/2)


def mapping(info, root, axes):
    # 一个接收分量必须只来自一个源分量。反号不影响时间和平台。
    if info["root"] != root:
        raise QueryError("ADAPTIVE_CHANNELS", "根骨与分量交接不一致")
    result = []
    for axis in axes:
        weights = [abs(_dot(axis, ref)) for ref in info["axes"]]
        match = [i for i, w in enumerate(weights) if abs(w-1.) < 2e-5]
        if len(match) != 1 or any(w > 2e-5 for i, w in enumerate(weights) if i not in match):
            raise QueryError("ADAPTIVE_CHANNELS", "接收静止轴混合多个源平移分量，不能独立套用拐点")
        result.append(match[0])
    if sorted(result) != [0, 1, 2]:
        raise QueryError("ADAPTIVE_CHANNELS", "根平移分量映射不唯一")
    return result


def _next(x, direction):
    bits, = unpack("I", pack("f", x))
    return unpack("f", pack("I", bits+direction))[0]


def fuse(spans):
    """把平台两侧的跳变夹在相邻的单精度时刻。使用原折线取值，避免递推误差。"""
    result = []
    for left, right, points in spans:
        if len(points) == 1:
            value = points[0][1]
            hits = [row for row in result if left <= row[1] and right >= row[0]]
            if len(hits) == 1 and len(hits[0][2]) > 1:
                row = hits[0]
                old = row[2]
                xs = [t for t, _ in old]
                if any(left <= t <= right and y == value for t, y in old):
                    kept = {t: y for t, y in old if not left <= t <= right}
                    for t in (_next(left, -1), _next(right, 1)):
                        if xs[0] < t < xs[-1] and t not in kept:
                            j = bisect_right(xs, t)
                            (x, y), (u, v) = old[j-1:j+1]
                            kept[t] = _single(y+(v-y)*((t-x)/(u-x)))
                    # 相等端值按浮点权重混合也会偏一位。原拐点及两侧相邻可表示帧必须精确命中。
                    for t, y in old:
                        if left <= t <= right and y == value:
                            for u in (_next(t, -1), t, _next(t, 1)):
                                if left <= u <= right:
                                    kept[u] = value
                    kept[left] = kept[right] = value
                    row[:] = [min(left, row[0]), max(right, row[1]), [list(p) for p in sorted(kept.items())]]
                    continue
        result.append([left, right, points])
    return result


def shared_edges(entry, rows, extras, anchors, width, ratio):
    """只有平台内外投影到同一接收帧时，使用两侧值的中值，最小化标量最坏偏差。"""
    from ._pulse_clock import project
    values = {row["frame"]: row["value"] for row in rows}
    values.update(extras)
    times = sorted(values)
    edges = []
    for frame in entry["holds"]:
        x = rows[anchors[frame]]["frame"]
        pos = bisect_right(times, x)-1
        for sign in (-1, 1):
            inside = boundary(frame, sign*width, 1.)
            outside = _next(inside, sign)
            t = project(inside, ratio)
            if project(outside, ratio) != t or t == x:
                continue
            other = times[pos+sign]
            value = values[x]+.5*(values[other]-values[x])*((outside-frame)*ratio/(other-x))
            edges.append([t, t, [[t, _single(value)]]])
    return edges


def shapes(segments, rows, extras, anchors, ratio, limits, tolerance):
    result = []
    for points in segments:
        start, end = points[0][0], points[-1][0]
        a, b = anchors[start], anchors[end]
        values = {r["frame"]: r["value"] for r in rows[a:b+1]}
        left, right = rows[a]["frame"], rows[b]["frame"]
        values.update((t, v) for t, v in extras.items() if left < t < right)
        # 分段线性近似。用控制多边形到弦的纵向距离作上界，按参数二分。
        def split(curve, depth):
            (x, y), (u, v) = curve[0], curve[-1]
            if max(abs(q-y-(v-y)*((p-x)/(u-x))) for p, q in curve[1:-1]) <= tolerance:
                return
            if not depth:
                raise QueryError("FRAME_PRECISION", "贝塞尔曲率超出局部包络预算")
            line = curve
            first, last = [line[0]], [line[-1]]
            while len(line) > 1:
                line = [((i+k)/2, (j+v)/2) for (i, j), (k, v) in zip(line, line[1:])]
                first.append(line[0])
                last.append(line[-1])
            t, w = line[0]
            values.setdefault(_single(t*ratio), _single(w))
            split(first, depth-1)
            split(last[::-1], depth-1)
        split(points, 7)
        for t, y in values.items():
            if not limits[0] <= y <= limits[1] or abs(y-_value(points, t/ratio)) > tolerance*2:
                raise QueryError("ADAPTIVE_CHANNELS", "形态存键、滑块范围或时钟与源曲线不符")
        ramp = [left, right, [list(p) for p in sorted(values.items())]]
        holds = [[boundary(t, -1., ratio), boundary(t, 1., ratio), [[t*ratio, v]]]
                 for t, v in (points[0], points[-1])]
        result.extend(fuse([ramp, *holds]))
    return result
