"""求单次根平移的最小最大支撑误差，最多八个世界空间需求。"""

from itertools import combinations
from math import dist, gcd, hypot, isfinite
from sys import float_info

from ._core import QueryError, check_time, checked
from ._retarget_map import _cross, _dot
from ._retarget_motion import _sub


def _integers(rows, limit):
    """浮点数均有二的幂分母。共用分母后，判定共面和包含关系无需绝对容差。"""
    if (not isinstance(rows, (list, tuple)) or not 1 <= len(rows) <= limit
            or any(not isinstance(v, (list, tuple)) or len(v) != 3
                   or any(type(x) not in (int, float) or not -float_info.max <= x <= float_info.max
                          for x in v) for v in rows)):
        raise QueryError("INVALID_ARGUMENT", "需要限定数量的有限三维向量", limit=limit)
    ratios = [[x.as_integer_ratio() for x in v] for v in rows]
    unit = max(b for v in ratios for _, b in v)
    return [tuple(a * (unit // b) for a, b in v) for v in ratios], unit


def _project(points, axes):
    """正交投影为 q / d，保留整数分子和共同分母。"""
    if axes is None:
        return points, 1, 3
    basis, _ = _integers(axes, 3)
    if (any(abs(hypot(*v) - 1) > 1e-5 for v in axes)
            or any(abs(_dot(u, v)) > 1e-5 for u, v in combinations(axes, 2))):
        raise QueryError("INVALID_TRANSFORM", "可用根位置轴须为单位正交向量")
    dim = len(basis)
    if dim == 3:
        return points, 1, dim
    # 直线沿轴投影，平面减去沿法向的投影。
    n = basis[0] if dim == 1 else _cross(*basis)
    factor = gcd(*n)
    n = [x // factor for x in n]
    d = _dot(n, n)
    projected = []
    for p in points:
        along = _dot(p, n)
        projected.append(tuple(v*along if dim == 1 else x*d - v*along for x, v in zip(p, n)))
    return projected, d, dim


def _det(rows):
    if len(rows) == 1:
        return rows[0][0]
    if len(rows) == 2:
        (a, b), (c, d) = rows
        return a*d - b*c
    return _dot(rows[0], _cross(rows[1], rows[2]))


def _weights(matrix, rhs):
    """对称 Gram 方程。分母为零或权重非正时，该组可由更小的支撑集处理。"""
    denominator = _det(matrix)
    if not denominator:
        return None
    first, weights = denominator, []
    for i in range(len(rhs)):
        # 矩阵对称，克拉默法则中替换行与替换列等价。
        w = _det(matrix[:i] + [rhs] + matrix[i+1:])
        first -= w
        if w <= 0 or first <= 0:
            return None
        weights.append(w)
    return [first, *weights]


def _center(points, q, d, dim, unit):
    # 最优中心在最远点投影的凸包内，故只需检查至多 dim+1 个等距点。
    # 距离平方相减后，常数项仍取原三维长度，包含轴外无法修正的残差。
    norms = [d * _dot(p, p) for p in points]
    indices = range(len(points))
    for count in range(1, min(dim+1, len(points)) + 1):
        for active in checked(combinations(indices, count)):
            base, *others = active
            weights = [1]
            if others:
                dp = [_sub(points[i], points[base]) for i in others]
                dq = [_sub(q[i], q[base]) for i in others]
                matrix = [[2*_dot(u, v) for v in dq] for u in dp]
                rhs = [norms[i] - norms[base] - 2*_dot(q[base], u) for i, u in zip(others, dp)]
                weights = _weights(matrix, rhs)
                if not weights:
                    continue
            total = sum(weights)
            center = [_dot(weights, col) for col in zip(*(q[i] for i in active))]
            bound = total*norms[base] - 2*_dot(center, points[base])
            if all(total*norms[i] - 2*_dot(center, points[i]) <= bound for i in indices):
                try:
                    return [x / (unit*d*total) for x in center]
                except OverflowError as exc:
                    raise QueryError("INVALID_RESULT", "根平移超过数值范围") from exc
    raise QueryError("INVALID_RESULT", "无法核准共同根平移")


def fit(vectors, axes=None):
    """返回最小包围球的中心与实际最大距离。可限制中心在一至三条世界轴张成的空间内。"""
    check_time()
    points, unit = _integers(vectors, 8)
    points = sorted(set(points))
    q, d, dim = _project(points, axes)
    center = _center(points, q, d, dim, unit)
    radius = max(dist(center, v) for v in vectors)
    if not isfinite(radius):
        raise QueryError("INVALID_RESULT", "支撑点误差超过数值范围")
    return center, radius
