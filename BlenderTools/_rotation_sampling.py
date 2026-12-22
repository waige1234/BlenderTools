"""在同步 WXYZ 线性键间逼近原端点的短弧匀速旋转，不访问宿主。"""

from math import asin, atan2, cos, dist, hypot, sin, sqrt

from ._core import QueryError, check_time, checked
from ._keyframe_values import _EPS, _MAX_FRAME, _single


def _unit(q):
    if (not isinstance(q, (tuple, list)) or len(q) != 4
            or any(type(x) not in (float, int) or not -1.001 <= x <= 1.001 for x in q)
            or abs(hypot(*q) - 1) > 1e-5):
        raise QueryError("ROTATION_QUATERNION", "旋转键须为有限的单位四元数")
    norm = hypot(*q)
    return tuple(x/norm for x in q), norm


def _peak(alpha):
    # α 为四元数的球面夹角，物理转角的一半。归一化线性混合的角速度
    # sin(α)/(1−4t(1−t)sin²(α/2)) 等于 α 时偏差最大。两个极值对称。
    if alpha < 1e-4:
        # 小角度下用保守上界避免 1−sin(α)/α 相消。
        return alpha**3
    t = (1 - sqrt(1 - (1 - sin(alpha)/alpha)/sin(alpha/2)**2))/2
    return 2*(t*alpha - atan2(t*sin(alpha), 1 - t + t*cos(alpha)))


def _bound(alpha, left, right):
    # 两端范数 a、b 不等时对应的混合参数变为 tb/((1−t)a+tb)。
    # 它与 t 相差至多 |b−a|/(4 min(a,b))。单位端点的舍入误差在线性
    # 混合后至多取二者最大值，理想混合向量的长度至少为 cos(α/2)。
    _, a, da = left
    _, b, db = right
    return (_peak(alpha) + alpha*abs(b-a)/(2*min(a, b))
            + 2*asin(max(da, db)/cos(alpha/2)))


def _span(start, end, first, last, tolerance, max_keys, max_depth, insertions, stats):
    q, a = first
    r, b = last
    # 不翻转原键符号。半圈处短弧不唯一，负点积与保留符号的短弧不兼容。
    if sum(x*y for x, y in zip(q, r)) <= 1e-7:
        raise QueryError("ROTATION_ARC", "相邻键符号不连续或旋转接近半圈", frame=start)
    alpha = 2*asin(dist(q, r)/2)

    def split(left, right, depth):
        check_time()
        lo, hi = left[0], right[0]
        error = _bound(alpha*((hi-lo)/(end-start)), left, right)
        if not depth:
            stats["before_rad"] = max(stats["before_rad"], error)
        if error <= tolerance:
            stats["after_rad"] = max(stats["after_rad"], error)
            stats["depth"] = max(stats["depth"], depth)
            return
        if len(insertions) >= max_keys:
            raise QueryError("ROTATION_BUDGET", "四元数加密超出新增时刻预算", frame=lo)
        if depth >= max_depth:
            raise QueryError("ROTATION_DEPTH", "四元数加密达到深度限制", frame=lo)
        mid = _single((lo+hi)/2)
        if min(mid-lo, hi-mid) <= _EPS:
            raise QueryError("FRAME_PRECISION", "加密后的单精度时刻过近", frame=mid)

        # 按实际存储时刻直接从原段求 SLERP，避免逐层舍入累积。
        t = (mid-start)/(end-start)
        u, v = sin((1-t)*alpha)/sin(alpha), sin(t*alpha)/sin(alpha)
        ideal = tuple(u*x + v*y for x, y in zip(q, r))
        stored = tuple(map(_single, ideal))
        unit, norm = _unit(stored)
        center = mid, norm, dist(unit, ideal)
        insertions.append((mid, stored))
        split(left, center, depth+1)
        split(center, right, depth+1)

    split((start, a, 0.), (end, b, 0.), 0)


def refine(frames, quaternions, tolerance, max_keys, max_depth):
    """单骨加密，仅返回新键与最大角偏差上界。输入时刻为校时后的单精度帧。

    容限单位为弧度，预算按四元数时刻计。误差模型包括已存分量的范数差和新增
    分量的单精度舍入，不包括宿主求值、原时间网格舍入和源端采样损失。
    """
    if (not frames or len(frames) != len(quaternions)
            or type(tolerance) not in (int, float) or not 0 < tolerance < float("inf")
            or type(max_keys) is not int or max_keys < 0
            or type(max_depth) is not int or max_depth < 0):
        raise QueryError("INVALID_ARGUMENT", "请核对四元数时刻、误差容限、预算和最大深度")
    insertions = []
    stats = dict(before_rad=0., after_rad=0., depth=0)
    previous = None
    for frame, q in checked(zip(frames, quaternions)):
        if (type(frame) not in (float, int) or not -_MAX_FRAME <= frame <= _MAX_FRAME
                or _single(frame) != frame or previous is not None and frame-previous <= _EPS):
            raise QueryError("FRAME_PRECISION", "四元数键须为间距足够的递增单精度帧")
        current = _unit(q)
        if previous is not None:
            _span(previous, frame, last, current, tolerance, max_keys, max_depth, insertions, stats)
        previous, last = frame, current
    insertions.sort(key=lambda item: item[0])
    return insertions, stats
