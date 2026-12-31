"""不同 UV 岛之间的正面积相交。对每个岛对只保留一组见证面。"""

from ._core import QueryError, checked
from ._delivery_check import _extra, _targets
from ._geometry import mesh_view
from ._plans import digest
from ._queries import _DIAGNOSTIC, _context, _epsilon, _host, _invalid, _mesh_options, _target, _text
from ._uv import inspect_uv
from ._uv_islands import _sample
from ._uv_tiles import _side, _simple


OVERLAP_DEFAULT_FIELDS = _DIAGNOSTIC + (
    "layer", "uv_layers", "island_count", "complete", "status", "invalid_faces", "budget_exhausted",
    "total", "allowed", "unexpected", "known_total", "known_unexpected", "items",
    "offset", "limit", "next_offset", "truncated",
)
OVERLAP_FIELDS = OVERLAP_DEFAULT_FIELDS + ("objects", "report_digest")
_MAX_WORK = 2_000_000
_MAX_PAIRS = 50_000


def _object_ids(ids, name, uid, source):
    if ids is None:
        return None
    if name is not None or uid is not None or source == "EDIT":
        _invalid("object_uids", "跨对象检查不能同时指定 name、uid 或 EDIT")
    if (type(ids) not in (tuple, list) or not 2 <= len(ids) <= 100
            or any(type(i) is not int or not 0 < i < 2**53 for i in ids) or len(set(ids)) != len(ids)):
        _invalid("object_uids", "需要 2 至 100 个不同对象的正整数 UID")
    return tuple(ids)


def _allow_pairs(pairs, object_uids=None, *, allow_within=False):
    if type(pairs) not in (tuple, list) or len(pairs) > _MAX_PAIRS:
        _invalid("allow_pairs", "需要不超过 50000 个岛对")
    owners = set(object_uids) if object_uids is not None else None

    def endpoint(value):
        if owners is not None:
            if (type(value) not in (tuple, list) or len(value) != 2
                    or type(value[0]) is not int or value[0] not in owners):
                _invalid("allow_pairs", "跨对象端点需要 [清单中的对象 UID, 岛 id]")
            uid, value = value
        if type(value) is not int or not 0 <= value <= 2**31 - 1:
            _invalid("allow_pairs", "岛 id 须为非负 32 位有符号整数")
        return (uid, value) if owners is not None else value

    allowed = set()
    for pair in checked(pairs):
        if type(pair) not in (tuple, list) or len(pair) != 2:
            _invalid("allow_pairs", "每对需要两个岛")
        key = tuple(sorted(endpoint(value) for value in pair))
        if key[0] == key[1] or (owners is not None and not allow_within and key[0][0] == key[1][0]):
            _invalid("allow_pairs", "不能重复指定同一个岛或在跨对象检查中允许同对象岛对")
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


def _shapes(geo, owners, invalid, budget, *, triangulate=None):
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
            triangles = (_triangles(points, budget) if triangulate is None
                         else triangulate(index, points, budget))
            if triangles is None:
                invalid.append(index)
            else:
                for triangle in triangles:
                    xs, ys = zip(*triangle)
                    shapes.append((min(xs), max(xs), min(ys), max(ys), owners[index], index, triangle))
        start = stop
    return scale, shapes


def _combine(parts):
    """逐对象提取并释放求值网格，比较前统一二进制分母。"""
    scale = max((part[0] for part in parts), default=1)
    for denominator, shapes in parts:
        if scale == denominator:
            yield from checked(shapes)
            continue
        factor = scale // denominator
        for x, end, lo, hi, island, face, tri in checked(shapes):
            yield (x * factor, end * factor, lo * factor, hi * factor, island, face,
                   tuple((u * factor, v * factor) for u, v in tri))


def _scan(shapes, hits, budget, *, cross=False, within=False):
    active = []
    # 自重叠时各岛独立扫描，不让其他岛的有意叠放消耗面间候选预算。
    key = (lambda shape: (shape[4], shape)) if within else None
    for shape in checked(sorted(shapes, key=key)):
        x, _end, lo, hi, island, _face, triangle = shape
        if within and active and active[-1][4] != island:
            active = []
        keep = []
        for other in checked(active):
            _charge(budget)
            if other[1] <= x:
                continue
            keep.append(other)
            if (not within and other[4] == island) or other[3] <= lo or other[2] >= hi:
                continue
            if cross and other[4][0] == island[0]:
                continue
            first, second = (shape, other) if island < other[4] else (other, shape)
            pair = ((island, *sorted((_face, other[5]))) if within else (first[4], second[4]))
            if pair not in hits and _positive(triangle, other[6]):
                if len(hits) >= _MAX_PAIRS:
                    raise _Exhausted
                hits[pair] = [first[5], second[5]]
        keep.append(shape)
        active = keep


