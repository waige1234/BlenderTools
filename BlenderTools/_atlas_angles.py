"""连续法线方向误差。以齐次整数计算长度、点积和叉积，仅最后换算为角度。"""

from fractions import Fraction
from functools import lru_cache
from itertools import combinations_with_replacement
from math import atan2, degrees, lcm, sqrt

from ._atlas_local import _children, _coords, _extent, _lift, _pieces, _vertices
from ._core import QueryError, check_time


def _vectors(values, denom):
    own, actual, kept = values
    scale = lcm(own.denominator, *(v.denominator for v in (*actual, *kept)))

    def decode(rgb, weight):
        return tuple(2*int(v*scale)-255*weight for v in rgb)

    d, w = denom*scale, int(own*scale)
    return decode(actual, d), decode(kept, w), d, w


def _dot(u, v):
    return u[0]*v[0]+u[1]*v[1]+u[2]*v[2]


def _cross(u, v):
    a, b, c = u
    x, y, z = v
    return b*z-c*y, c*x-a*z, a*y-b*x


def _flip(u):
    return u[0], -u[1], u[2]


def _lengths(corners):
    # 两向量均须在整个区间离开 RGB8 中心的半码量化盒外接球。
    # 对双线性基的每对系数证明长度平方的严格下限，允许单轴快速判定。
    if not all(row[3] for row in corners):
        return False
    for k in (0, 1):
        if all(r[k][2] >= 2*r[k+2] for r in corners):
            continue
        if any(_dot(a[k], b[k]) <= 3*a[k+2]*b[k+2]
               for a, b in combinations_with_replacement(corners, 2)):
            return False
    return True


def _angle(square, dot, direction=0):
    if not square:
        return 180. if dot < 0 else 0.
    if not dot:
        return 90.
    if square == dot*dot:
        return 135. if dot < 0 else 45.
    # 缩放后再转浮点，兼容极小分数 LOD。给开方、atan2 和角度换算留出舍入余量。
    scale = max(square, dot*dot)
    value = degrees(atan2(sqrt(square/scale), (1 if dot > 0 else -1)*sqrt(dot*dot/scale)))
    return min(180., max(0., value+direction*max(1e-150, value*1e-12)))


def _cap(pairs):
    # 同一点的 U、V 共享双线性基。点积和叉积按 i,j 对称合并，公共系数均非负。
    # 在锐角锥中，叉积范数的三角不等式给出斜率上界。钝角时对所有项符号一致的叉积分量，
    # 求其绝对值与负点积之比的下界。点积非负的项只会减小分母且不会抵消分子。
    if all(a == b for a, b in pairs):
        return 0.
    terms = []
    for (a, b), (c, d) in combinations_with_replacement(pairs, 2):
        cross = tuple(x+y for x, y in zip(_cross(a, d), _cross(c, b)))
        terms.append((_dot(a, d)+_dot(c, b), *cross))
    dot = min(t[0] for t in terms)
    if dot < 0:
        distance = Fraction(0)
        for k in (1, 2, 3):
            if all(t[k] >= 0 for t in terms) or all(t[k] <= 0 for t in terms):
                distance += min(Fraction(abs(t[k]), -t[0]) for t in terms if t[0] < 0)**2
        return _angle(distance.numerator*distance.denominator, -distance.denominator, 1)
    return max(_angle(x*x+y*y+z*z, d, 1) for d, x, y, z in terms)


def _pairs(u, v, mismatch):
    yield u, v
    if mismatch:
        flipped = _flip(u)
        yield flipped, u
        yield flipped, v


