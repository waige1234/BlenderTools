"""在接收动作副本的局部区间锁定求值时刻。保留校时后的存键与手柄。"""

from struct import pack, unpack

from ._clip_timing import NEAR
from ._core import checked
from ._keyframe_values import _single
from ._source_edge import _centers, _spans
from ._source_neighbors import _blend


def boundary(c, width, ratio):
    """向中心取整到源场景可表示的最后一个平台时刻，再投影到接收时钟。"""
    t = _single(c+NEAR*width)
    if abs(t-c) > NEAR*abs(width):
        bits, = unpack("I", pack("f", t))
        t, = unpack("f", pack("I", bits+(-1 if width > 0 else 1)))
    x = t*ratio
    return _single(int(x)+_single(x-int(x)))


def _fit_side(fit, keys, c, b, sign, scale, ratio):
    left, right = sorted((c, b))
    available = [i for i in range(left+1, right) if i not in fit.holdout and i not in fit.bounds]
    inside = [i for i in keys if left < i < right]
    if not available or any(fit.frames[i] in fit.probes for i in inside):
        return None
    old = fit.score(keys)
    best = None
    previous = fit.shifts.copy()
    for i in inside:
        fit.shifts.pop(i, None)
    center = fit.frames[c]
    for width in sorted({1., scale}, reverse=True):
        if width not in (.5, 1., 2.) or width*ratio <= 1:
            continue
        end = boundary(center, sign*width, ratio)
        if sign*(end-fit.stored[c]) <= NEAR:
            continue
        lo, hi = sorted((fit.stored[c], end))
        near = [i for i in available if lo <= fit.evaluated[i] <= hi]
        # 只覆盖有内外实测证据的短平台。独立留出点不能判断取舍。
        if not near or len(near) == len(available) or any(
                not lo <= fit.evaluated[i] <= hi
                for i in available if abs(fit.frames[i]-center) <= NEAR*width):
            continue
        if any(any(v > fit.options[k] for k, v in _blend(
                fit.rest, fit.root, fit.rows, fit.rotations, c, c, i, 0.).items()) for i in near):
            continue
        # 新窗口不能覆盖原中点或其他键。投影后仍须留有严格间隔。
        if any(lo <= fit.evaluated[i] <= hi for i in fit.bounds if left < i < right):
            continue
        trial = sorted(set(keys)-set(inside))
        fit.windows[c, sign] = (lo, hi)
        fit.cache.clear()
        paths = [trial]
        if b not in trial and len(trial) < len(keys):
            paths.append(sorted(trial+[b]))
        for path in paths:
            new = fit.score(path)
            if fit._safe(old, new) and new[0]+1 < old[0]:
                option = (new[0], len(path), path, sign*width, lo, hi)
                if best is None or option < best:
                    best = option
        del fit.windows[c, sign]
    fit.cache.clear()
    if not best:
        fit.shifts = previous
        return None
    fit.windows[c, sign] = best[-2:]
    return best[2], best[3]


def refine(fit, keys, hints, ratio, scale):
    # 同时保护初选与上档。已由 EDGE 消除的超差不能在释放补键时重新出现。
    previous = [fit._measure(keys, fit.bounds, continuous=flag) for flag in (False, True)]
    fit.bounds = {i: tuple({k: min(v, previous[j][i][k]) for k, v in cap.items()}
                          for j, cap in enumerate(pair)) for i, pair in fit.bounds.items()}
    fit.cache.clear()
    centers = {fit.frames[i] for i in fit.base} | set(hints).intersection(fit.frames[i] for i in keys)
    held = sorted(fit.frames[i] for i in fit.bounds)
    result = []
    for center, mid, other, sign in _spans(centers, held):
        if len(result) >= 16:
            break
        c, b = fit.index[center], fit.index[other]
        if fit.stored[c] is None or abs(mid-center) <= NEAR:
            continue
        plan = _fit_side(fit, keys, c, b, sign, scale, ratio)
        if plan:
            keys, width = plan
            result.append([center, width])
    return keys, sorted(result)


def validate(meta, held, probes):
    """接收时从原候选重建短窗，不接受任意时间范围或跨中点的钳制。"""
    data = meta["adaptive"]
    stats = data["stats"]
    info = stats["neighbors"]
    rows = info["windows"]
    if type(rows) is not list or len(rows) > 16:
        return None
    centers = _centers(meta["start"], meta["end"], info["seed"], stats["hints"]["keys"])
    base = {c for c in centers if c*8 % 1 == 0}
    keys = base | {x["frame"] for x in data["samples"]}
    spans = {(c, s): (m, b) for c, m, b, s in _spans(centers & keys, held)}
    ratio = info["target_rate"]/(meta["fps"]/meta["fps_base"])
    allowed, seen = set(), set()
    for row in checked(rows):
        if (type(row) is not list or len(row) != 2 or any(type(t) is not float for t in row)
                or abs(row[1]) not in (.5, 1., 2.)):
            return None
        c, width = row
        sign = 1 if width > 0 else -1
        if (c, sign) in seen or (c, sign) not in spans or abs(width)*ratio <= 1:
            return None
        seen.add((c, sign))
        m, b = spans[c, sign]
        end = boundary(c, width, ratio)
        if (b not in probes or abs(m-c) <= NEAR*abs(width)
                or sign*(end-_single(c*ratio)) <= NEAR or sign*(_single(m*ratio)-end) <= 0
                or any(min(c, b) < t < max(c, b) for t in keys)):
            return None
        allowed.add(b)
    return allowed if rows == sorted(rows) else None


def schedule(info, source, target):
    spans = []
    for c, width in info["windows"]:
        anchor = _single(c/source*target)
        end = boundary(c, width, target/source)
        spans.append([min(anchor, end), max(anchor, end), anchor])
    return sorted(spans)
