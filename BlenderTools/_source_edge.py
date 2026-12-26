"""保护原中点的短平台收窄与长平台过渡。只改补采，保留实测值的来源。"""

from bisect import bisect_left

from ._clip_timing import NEAR
from ._core import checked
from ._keyframe_values import _single
from ._source_neighbors import _STEP, _METRICS, _OFFSETS, _blend


_WIDTHS = (2., 2.25, 2.75, 3., 3.25)
RESERVE = 26+2*(1+2*len(_WIDTHS))


def _spans(centers, held):
    for c in checked(sorted(centers)):
        j = bisect_left(held, c)
        for m in held[max(0, j-1):j+1]:
            if abs(m-c) <= _OFFSETS[-1]*_STEP:
                yield c, m, 2*m-c, 1 if m > c else -1


def _centers(start, end, seed, hints):
    return {start+i/8 for i in range((end-start)*8+1)} | set(seed).intersection(hints)


def edge_grid(start, end, seed, probes, midpoints, sides, hints):
    """左右对称的候选仅取相邻原探测点之间，绝对奇半步、奇八分步留给外部复核。"""
    times = set()
    for c, m, b, sign in _spans(_centers(start, end, seed, hints), midpoints):
        offsets = [m+s*w*_STEP for s in (-1, 1) for w in _WIDTHS]
        offsets.append(c+sign*2.75*_STEP)
        times.update(x for x in offsets if min(c, b) < x < max(c, b)
                     and _single(x) == x and x*65536 % 2 != 1 and x*262144 % 2 != 1)
    times.difference_update(probes, midpoints, sides)
    return times


def _narrow(fit, keys, c, m, sign, radius):
    # 接收端的直接取键半径短于半步时，在源平台两侧各留约 1.5 个接收半径。
    # 避开斜坡过长导致的边缘低估，同时保留足够的双侧间隔。
    center = fit.frames[c]
    inside = [i for i in keys if min(center, m) < fit.frames[i] < max(center, m)]
    if len(inside) < 2:
        return keys
    available = [i for i in fit.sides if min(center, m) < fit.frames[i] < max(center, m)]
    if len(available) < 2:
        return keys
    pair = [min(available, key=lambda i: abs(sign*(fit.frames[i]-center)-offset))
            for offset in (NEAR-1.5*radius, NEAR+1.5*radius)]
    if len(set(pair)) < 2 or set(pair) == set(inside):
        return keys
    trial = sorted(set(keys).difference(inside).union(pair))
    old, new = fit.score(keys), fit.score(trial)
    # 邻域峰值允许万分之一的相对浮动。原候选与中点的硬约束不加余量。
    if new is None or any(new[1][k] > max(old[1][k]*(1+1e-4), fit.options[k]) for k in _METRICS):
        return keys
    return trial if new[0] < old[0] else keys


def _bridge(fit, c, m, b, sign, radius, scale, available):
    """源平台在原中点之前刚结束。把外侧端点的实测值提前，保持中点两侧等距。"""
    center = fit.frames[c]
    distance = abs(m-center)
    edge = NEAR*scale
    if not 0 < distance-edge < radius+_STEP or edge <= NEAR or b in fit.base:
        return None
    # 只在实测姿势发生明显变化且内点仍在平台上时采用。不同步移动独立形态峰。
    def change(i):
        return _blend(fit.rest, fit.root, fit.rows, fit.rotations, c, c, i, 0.)

    span = change(b)
    if (span["shape"] > 2*fit.options["shape"]
            or all(span[k] <= 2*fit.options[k] for k in ("angle_rad", "position_m"))):
        return None
    best = None
    for steps in _WIDTHS:
        w = steps*_STEP
        u, v = fit.index.get(m-sign*w), fit.index.get(m+sign*w)
        if (not radius < w < distance or u not in available or v not in available
                or any(value > fit.options[k] for k, value in change(u).items())):
            continue
        fit.shifts[v] = b
        fit.cache.clear()
        score = fit.score(sorted((c, u, v, b)))
        del fit.shifts[v]
        if score is None:
            continue
        # 线性近似平台末端、外侧键开始直接取值处的最大等效时间偏差。无需读取留出点。
        worst = max(distance*(edge-distance+w)/w, distance-w+radius)
        option = (worst, score[0], u, v)
        if best is None or option < best:
            best = option
    fit.cache.clear()
    return best[2:] if best else None


