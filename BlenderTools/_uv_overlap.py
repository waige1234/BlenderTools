"""不同 UV 岛之间的正面积相交。对每个岛对只保留一组见证面。"""

from ._core import QueryError, checked
from ._geometry import mesh_view
from ._queries import _DIAGNOSTIC, _context, _epsilon, _host, _invalid, _mesh_options, _target, _text
from ._uv import inspect_uv
from ._uv_islands import _sample
from ._uv_tiles import _side, _simple


OVERLAP_FIELDS = _DIAGNOSTIC + (
    "layer", "uv_layers", "island_count", "complete", "status", "invalid_faces", "budget_exhausted",
    "total", "allowed", "unexpected", "known_total", "known_unexpected", "items",
    "offset", "limit", "next_offset", "truncated",
)
_MAX_WORK = 2_000_000
_MAX_PAIRS = 50_000


def _allow_pairs(pairs):
    if type(pairs) not in (tuple, list) or len(pairs) > _MAX_PAIRS:
        _invalid("allow_pairs", "需要不超过 50000 个岛对")
    allowed = set()
    for pair in checked(pairs):
        if (type(pair) not in (tuple, list) or len(pair) != 2 or
                any(type(i) is not int or not 0 <= i <= 2**31 - 1 for i in pair) or pair[0] == pair[1]):
            _invalid("allow_pairs", "每对须为两个不同的非负 32 位有符号整数岛 id")
        key = tuple(sorted(pair))
        if key in allowed:
            _invalid("allow_pairs", "岛对重复")
        allowed.add(key)
    return allowed


class _Exhausted(Exception):
    pass


def _charge(budget, cost=1):
    budget[0] -= cost
    if budget[0] < 0:
        raise _Exhausted


