"""非恒色 RAW 纹理的连续局部误差界。坐标使用半个原像素为单位。"""

from fractions import Fraction
from functools import lru_cache
from heapq import merge
from itertools import chain
from math import ceil, inf, nextafter

from ._atlas_surface import _knots, _runs
from ._core import check_time, checked


def _outward(number, upper):
    value = float(number)
    if (upper and value < number) or (not upper and value > number):
        return nextafter(value, inf if upper else -inf)
    return value


def _clip(poly, axis, position, positive):
    """闭半平面裁剪，保留原边界。交点不经过浮点取整。"""
    result = []
    last = poly[-1]
    for point in poly:
        a, b = last[axis]-position, point[axis]-position
        if a*b < 0:
            t = Fraction(a, a-b)
            result.append(tuple(x+t*(y-x) for x, y in zip(last, point)))
        if (positive and b >= 0) or (not positive and b <= 0):
            result.append(point)
        last = point
    return tuple(result)


def _strips(a, b, scales, axis, polygon):
    """按实际细、粗层纹素中心拆开。在每个小格中各通道的加权和是双线性的。"""
    knots = merge(*(_knots(a, b, (s,)) for s in scales))
    for end in chain(knots, (b,)):
        if polygon is None:
            yield a, end, None
        else:
            piece = _clip(polygon, axis, a, True)
            if piece:
                piece = _clip(piece, axis, end, False)
                if piece:
                    yield a, end, piece
        a = end


def _bounds(poly):
    xs, ys = zip(*poly)
    return min(xs), max(xs), min(ys), max(ys)