def _report(geo, epsilon, allowed, offset, limit, *, groups=None, unexpected_ids=None, context=None):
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
            _, shapes = _shapes(geo, owners, invalid, budget)
            if len(groups) > 1:
                _scan(shapes, hits, budget)
        except _Exhausted:
            exhausted = True
    if unexpected_ids is not None:
        unexpected_ids.update(i for pair in checked(hits.keys() - allowed) for i in pair)
    count = len(groups) if geo is not None else None
    return _page(hits, allowed, offset, limit, count, invalid, exhausted, context=context)


def _page(hits, allowed, offset, limit, count, invalid, exhausted, *, context, cross=False,
          incomplete=False, empty=False):
    complete = count is not None and not (incomplete or invalid or exhausted)
    unexpected = len(hits.keys() - allowed)
    # 先列需要复查的岛对。有意共用的区域仍保留见证面。
    order = sorted(hits, key=lambda pair: (pair in allowed, pair))
    stop = offset + limit
    items = [dict(islands=[list(i) for i in key] if cross else list(key), faces=hits[key], allowed=key in allowed)
             for key in order[offset:stop]]
    status = ("NO_UV" if count is None and not cross else "INCOMPLETE" if not complete else
              "EMPTY" if not count or empty else "FAIL" if unexpected else "PASS")
    invalid.sort()
    result = dict(island_count=count, complete=complete, status=status, invalid_faces=_sample(invalid, limit),
                  budget_exhausted=exhausted, total=len(hits) if complete else None,
                  unexpected=unexpected if complete else None, allowed=len(hits)-unexpected if complete else None,
                  known_total=len(hits), known_unexpected=unexpected, items=items, offset=offset, limit=limit,
                  next_offset=stop if stop < len(hits) else None, truncated=stop < len(hits))
    if context is not None:
        result["report_digest"] = digest((context, count, status, invalid, exhausted, sorted(allowed),
                                          [(key, hits[key]) for key in checked(order)]))
    return result


def _entries(bpy, scene, view_layer, ids, source, layer):
    for obj in checked(_targets(scene, view_layer, ids, False)):
        row = dict(name=obj.name, uid=obj.session_uid, data_uid=obj.data.session_uid, issues=[])
        with mesh_view(bpy, view_layer, obj, source) as view:
            selected = view.layers.active if layer is None else view.layers.get(layer)
            row.update(layer=selected.name if selected is not None else None, uv_layers=len(view.layers),
                       uncounted_components=_extra(view) if source == "EVALUATED" else [])
            if row["uncounted_components"]:
                row["issues"].append("UNCOUNTED_COMPONENTS")
            if selected is None:
                row["issues"].append("NO_UV" if layer is None else "UV_LAYER_NOT_FOUND")
            geo = view.snapshot(topology=False, layer=selected) if selected is not None else None
        yield row, geo