def _trim(fit, keys, fixed, limit):
    """用代价增加最小的可删邻键腾出名额。原键、初选保留键和过渡组不可拆。"""
    while len(keys) > limit:
        best = None
        for a, i, b in checked(zip(keys, keys[1:], keys[2:])):
            if i in fixed:
                continue
            merged = fit.segment(a, b)
            if merged is not None:
                cost = merged[0]-fit.score([a, i, b])[0]
                if best is None or cost < best[0]:
                    best = cost, i
        if best is None:
            return False
        keys.remove(best[1])
    return True


def refine(fit, anchors, selected, hints, ratio, scale):
    radius = NEAR/ratio
    centers = {fit.frames[i] for i in fit.base} | set(hints).intersection(fit.frames[i] for i in anchors)
    held = sorted(fit.frames[i] for i in fit.bounds)
    available = set(fit.sides)
    keys = selected.copy()
    fixed = set(anchors)
    bridges = []
    for t, mid, other, sign in _spans(centers, held):
        c, b = fit.index[t], fit.index[other]
        pair = _bridge(fit, c, mid, b, sign, radius, scale, available)
        if pair:
            bridges.append((c, b, *pair))
        elif radius < .5*_STEP and scale >= 1:
            keys = _narrow(fit, keys, c, mid, sign, radius)
    if not bridges:
        return keys
    old = fit.score(keys)
    trial = set(keys)
    for c, b, u, v in bridges:
        if b in fit.shifts.values() or any(min(c, b) < i < max(c, b) for i in fixed):
            continue
        trial.difference_update(range(min(c, b)+1, max(c, b)))
        fixed.update((c, b, u, v))
        trial.update((b, u, v))
        fit.shifts[v] = b
    fit.cache.clear()
    trial = sorted(trial)
    if (fit.score(trial) is not None and _trim(fit, trial, fixed, len(selected))
            and fit._safe(old, fit.score(trial))):
        return trial
    fit.shifts.clear()
    fit.cache.clear()
    return keys


def validate(data, start, end, probes, held, sides):
    """重算所有允许的配对，外侧值须与保留的伴随探测键完全一致。"""
    stats = data["stats"]
    r, samples = stats["neighbors"], data["samples"]
    limit, pairs = r["limit"], r["shifts"]
    if (type(limit) is not int or not len(samples) <= limit <= data["options"]["max_keys"]
            or type(pairs) is not list or len(pairs) > limit):
        return False
    centers = _centers(start, end, r["seed"], stats["hints"]["keys"])
    rows = {row["frame"]: row for row in samples}
    allowed = {}
    probes = set(probes)
    for c, m, b, sign in _spans(centers, held):
        if b not in rows or b not in probes or b*8 % 1 == 0 or (c*8 % 1 and c not in rows):
            continue
        for w in _WIDTHS:
            u, v = m-sign*w*_STEP, m+sign*w*_STEP
            if sign*(u-c) > 0 and u in sides and v in sides:
                allowed[v, b] = u
    last, used, inner = start, set(), set()
    for pair in pairs:
        if type(pair) is not list or len(pair) != 2 or any(type(t) is not float for t in pair):
            return False
        v, b = pair
        u = allowed.get((v, b))
        if (v <= last or b in used or u not in r["added"] or v not in r["added"]
                or v not in rows or dict(rows[v], frame=b) != rows[b]):
            return False
        last = v
        used.add(b)
        inner.add(u)
    return inner.isdisjoint(v for v, _ in pairs)