def analyze(row, labels, w, h, surfaces, xs, ys, nearest, color, sample, denom, mapping,
            depth, tolerance, limit, normal_y, receiver_y, initial, span=()):
    mismatch = normal_y != receiver_y
    kinds = ("angle", "convention", "received") if mismatch else ("angle",)
    states = {}
    boxes = splits = 0

    @lru_cache(maxsize=4096)
    def point(tag, *pos):
        return _vectors(color(tag, *pos), denom)

    def observe(tag, pos, data=None):
        state = states[tag]
        u, v, d, weight = point(tag, *pos)
        bad = not weight or _dot(u, u) <= 3*d*d or _dot(v, v) <= 3*weight*weight
        if bad and state["invalid"] is None:
            state["invalid"] = pos
        for name, (a, b) in zip(kinds, _pairs(u, v, mismatch)):
            if not bad:
                cross = _cross(a, b)
                square, dot = _dot(cross, cross), _dot(a, b)
                lower = _angle(square, dot, -1)
                if lower > state[name]["lower"]:
                    state[name].update(lower=lower, point=pos)
            if data is not None:
                data[name+"_degrees"] = None if bad else _angle(square, dot)
        if data is not None and normal_y and not mismatch:
            data.update(convention_degrees=None if bad else 0., received_degrees=data["angle_degrees"])

    def visit(tag, box, poly, remaining, levels):
        nonlocal boxes, splits
        boxes += 1
        if not boxes % 128:
            check_time()
        if boxes > 200000:
            raise QueryError("ATLAS_ANGLE_LIMIT", "连续法线分析超过 200000 格，请降低深度或缩小检查范围")
        if tag not in states:
            states[tag] = dict(count=0, invalid=None, unresolved=False,
                               **{k: dict(lower=-1, upper=-1) for k in kinds})
        state = states[tag]
        state["count"] += 1
        locations = _vertices(box, nearest, levels)
        corners = [point(tag, *pos) for pos in locations]
        valid = _lengths(corners)
        if valid and not mismatch and all(r[3] == r[2] for r in corners) and state["angle"]["upper"] >= 0:
            return
        for pos in _lift(poly, levels) if poly else locations:
            observe(tag, pos)
        if valid:
            groups = zip(*(_pairs(u, v, mismatch) for u, v, _, _ in corners))
            caps = [_cap(group) for group in groups]
        else:
            caps = [180.] * len(kinds)
        refine = not valid or any(
            state[k]["lower"] <= tolerance < high or high-state[k]["lower"] > .01
            for k, high in zip(kinds, caps))
        if remaining and not nearest and refine and state["invalid"] is None:
            splits += 1
            for child, part, interval in _children(box, poly, levels, corners):
                visit(tag, child, part, remaining-1, interval)
            return
        state["unresolved"] |= not valid
        for k, high in zip(kinds, caps):
            if high > state[k]["upper"]:
                state[k].update(upper=high, box=box, interval=levels)

    for tag, box, poly in _pieces(labels, w, h, surfaces, xs, ys, nearest):
        visit(tag, box, poly, depth, span)
    for (tag, *pos), data in zip(initial, (row["weight_worst"], *row["samples"])):
        observe(tag, pos, data)

    def detail(tag, pos):
        if pos is None:
            return None
        x, y, *lod = pos
        result = sample(tag, Fraction(x, 2), Fraction(y, 2), mapping, *lod)
        observe(tag, pos, result)
        return result

    def describe(name, tags):
        leading = max(tags, key=lambda t: states[t][name]["lower"])
        state = states[leading][name]
        cap = states[tags[0]][name]
        low, high = state["lower"], cap["upper"]
        bad = next((detail(t, states[t]["invalid"]) for t in tags if states[t]["invalid"]), None)
        uncertain = any(states[t]["unresolved"] for t in tags)
        status = "FAIL" if bad or low > tolerance else "RISK" if uncertain or high > tolerance else "PASS"
        return dict(lower_degrees=None if low < 0 else low, upper_degrees=high,
                    worst=detail(leading, state.get("point")), invalid=bad, length_certified=not uncertain,
                    upper_box=_coords(cap["box"]), status=status, **_extent(cap))

    for name in kinds:
        order = sorted(states, key=lambda t: (-states[t][name]["upper"], t))
        row[name] = dict(**describe(name, order), depth=depth, boxes=boxes, splits=splits,
                         region_count=len(order), truncated=len(order) > limit,
                         regions=[describe(name, [t]) for t in order[:limit]])
    statuses = [row[k]["status"] for k in kinds]
    row["status"] = ("FAIL" if row["missing_reference"] or "FAIL" in statuses else
                     "RISK" if "RISK" in statuses else "PASS")
