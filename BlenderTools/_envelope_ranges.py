"""合并局部包络。空档让原曲线直接通过，恒值平台避免单精度权重的重复舍入。"""

from struct import Struct

from ._component_corners import _next
from ._keyframe_values import _single

_FLOAT = Struct("!f")
_BITS = Struct("!I")


def _bits(x):
    return _BITS.unpack(_FLOAT.pack(x))[0]


def _plateau(a, b, v):
    # 两端在同一浮点间距内，按二的幂分段。实测偶数尾位能避免中间加权的半单位偏差。
    # 对奇数尾位或跨指数区间的长平台，由两段包络分别延伸首末值。
    lo, hi = _bits(a), _bits(b)
    if hi-lo <= 1:
        return []
    if lo >> 23 != hi >> 23 or _bits(v) % 2 or (hi-lo).bit_count() > 7:
        return None
    extra = []
    while (hi-lo) & (hi-lo-1):
        lo += 1 << ((hi-lo).bit_length()-1)
        extra.append(_FLOAT.unpack(_BITS.pack(lo))[0])
    return extra


def _pieces(a, b, points):
    # 合并连续的相同值，平台与非恒定区间的交界保持原时刻。
    raw = {x: y for x, y in points if a <= x <= b}
    raw[a], raw[b] = points[0][1], points[-1][1]
    knots = sorted(raw.items())
    left, seq, j = a, [], 0
    while j < len(knots):
        t, value = knots[j]
        k = j
        while k+1 < len(knots) and knots[k+1][1] == value:
            k += 1
        end = knots[k][0]
        seq.append([t, value, value])
        if end > t:
            more = _plateau(t, end, value)
            if more is None:
                if end == b:
                    yield left, b, seq
                    return
                if len(seq) > 1:
                    yield left, _next(end, -1), seq
                    left = end
                seq = []
            else:
                seq.extend([x, value, value] for x in more)
            seq.append([end, value, value])
        j = k+1
    if seq:
        yield left, b, seq


def schedule(spans, *, shape):
    """形态修正中段舍入。姿势动态段保持局部范围，只合并不相交的单点平台。"""
    if shape:
        return combine(spans)
    holds = [s for s in spans if len(s[2]) == 1]
    if len(holds) < 2:
        return spans
    curves = [s for s in spans if len(s[2]) > 1]
    if any(a <= r and b >= l for a, b, _ in holds for l, r, _ in curves):
        return spans
    return curves + combine(holds)


def combine(spans):
    """不跨越未核准的重叠或长空档。单精度空档两侧必须各有一个独立时刻。"""
    if not spans:
        return []
    ordered = []
    for a, b, points in spans:
        if any(not 0 < t or _single(t) != t for t in (a, b)):
            return spans
        if a == b:
            # 时钟碰撞只覆盖一个边界时刻。
            for row in ordered:
                if row[1] == a and len(row[2]) == 1 and row[0] < a:
                    row[1] = _next(a, -1)
                elif row[0] == a and len(row[2]) == 1 and row[1] > a:
                    row[0] = _next(a, 1)
        ordered.append([a, b, points])
    ordered.sort(key=lambda r: r[0])
    if any(x[1] >= y[0] for x, y in zip(ordered, ordered[1:])):
        return spans
    result = []
    for a, b, points in ordered:
        for l, r, seq in _pieces(a, b, points):
            if result and result[-1][1] < l:
                prior = result[-1]
                start = _next(prior[1], 1)
                stop = _next(l, -1)
                # 两时刻之比不超过二，单精度减法精确，单位权重不改变输入。
                if prior[2][-1][0] == prior[1] and seq[0][0] == l and start <= stop <= 2*start:
                    prior[2].append([start, 0., 1.])
                    if start < stop:
                        prior[2].append([stop, 0., 1.])
                    prior[2].extend(seq)
                    prior[1] = r
                    continue
            result.append([l, r, seq])
    if len(result) > len(spans) or sum(len(p) for _, _, p in result) > 512:
        return spans
    # 宿主在控制点范围外延用端值。合并完成后再裁掉首尾重复平台，
    # 保留中间每个透传边界和原来的修改器生效范围。
    for row in result:
        points = row[2]
        i, j = 0, len(points)-1
        while i < j and points[i][1:] == points[i+1][1:]:
            i += 1
        while j > i and points[j][1:] == points[j-1][1:]:
            j -= 1
        row[2] = points[i:j+1]
    return result
