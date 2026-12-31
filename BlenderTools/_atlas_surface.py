"""连续检查的采样域。内部坐标以半个原图像素为单位，斜边交点保留精确分数。"""

from fractions import Fraction
import re

from ._core import check_time, checked
from ._queries import _invalid


def contours(triangles, labels, w, h):
    if triangles is None:
        return None
    from ._atlas_islands import _Incomplete, _spans

    if type(triangles) not in (list, tuple) or len(triangles) != max(labels):
        _invalid("triangles", "按覆盖回执标签顺序，为每个归属提供一个三角形列表")
    matched = bytearray(w*h)
    result = []
    budget = [1_000_000, 16_777_216]
    for tag, group in enumerate(triangles, 1):
        if type(group) not in (list, tuple) or not group or len(group)+len(result) > 100000:
            _invalid("triangles", "每个归属须有三角形，总数最多 100000")
        for tri in checked(group):
            if (type(tri) not in (tuple, list) or len(tri) != 3 or
                    any(type(pt) not in (tuple, list) or len(pt) != 2 or
                        any(type(v) not in (int, float) or not 0 <= v <= n for v, n in zip(pt, (w, h)))
                        for pt in tri)):
                _invalid("triangles", "需要图内的三个像素空间坐标 [x, y]")
            try:
                for i, j in _spans(tri, w, h, budget, pixel_space=True):
                    if labels.count(tag, i, j)+labels.count(0, i, j) != j-i:
                        _invalid("triangles", "三角形进入另一归属的核心格")
                    matched[i:j] = labels[i:j]
            except _Incomplete:
                _invalid("triangles", "退化三角形或轮廓复核超出扫描预算")
            result.append((tag, tuple((2*Fraction(x), 2*Fraction(y)) for x, y in tri)))
    if matched != labels:
        _invalid("triangles", "有核心格未被对应三角形覆盖")
    return result


def validate_probes(probes, surfaces, labels, width, *, resolve=False):
    if surfaces is None:
        return [labels[int(y)*width+int(x)] for x, y in probes]
    found = []
    for x, y in probes:
        owner = labels[int(y)*width+int(x)]
        actual = None
        u, v = 2*Fraction(x), 2*Fraction(y)
        for tag, tri in checked(surfaces):
            if not resolve and tag != owner:
                continue
            sides = [(b-a)*(v-c)-(d-c)*(u-a)
                     for (a, c), (b, d) in zip(tri, tri[1:]+tri[:1])]
            if min(sides) >= 0 or max(sides) <= 0:
                if actual is not None and actual != tag:
                    _invalid("probes", "探针命中多个不同归属的三角形")
                actual = tag
                if not resolve:
                    break
        if actual is None:
            _invalid("probes", "探针必须在对应归属的三角形内或边上")
        found.append(actual)
    return found


def _runs(labels, w, h):
    """合并相邻行上的相同水平段。只保留上一行仍开放的矩形。"""
    segments = re.compile(rb"([^\x00])\1*")
    active = {}
    for y in checked(range(h+1)):
        current = {}
        if y < h:
            for run in checked(segments.finditer(labels, y*w, (y+1)*w)):
                a, b = run.span()
                key = labels[a], a-y*w, b-y*w
                current[key] = active.pop(key, y)
        for (tag, x0, x1), y0 in active.items():
            yield tag, x0, x1, y0, y
        active = current


def _knots(a, b, scales):
    for s in scales:
        first = s+2*s*((a-s)//(2*s)+1)
        yield from range(first, b.__ceil__(), 2*s)


def _axis(a, b, scales, continuous, nearest):
    if nearest:
        yield 2*a+1
        s = scales[0]
        yield from range((a//s+1)*2*s+1, 2*b, 2*s)
        return
    if continuous:
        yield 2*a
        yield from _knots(2*a, 2*b, scales)
        yield 2*b
    else:
        # 连续折点位于两个像素中心之间时，只保留两侧最近的实际中心。
        yield 2*a+1
        for k in _knots(2*a+1, 2*b-1, scales):
            if k % 2:
                yield k
            else:
                yield k-1
                yield k+1
        if b > a+1:
            yield 2*b-1


def _crossings(tri, y):
    for (x0, y0), (x1, y1) in zip(tri, tri[1:]+tri[:1]):
        if min(y0, y1) <= y <= max(y0, y1) and y0 != y1:
            yield x0+(x1-x0)*(y-y0)/(y1-y0)


def _edge(a, b, xs, ys, evaluate):
    x, y = a
    dx, dy = b[0]-x, b[1]-y
    times = {0, 1}
    for first, last, scales in zip(a, b, (xs, ys)):
        if first != last:
            for knot in checked(_knots(min(first, last), max(first, last), scales)):
                times.add((knot-first)/(last-first))
                if len(times) > 100000:
                    _invalid("triangles", "单边折点过多，请拆分三角形")
    last = 0
    left = evaluate(x, y)
    for end in checked(sorted(times)[1:]):
        right = evaluate(x+dx*end, y+dy*end)
        if dx and dy:
            mid = (last+end)*Fraction(1, 2)
            center = evaluate(x+dx*mid, y+dy*mid)
            # 双线性函数在一段斜边上是二次函数。检查外来权重与各有符号颜色差的驻点。
            for lo, hi, half in zip(left, right, center):
                curvature = 2*(lo+hi-2*half)
                if curvature:
                    t = (lo-hi+curvature)*Fraction(1, 2)/curvature
                    if 0 < t < 1:
                        u = last+(end-last)*t
                        evaluate(x+dx*u, y+dy*u)
        left, last = right, end


def scan(labels, w, h, surfaces, xs, ys, continuous, nearest, visit):
    if surfaces is None:
        for tag, a, b, c, d in _runs(labels, w, h):
            for y in _axis(c, d, ys, continuous, nearest):
                check_time()
                for x in _axis(a, b, xs, continuous, nearest):
                    visit(tag, x, y)
        return
    for tag, tri in checked(surfaces):
        # 每个小格内部只可能有鞍点。极值在格角、三角形边界或边界上的驻点。
        def evaluate(x, y):
            return visit(tag, x, y)

        for start, end in zip(tri, tri[1:]+tri[:1]):
            _edge(start, end, xs, ys, evaluate)
        heights = [p[1] for p in tri]
        for y in checked(_knots(min(heights), max(heights), ys)):
            limits = list(_crossings(tri, y))
            for x in _knots(min(limits), max(limits), xs):
                visit(tag, x, y)