def _pieces(labels, w, h, surfaces, xs, ys, nearest):
    if surfaces is None:
        boxes = ((tag, (2*a, 2*b, 2*c, 2*d), None) for tag, a, b, c, d in _runs(labels, w, h))
    else:
        boxes = ((tag, _bounds(tri), tri) for tag, tri in surfaces)
    for tag, (a, b, c, d), poly in checked(boxes):
        if nearest:
            sx, sy = 2*xs[0], 2*ys[0]
            for y in checked(range(c//sy*sy, d, sy)):
                for x in range(a//sx*sx, b, sx):
                    yield tag, (max(a, x), min(b, x+sx), max(c, y), min(d, y+sy)), None
            continue
        for start, end, strip in _strips(c, d, ys, 1, poly):
            if strip:
                a, b, _, _ = _bounds(strip)
            for left, right, piece in _strips(a, b, xs, 0, strip):
                yield tag, (left, right, start, end) if piece is None else _bounds(piece), piece


def _quadrants(box, poly):
    a, b, c, d = box
    x, y = Fraction(a+b, 2), Fraction(c+d, 2)
    for right, left, end in ((False, a, x), (True, x, b)):
        if right and a == b:
            continue
        half = _clip(poly, 0, x, right) if poly else None
        if half == ():
            continue
        for high, low, top in ((False, c, y), (True, y, d)):
            if high and c == d:
                continue
            if half is None:
                yield (left, end, low, top), None
            else:
                part = _clip(half, 1, y, high)
                if part:
                    yield _bounds(part), part


def _vertices(box, nearest, levels):
    a, b, c, d = box
    if nearest:
        return ((a+1, c+1),)
    xy = ((a, c), (a, d), (b, c), (b, d))
    return _lift(xy, levels)


def _lift(points, levels):
    if not levels:
        return points
    return tuple((x, y, level) for level in levels for x, y in points)


def _children(box, poly, levels, corners):
    if not levels:
        for child, part in _quadrants(box, poly):
            yield child, part, ()
        return
    # 三线性场的每个分量对每根轴都是仿射的。两端所有系数相等时可跳过该轴。
    lo, hi = levels
    mid = (lo+hi)/2
    intervals = (levels,) if corners[:4] == corners[4:] else ((lo, mid), (mid, hi))
    if not poly:
        a, b, c, d = box
        def split(left, right, step):
            if left == right or all(corners[i] == corners[i+step] for i in range(8) if not i & step):
                return ((left, right),)
            center = Fraction(left+right, 2)
            return (left, center), (center, right)
        for x in split(a, b, 2):
            for y in split(c, d, 1):
                for interval in intervals:
                    yield (*x, *y), None, interval
    else:
        for child, part in _quadrants(box, poly):
            for interval in intervals:
                yield child, part, interval


def _extent(state):
    return dict(upper_level_range=list(map(float, state["interval"]))) if state["interval"] else {}


def _delta(values, denom):
    own, actual, kept = values
    return max(Fraction(abs(v*own-k*denom), denom*own) for v, k in zip(actual, kept))


def _bound(corners, denom, lower):
    # W 是本归属权重，A 是实际颜色，K 是未归一化的本归属颜色贡献。
    # 在小格内 A、W、K 共享非负双线性基函数。将 (A*W-K)/W 按基函数两两
    # 相乘并对称合并，结果是下列系数比的凸组合。W 为零的两个角组合权重为零。
    # 元组内三个量均放大了 denom 倍。分开保留有符号通道，最后再取最大绝对值。
    small = min(row[0] for row in corners)
    cap = Fraction(255*(denom-small), denom)
    if cap <= lower:
        return cap
    best = Fraction(0)
    for i, (wi, ai, ki) in enumerate(corners):
        for wj, aj, kj in corners[i:]:
            if wi+wj:
                diff = max(abs(x*wj+y*wi-denom*(u+v)) for x, y, u, v in zip(ai, aj, ki, kj))
                best = max(best, Fraction(diff, denom*(wi+wj)))
                if best >= cap:
                    return cap
    return best


def _coords(box):
    return [float(x/2) for x in box]


def analyze(labels, w, h, surfaces, xs, ys, nearest, color, sample, denom, mapping,
            depth, tolerance, limit, weight_peak, initial, span=()):
    """对每个归属给出实际点和全域上界，细分仅用于仍可能改变结论或峰值的区域。"""
    points = lru_cache(maxsize=4096)(color)
    rows = {}
    boxes = splits = 0

    def visit(tag, box, poly, remaining, levels):
        nonlocal boxes, splits
        boxes += 1
        if not boxes % 128:
            check_time()
        if boxes > 200000:
            # 不允许用只访问了一部分区域的上界判为通过。
            from ._core import QueryError
            raise QueryError("ATLAS_LOCAL_LIMIT", "局部细分超过 200000 格，请降低深度或缩小检查范围")
        state = rows.setdefault(tag, dict(lower=-1, upper=-1, count=0))
        state["count"] += 1
        locations = _vertices(box, nearest, levels)
        corners = [points(tag, *pos) for pos in locations]
        if all(v[0] == denom for v in corners) and state["upper"] >= 0:
            return
        for pos in _lift(poly, levels) if poly else locations:
            error = _delta(points(tag, *pos), denom)
            if error > state["lower"]:
                state.update(lower=error, point=pos)
        upper = min(weight_peak, _bound(corners, denom, state["lower"]))
        if (not nearest and remaining and upper > state["lower"]
                and (state["lower"] <= tolerance < upper or upper-state["lower"] > Fraction(1, 128))):
            splits += 1
            for child, part, interval in _children(box, poly, levels, corners):
                visit(tag, child, part, remaining-1, interval)
        elif upper > state["upper"]:
            state.update(upper=upper, box=box, interval=levels)

    for tag, box, poly in _pieces(labels, w, h, surfaces, xs, ys, nearest):
        visit(tag, box, poly, depth, span)
    for tag, *pos in initial:
        state = rows[tag]
        error = _delta(points(tag, *pos), denom)
        if error > state["lower"]:
            state.update(lower=error, point=pos)

    def describe(tag):
        state = rows[tag]
        x, y, *lod = state["point"]
        worst = sample(tag, Fraction(x, 2), Fraction(y, 2), mapping, *lod)
        lo, hi = state["lower"], state["upper"]
        return dict(lower=_outward(lo, False), upper=_outward(hi, True), error_ceiling=ceil(hi),
                    worst=worst, upper_box=_coords(state["box"]), boxes=state["count"], **_extent(state),
                    status="FAIL" if lo > tolerance else "PASS" if hi <= tolerance else "RISK")

    order = sorted(rows, key=lambda t: (-rows[t]["upper"], t))
    winner = max(order, key=lambda t: rows[t]["lower"])
    top = describe(order[0])
    if winner != order[0]:
        observed = describe(winner)
        top.update(lower=observed["lower"], worst=observed["worst"])
    lo, hi = rows[winner]["lower"], rows[order[0]]["upper"]
    top.update(depth=depth, boxes=boxes, splits=splits, regions=[describe(t) for t in order[:limit]],
               region_count=len(order), truncated=len(order) > limit, exact=lo == hi,
               status="FAIL" if lo > tolerance else "PASS" if hi <= tolerance else "RISK")
    return top
