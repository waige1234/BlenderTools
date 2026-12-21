"""计算 UV 多边形与单位块的正面积相交。仅处理单个面的简单轮廓。"""

from math import isfinite

from ._core import check_time, checked


TILE_BUDGET = 500_000


def udim(u, v):
    """只为 1001 到 2000 内的十列整数块给出编号，避免负块或第十一列别名。"""
    if type(u) is int and type(v) is int and 0 <= u < 10 and 0 <= v < 100:
        return 1001 + u + 10 * v
    return None


def _side(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def _simple(edges):
    for i, (a, b) in enumerate(edges):
        c = edges[i - 1][0]
        if not _side(c, a, b) and not min(c, b) < a < max(c, b):
            return False  # 相邻共线边回折。
        for j in checked(range(i + 2, len(edges) - (i == 0))):
            c, d = edges[j]
            if any(max(a[k], b[k]) < min(c[k], d[k]) or max(c[k], d[k]) < min(a[k], b[k])
                   for k in (0, 1)):
                continue
            if (_side(a, b, c) * _side(a, b, d) <= 0 and
                    _side(c, d, a) * _side(c, d, b) <= 0):
                return False
    return True


def _covers(edges, x, y, radius):
    """边进入开方块即有面积。否则整个开方块同在轮廓内或外，用中心射线判定。"""
    inside = False
    for (a, b), (c, d) in edges:
        side = (c - a) * (y - b) - (d - b) * (x - a)
        # 在两条坐标轴和边法线上的投影严格相交，排除只碰到块边或角的情况。
        if (min(a, c) < x + radius and max(a, c) > x - radius and
                min(b, d) < y + radius and max(b, d) > y - radius and
                abs(side) < radius * (abs(c - a) + abs(d - b))):
            return True
        if (b > y) != (d > y) and (side > 0) == (d > b):
            inside = not inside
    return inside


def covered_tiles(polygon, budget):
    """返回覆盖块集合。自交、非有限或预算不足返回 None，完全共线返回空集。

    budget 是所有面共享的 [剩余工作量]，按输入角数、非相邻边对数和候选块×边数扣减。
    用二进制浮点数的公共分母转为整数，精确区分整块边界和极小的越界。
    """
    check_time()
    if len(polygon) > budget[0]:
        return None
    budget[0] -= len(polygon)
    points = []
    for u, v in checked(polygon):
        if not isfinite(u) or not isfinite(v):
            return None
        if not points or points[-1] != (u, v):
            points.append((u, v))
    if points and points[-1] == points[0]:
        points.pop()
    n = len(points)
    if n < 3:
        return set()
    pairs = n * (n - 3) // 2
    if pairs > budget[0]:
        return None
    budget[0] -= pairs
    ratios = [(u.as_integer_ratio(), v.as_integer_ratio()) for u, v in points]
    radius = max(d for pair in ratios for _, d in pair)
    unit = radius * 2
    points = [(u * (unit // a), v * (unit // b)) for (u, a), (v, b) in ratios]
    if all(_side(points[0], points[1], p) == 0 for p in points[2:]):
        return set()
    edges = list(zip(points[-1:] + points[:-1], points))
    xs, ys = zip(*points)
    x0, x1 = min(xs) // unit, (max(xs) - 1) // unit
    y0, y1 = min(ys) // unit, (max(ys) - 1) // unit
    work = (x1 - x0 + 1) * (y1 - y0 + 1) * n
    if work > budget[0] or not _simple(edges):
        return None
    budget[0] -= work
    result = set()
    for y in range(y0, y1 + 1):
        for x in checked(range(x0, x1 + 1)):
            if _covers(edges, x * unit + radius, y * unit + radius, radius):
                result.add((x, y))
    return result