def _cross_report(entries, context, allowed, offset, limit, *, include_within=False):
    # 一份预算覆盖所有对象。排布时连同各网格内部一起检查。
    budget = [_MAX_WORK]
    rows, parts, invalid = [], [], []
    hits = {}
    missing = {i for pair in checked(allowed) for i in pair}
    for row, geo in checked(entries):
        rows.append(row)
        row.update(island_count=None, invalid_faces=None)
        if geo is None:
            continue
        groups = {}
        inspect_uv(geo, context["epsilon"], limit, groups=groups)
        uid = row["uid"]
        row["island_count"] = len(groups)
        missing.difference_update((uid, i) for i in checked(groups))
        if budget[0] < 0:
            row["issues"].append("BUDGET_EXHAUSTED")
            continue
        owners = {f: (uid, i) for i, faces in groups.items() for f in checked(faces)}
        bad = []
        try:
            parts.append(_shapes(geo, owners, bad, budget))
            row["invalid_faces"] = len(bad)
        except _Exhausted:
            row["issues"].append("BUDGET_EXHAUSTED")
        if bad:
            row["issues"].append("INVALID_FACES")
            invalid.extend([uid, i] for i in checked(bad))
    if missing:
        raise QueryError("UV_ISLAND_NOT_FOUND", "指定对象上没有允许列表中的岛 id",
                         ids=[list(i) for i in sorted(missing)[:limit]])
    exhausted = budget[0] < 0
    nonempty = sum(bool(r["island_count"]) for r in rows)
    if (nonempty >= 2 or include_within) and not exhausted:
        try:
            _scan(_combine(parts), hits, budget, cross=not include_within)
        except _Exhausted:
            exhausted = True
    layers = {r["layer"] for r in rows}
    if context["layer"] is None and len(layers) == 1:
        context["layer"] = layers.pop()
    context.update(objects=rows)
    count = sum(r["island_count"] for r in rows) if all(r["island_count"] is not None for r in rows) else None
    result = _page(hits, allowed, offset, limit, count, invalid, exhausted, context=context,
                   cross=True, incomplete=any(row["issues"] for row in rows), empty=nonempty < 2 and not include_within)
    return {**context, **result}


def uv_overlaps(*, name=None, uid=None, source="ORIGINAL", layer=None, epsilon=1e-6,
                allow_pairs=(), offset=0, limit=10, fields=None, object_uids=None):
    """只读检查 UV 岛间的正面积覆盖。相接不计，epsilon 仅决定连通性。

    默认查单网格同一层，允许共用的岛对如 allow_pairs=[[0, 3]]。传 2 至 100 个
    object_uids 时只查不同对象之间的覆盖，要求对象模式和 ORIGINAL 或 EVALUATED。
    layer 省略时各用活动层。跨对象允许对如 [[[uid_a, 0], [uid_b, 3]]]，岛号与
    同来源及同层的 uv_islands 一致。items 按岛对分页，每对保留一组见证面。
    缺层、无效面或预算耗尽时 complete=False，total 与 unexpected 未知，known_* 仅为下界。
    """
    keys = _mesh_options("uv_overlaps", name, uid, source, limit, fields, offset)
    _text("layer", layer)
    epsilon = _epsilon(epsilon)
    ids = _object_ids(object_uids, name, uid, source)
    allowed = _allow_pairs(allow_pairs, ids)
    if ids is not None and fields is None:
        keys = OVERLAP_FIELDS
    if "items" in keys:
        keys += tuple(k for k in ("total", "offset", "next_offset", "truncated") if k not in keys)
    keys += tuple(k for k in ("complete", "status") if k not in keys)

    def read():
        bpy, scene, view_layer = _host()
        if ids is not None:
            if bpy.context.mode != "OBJECT":
                raise QueryError("WRONG_MODE", "跨对象 UV 检查需要对象模式")
            frame = (scene.frame_current, scene.frame_subframe)
            context = dict(name=None, uid=None, data_uid=None, mode="OBJECT", frame=frame[0], subframe=frame[1],
                           scope="CROSS_OBJECTS", source=source, index_basis="MESH", layer=layer,
                           uv_layers=None, epsilon=epsilon)
            entries = _entries(bpy, scene, view_layer, ids, source, layer)
            values = _cross_report(entries, context, allowed, offset, limit)
            if (scene != bpy.context.scene or view_layer != bpy.context.view_layer
                    or frame != (scene.frame_current, scene.frame_subframe)):
                raise QueryError("CONTEXT_CHANGED", "检查期间场景、视图层或帧发生改变")
            return {k: values[k] for k in keys}

        obj = _target(scene, view_layer, name, uid)
        values = {**_context(scene, obj, source), "epsilon": epsilon}
        with mesh_view(bpy, view_layer, obj, source) as view:
            selected = view.uv_layer(layer)
            values.update(layer=selected.name if selected is not None else None, uv_layers=len(view.layers))
            geo = (view.snapshot(topology=False, layer=selected) if selected is not None else None)
        context = values if "report_digest" in keys else None
        values.update(_report(geo, epsilon, allowed, offset, limit, context=context))
        if "objects" in keys:
            values["objects"] = [{k: values[k] for k in ("name", "uid", "data_uid", "layer",
                                                         "uv_layers", "island_count")}]
        return {k: values[k] for k in keys}

    return read
