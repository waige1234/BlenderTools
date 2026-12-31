"""逐个相邻 MipMap 层复核闭区间，UV 和 LOD 同时连续。"""

from fractions import Fraction
from functools import lru_cache
from math import floor, lcm

from ._atlas_continuous import _kernel, _peak
from ._atlas_local import analyze
from ._queries import _invalid


def boundaries(levels, filters, domain, continuous_lod):
    if type(continuous_lod) is not bool:
        _invalid("continuous_lod", "需要布尔值")
    if not continuous_lod:
        return sorted(levels)
    if len(levels) < 2 or tuple(filters) != ("TRILINEAR",) or domain != "CONTINUOUS":
        _invalid("continuous_lod", "请指定 CONTINUOUS、单独的 TRILINEAR 和至少两个层级")
    inside = range(floor(min(levels))+1, floor(max(levels))+1)
    return sorted(set(levels).union(inside))


def _field(tags, w, h, pixels, mapping, span, depth):
    # 完整颜色、本归属贡献和权重先做仿射混合，最后才允许除权或方向归一化。
    # 两层的纹素中心共同分区。八角同一组非负基可复用二维的成对系数界。
    base = floor(span[0])

    def kernel(level):
        return _kernel(tags, w, h, level, "TRILINEAR", pixels, mapping, None)

    fine, coarse = kernel(base), kernel(base+1)
    scale = coarse[2]//fine[2]
    unit = lcm(*(k.denominator for k in span)) << depth
    denom = unit*coarse[2]
    xs, ys = (tuple(dict.fromkeys(fine[i]+coarse[i])) for i in (3, 4))

    @lru_cache(maxsize=4096)
    def pair(tag, x, y):
        return fine[5](tag, x, y), coarse[5](tag, x, y)

    @lru_cache(maxsize=128)
    def factors(level):
        top = (level-base)*unit
        if top.denominator == 1:
            top = int(top)
        return (unit-top)*scale, top

    def color(tag, x, y, level):
        (p, a, b), (q, c, d) = pair(tag, x, y)
        m, n = factors(level)
        return (m*p+n*q, tuple(m*u+n*v for u, v in zip(a, c)), tuple(m*u+n*v for u, v in zip(b, d)))

    @lru_cache(maxsize=4)
    def reader(level):
        return kernel(level)[1]

    def sample(tag, x, y, mapping, level):
        return dict(reader(level)(tag, x, y, mapping), level=float(level))

    return xs, ys, color, sample, denom


def intervals(labels, tags, w, h, mapping, surfaces, pixels, levels, probes, depth, tolerance, limit, normal):
    def endpoint(level):
        return _peak(labels, tags, w, h, mapping, level, "TRILINEAR", True, surfaces,
                     pixels=pixels, support=True)

    # 归属权重对 LOD 仿射，每段两端即可确定权重极值。颜色和方向误差另查整个体积。
    left = endpoint(levels[0])
    for low, high in zip(levels, levels[1:]):
        right = endpoint(high)
        (support, loc, loss), at = max(((left, low), (right, high)), key=lambda item: item[0][2])
        span = Fraction(low), Fraction(high)
        xs, ys, color, sample, denom = _field(tags, w, h, pixels, mapping, span, depth)
        initial = [(*loc, Fraction(at))]
        samples = []
        for tag, x, y, lod in probes:
            if low <= lod < high or lod == high == levels[-1]:
                initial.append((tag, 2*Fraction(x), 2*Fraction(y), Fraction(lod)))
                samples.append(sample(tag, x, y, mapping, Fraction(lod)))
        row = dict(level_range=[low, high], filter="TRILINEAR", samples=samples,
                   weight_worst=dict(support["weight_worst"], level=at), missing_reference=loss == 1,
                   max_weight=support["max_weight"], error_bound=support["error_bound"])
        for k in ("max_same_object_weight", "max_foreign_weight", "max_background_weight"):
            row[k] = max(left[0][k], right[0][k])
        args = (labels, w, h, surfaces, xs, ys, False, color, sample, denom, mapping)
        if normal:
            from ._atlas_angles import analyze as directions
            directions(row, *args, *normal, initial, span)
        elif row["missing_reference"]:
            row["status"] = "FAIL"
        else:
            local = analyze(*args, depth, tolerance, limit, 255*loss, initial, span)
            row.update(local=local, status=local["status"])
        yield row
        left = right
