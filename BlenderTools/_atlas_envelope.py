"""RAW RGB8 的同归属半径上界。层级及逐级可精确减半的尺寸由入口核准。"""

from functools import lru_cache
from math import ceil, floor, nextafter

from ._core import check_time


def _phases(length, step, p):
    """只枚举细块两端的 p 个邻居、各段端点和块中心两侧。"""
    for start in range(0, length, step):
        end = start+step
        if step <= 2*p+2:
            yield from range(start, end)
        else:
            # 距块两端都至少 p 时，整个供体区间属于同一细块和粗块。
            # 每层轴权重在块中心两侧分段仿射，固定另一轴后只需区间端点。
            # 粗块中心也是细块边界，或两层已在该轴合并。
            yield from range(start, start+p+1)
            yield start+step//2-1
            yield start+step//2
            yield from range(end-p-1, end)


def _inside(i, offset, side, length, p):
    """该轴在 i±p 内的权重分子，分母为 2*side²。offset 是格内位置的两倍。"""
    left = i % side
    right = side-left-1
    count = 1+min(p, left)+min(p, right)
    delta = 2*left+offset-side
    if delta == 0 or (delta < 0 and i < side) or (delta > 0 and i >= length-side):
        return 2*side*count
    adjacent = min(side, max(0, p-(left if delta < 0 else right)))
    return (2*side-abs(delta))*count+abs(delta)*adjacent


@lru_cache(maxsize=512)
def _axis(length, fine, coarse, p, continuous):
    """同时记录同一位置的细、粗层本岛贡献。每个分母均为 2*coarse²。"""
    # 两层 BOX 对齐，只需首块、任意内块和末块。三种类型保留钳制差异。
    length = min(length, 3*coarse)
    ratio = (coarse//fine)**2
    # 各层在相邻纹素中心之间双线性，矩形上极值必在角点。
    # 当细层为 LOD 0 时，像素中心也可能是格内折点。
    offsets = ((0, 1, 2) if fine == 1 else (0, 2)) if continuous else (1,)
    pairs = set()
    for i in _phases(length, fine, p):
        for offset in offsets:
            a = _inside(i, offset, fine, length, p)*ratio
            b = _inside(i, offset, coarse, length, p) if coarse != fine else a
            pairs.add((a, b))
    # 若另一相位的细、粗层本岛权重都不更大，当前相位不可能更坏。
    frontier = []
    for pair in sorted(pairs):
        if not frontier or pair[1] < frontier[-1][1]:
            frontier.append(pair)
    return tuple(frontier)


def _weight(size, level, mode, p, continuous):
    """返回最大外来权重的整数分子、分母。包括同岛以外的对象、岛和空白。"""
    check_time()
    w, h = size
    low = 1 << floor(level)
    high = 1 << ceil(level)
    sx, sy = min(w, high), min(h, high)
    if mode == "NEAREST":
        # 闭格两端取格内侧极限，整个原始像素只查所在 BOX。靠边的相位最差。
        area = sx*sy
        return area-min(p+1, sx)*min(p+1, sy), area
    xs = _axis(w, min(w, low), sx, p, continuous)
    ys = _axis(h, min(h, low), sy, p, continuous)
    numerator, denominator = level.as_integer_ratio()
    blend = numerator % denominator
    total = 4*(sx*sy)**2*denominator
    # 两层共用采样位置。分别取各层最坏值再插值会高估所需半径。
    retained = min((denominator-blend)*a*c+blend*b*d for a, b in xs for c, d in ys)
    return total-retained, total


def _measure(size, level, mode, p, continuous):
    num, den = _weight(size, level, mode, p, continuous)
    # 判定与向上取整全用整数，包括极接近整数的层级。显示权重也不能向下舍入。
    error = (num*255+den-1)//den
    value = num/den
    a, b = value.as_integer_ratio()
    if a*den < b*num:
        value = nextafter(value, 1.)
    return value, error


def bound(size, level, mode, max_error, continuous):
    """给出达到指定码值容限的最小半径，超预算时报告 64 像素处的实际界。"""
    def at(p):
        return _measure(size, level, mode, p, continuous)

    # 每增加一圈同归属供体，外来权重只会减少。
    lo, hi = -1, 64
    weight, error = at(hi)
    if error <= max_error:
        while hi-lo > 1:
            mid = (lo+hi)//2
            candidate, limit = at(mid)
            if limit <= max_error:
                hi, weight, error = mid, candidate, limit
            else:
                lo = mid
    previous = hi-1 if hi else None
    prior_weight, prior_error = at(previous) if previous is not None else (None, None)
    return dict(margin_px=hi if error <= max_error else None, tested_margin_px=hi,
                max_weight=weight, error_bound=error, previous_margin_px=previous,
                previous_max_weight=prior_weight, previous_error_bound=prior_error)
