"""在固定读数中比较不同键数的局部路径，再按片段预算组合。"""

from bisect import bisect_left, bisect_right

from ._clip_timing import NEAR
from ._core import checked
from ._source_refine import _METRICS


def _crosses_edge(fit, i, a, b, radii):
    """若新键的直接取值范围跨过预计平台边界，不能靠键上的零误差证明邻域安全。"""
    time = fit.stored[i]
    if time is None:
        return True
    return any(abs(abs(time-fit.stored[j])-radius) <= NEAR
               for j in (a, b) for radius in radii)


def _choices(fit, a, b, original, limit, radii):
    """每条边都须独立通过间距、候选和原中点检查。保留原保护方案作回退。"""
    old = fit.score([a, *original, b])
    if all(old[1][k] <= fit.options[k] for k in _METRICS):
        return {len(original): (0., original)}
    pool = fit.sides[bisect_right(fit.sides, a):bisect_left(fit.sides, b)]
    if not pool or len(pool) > 32:
        return {len(original): (0., original)}

    candidates = [i for i in pool if i in original or not _crosses_edge(fit, i, a, b, radii)]
    depth = min(limit, 4, len(candidates))

    def weight(cost, peak):
        # 峰值罚分与固定区间的读数数量成比例，避免只降低多数小误差。
        return cost+len(pool)*max(1., peak)**2

    baseline = weight(old[0], max(old[1][k]/fit.options[k] for k in _METRICS))
    best = {len(original): (0., original)}
    # (末端, 已用键数) 保留一个最优前缀，保留完整保护路径，不假定前缀最优等于全局最优。
    layer = {a: (0., 0., ())}
    for n in range(depth+1):
        next_layer = {}
        for u, (cost, peak, path) in checked(layer.items()):
            for v in [b, *candidates]:
                if v <= u or (v != b and n == depth):
                    continue
                part = fit.segment(u, v)
                if not fit._safe(old, part):
                    continue
                high = max(peak, *(part[1][k]/fit.options[k] for k in _METRICS))
                total = cost+part[0]
                value = weight(total, high)
                if v == b:
                    proposal = value-baseline, path
                    if value <= baseline and (n not in best or proposal[0] < best[n][0]):
                        best[n] = proposal
                elif v not in next_layer or value < weight(*next_layer[v][:2]):
                    next_layer[v] = total, high, path+(v,)
        if not next_layer:
            break
        layer = next_layer
    return best


def optimize(fit, anchors, baseline, ratio, scale):
    """固定原键和试删后保留的初选键。全片在同一键数预算内选择各区间的组合。"""
    # 形态按活动动作，姿势可能经 NLA 缩放。两种半径均折为目标帧。
    radii = {NEAR*ratio, NEAR*ratio*scale}
    limit = len(baseline)-len(anchors)
    plans = {0: (0., ())}
    fixed = list(anchors)
    for a, b in checked(zip(anchors, anchors[1:])):
        original = tuple(baseline[bisect_right(baseline, a):bisect_left(baseline, b)])
        choices = _choices(fit, a, b, original, limit, radii)
        if len(choices) == 1 and choices[len(original)][1] == original:
            fixed.extend(original)
            continue
        updated = {}
        for used, (cost, path) in plans.items():
            for n, (value, extra) in choices.items():
                count = used+n
                if count <= limit:
                    candidate = cost+value, path+extra
                    if count not in updated or candidate < updated[count]:
                        updated[count] = candidate
        plans = updated
    available = len(baseline)-len(fixed)
    _, _, chosen = min((cost, n, path) for n, (cost, path) in plans.items() if n <= available)
    return sorted(fixed+list(chosen))