def _triangles(points, budget):
    """仅对简单轮廓按 UV 自身绕序剪耳，排除零面积和无法确认的面。"""
    n = len(points)
    if n < 3:
        return None
    _charge(budget, n + n * (n - 3) // 2)
    edges = list(zip(points[-1:] + points[:-1], points))
    if not _simple(edges):
        return None
    area2 = sum(x * v - u * y for (x, y), (u, v) in edges)
    if not area2:
        return None
    if area2 < 0:
        points.reverse()
    result = []
    while len(points) > 3:
        for i, b in enumerate(checked(points)):
            _charge(budget)
            a, c = points[i - 1], points[(i + 1) % len(points)]
            turn = _side(a, b, c)
            if turn < 0:
                continue
            if turn:
                _charge(budget, len(points))
                if any(_side(a, b, p) >= 0 and _side(b, c, p) >= 0 and _side(c, a, p) >= 0
                       for p in checked(points) if p not in (a, b, c)):
                    continue
                result.append((a, b, c))
            del points[i]
            break
        else:
            return None
    if _side(*points) <= 0:
        return None
    result.append(tuple(points))
    return result


def _positive(a, b):
    # 逆时针三角形。每条边的内侧开半平面都须含对侧至少一个顶点。
    for triangle, other in ((a, b), (b, a)):
        for i, point in enumerate(triangle):
            if not any(_side(triangle[i - 1], point, p) > 0 for p in other):
                return False
    return True


def _shapes(geo, owners, invalid, budget):
    # 对所有有限面共用二进制分母，使接触和极薄覆盖均能以整数判定。
    scale = 1
    start = 0
    for index, face in enumerate(checked(geo.faces)):
        stop = start + len(face)
        if index in owners:
            for u, v in checked(geo.uv[start:stop]):
                scale = max(scale, u.as_integer_ratio()[1], v.as_integer_ratio()[1])
        else:
            invalid.append(index)
        start = stop

    def integer(x):
        num, den = x.as_integer_ratio()
        return num * (scale // den)

    shapes = []
    start = 0
    for index, face in enumerate(checked(geo.faces)):
        stop = start + len(face)
        if index in owners:
            points = [(integer(u), integer(v)) for u, v in checked(geo.uv[start:stop])]
            triangles = _triangles(points, budget)
            if triangles is None:
                invalid.append(index)
            else:
                for triangle in triangles:
                    xs, ys = zip(*triangle)
                    shapes.append((min(xs), max(xs), min(ys), max(ys), owners[index], index, triangle))
        start = stop
    return shapes


def _scan(shapes, hits, budget):
    active = []
    for shape in checked(sorted(shapes)):
        x, _end, lo, hi, island, _face, triangle = shape
        keep = []
        for other in checked(active):
            _charge(budget)
            if other[1] <= x:
                continue
            keep.append(other)
            if other[4] == island or other[3] <= lo or other[2] >= hi:
                continue
            first, second = (shape, other) if island < other[4] else (other, shape)
            pair = first[4], second[4]
            if pair not in hits and _positive(triangle, other[6]):
                if len(hits) >= _MAX_PAIRS:
                    raise _Exhausted
                hits[pair] = [first[5], second[5]]
        keep.append(shape)
        active = keep


def _report(geo, epsilon, allowed, offset, limit, *, groups=None, unexpected_ids=None):
    if groups is None:
        groups = {}
        if geo is not None:
            inspect_uv(geo, epsilon, limit, groups=groups)
    missing = sorted({i for pair in allowed for i in pair if i not in groups})
    if missing:
        raise QueryError("UV_ISLAND_NOT_FOUND", "当前层没有允许列表中的岛 id", ids=missing[:limit])
    budget = [_MAX_WORK]
    invalid = []
    hits = {}
    exhausted = False
    if geo is not None:
        owners = {f: island for island, faces in groups.items() for f in checked(faces)}
        try:
            shapes = _shapes(geo, owners, invalid, budget)
            if len(groups) > 1:
                _scan(shapes, hits, budget)
        except _Exhausted:
            exhausted = True
    complete = geo is not None and not invalid and not exhausted
    unlisted = hits.keys() - allowed
    if unexpected_ids is not None:
        unexpected_ids.update(i for pair in checked(unlisted) for i in pair)
    unexpected = len(unlisted)
    # 先列需要复查的岛对。有意共用的区域仍保留见证面。
    order = sorted(hits, key=lambda pair: (pair in allowed, pair))
    stop = offset + limit
    items = [dict(islands=list(key), faces=hits[key], allowed=key in allowed)
             for key in order[offset:stop]]
    status = ("NO_UV" if geo is None else "INCOMPLETE" if not complete else
              "EMPTY" if not groups else "FAIL" if unexpected else "PASS")
    return dict(island_count=len(groups) if geo is not None else None, complete=complete, status=status,
                invalid_faces=_sample(sorted(invalid), limit), budget_exhausted=exhausted,
                total=len(hits) if complete else None, unexpected=unexpected if complete else None,
                allowed=len(hits)-unexpected if complete else None, known_total=len(hits), known_unexpected=unexpected,
                items=items, offset=offset, limit=limit, next_offset=stop if stop < len(hits) else None,
                truncated=stop < len(hits))


def uv_overlaps(*, name=None, uid=None, source="ORIGINAL", layer=None, epsilon=1e-6,
                allow_pairs=(), offset=0, limit=10, fields=None):
    """只读检查同一网格同一层内不同 UV 岛间的正面积覆盖。接边、接点不算重叠。

    岛 id 与同来源、层和 epsilon 的 uv_islands 一致。allow_pairs 为有意共用的岛 id 对，
    如 [[0, 3]]。epsilon 仅决定连通性。items 按岛对分页，每对保留一组见证面。
    缺层、无效面或预算耗尽时 complete=False，total 与 unexpected 未知，known_* 仅为下界。
    """
    keys = _mesh_options("uv_overlaps", name, uid, source, limit, fields, offset)
    _text("layer", layer)
    epsilon = _epsilon(epsilon)
    allowed = _allow_pairs(allow_pairs)
    if "items" in keys:
        keys += tuple(k for k in ("total", "offset", "next_offset", "truncated") if k not in keys)
    keys += tuple(k for k in ("complete", "status") if k not in keys)

    def read():
        bpy, scene, view_layer = _host()
        obj = _target(scene, view_layer, name, uid)
        values = {**_context(scene, obj, source), "epsilon": epsilon}
        with mesh_view(bpy, view_layer, obj, source) as view:
            selected = view.uv_layer(layer)
            values.update(layer=selected.name if selected is not None else None, uv_layers=len(view.layers))
            geo = (view.snapshot(topology=False, layer=selected) if selected is not None else None)
        values.update(_report(geo, epsilon, allowed, offset, limit))
        return {k: values[k] for k in keys}

    return read
