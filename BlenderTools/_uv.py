"""按面角检查一层 UV。只读取普通 Python 数值，不获取或创建 Blender 图层。"""

from math import fsum, isfinite

from ._core import QueryError, check_time


_ISSUES = ("marked_seams", "split_edges", "split_vertices", "nonfinite_loops",
           "outside_loops", "zero_area_faces", "mirrored_faces")
UV_FIELDS = ("bounds", "islands", *_ISSUES)


def _record(result, index, limit):
    result["count"] += 1
    if len(result["indices"]) < limit:
        result["indices"].append(index)
    else:
        result["truncated"] = True


def _area(uv, start, stop):
    """相对首角计算有向面积，降低远离原点时的抵消误差。"""
    x, y = uv[start]

    def terms():
        for i in range(start + 1, stop - 1):
            check_time()
            u, v = uv[i]
            a, b = uv[i + 1]
            yield (u - x) * (b - y) - (v - y) * (a - x)

    return fsum(terms()) * 0.5


def _extend(bounds, u, v):
    if bounds is None:
        return [u, v, u, v]
    bounds[0] = min(bounds[0], u)
    bounds[1] = min(bounds[1], v)
    bounds[2] = max(bounds[2], u)
    bounds[3] = max(bounds[3], v)
    return bounds


def _connect(sides, valid, uv, epsilon, splits, limit, groups, split_ids):
    """有限面通过恰好两个面共用、两端 UV 连续的边连通。"""
    parent = list(range(len(valid)))
    sizes = [1] * len(valid)
    islands = sum(valid)

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def apart(i, j):
        return (abs(uv[i][0] - uv[j][0]) > epsilon or
                abs(uv[i][1] - uv[j][1]) > epsilon)

    for edge, uses in enumerate(sides):
        check_time()
        if not uses or len(uses) != 2:
            continue
        (f, a, b), (g, c, d) = uses
        if f == g or not (valid[f] and valid[g]):
            continue
        if apart(a, c) or apart(b, d):
            _record(splits, edge, limit)
            if split_ids is not None:
                split_ids.append(edge)
            continue
        x, y = root(f), root(g)
        if x != y:
            if sizes[x] < sizes[y]:
                x, y = y, x
            parent[y] = x
            sizes[x] += sizes[y]
            islands -= 1
    if groups is not None:
        components = {}
        for face, finite in enumerate(valid):
            check_time()
            if finite:
                components.setdefault(root(face), []).append(face)
        # 各岛按首面顺序插入。并查集的根不保证是最小面号。
        groups.update((faces[0], faces) for faces in components.values())
    return islands


def marked_seams(seams, limit):
    evidence = {"count": 0, "indices": [], "truncated": False}
    for edge, seam in enumerate(seams):
        check_time()
        if seam:
            _record(evidence, edge, limit)
    return evidence


def inspect_uv(geo, epsilon, limit, *, groups=None, split_ids=None):
    """各轴使用 UV 单位的绝对容差，面积阈值为 epsilon²。证据按当前来源从零编号。

    超出闭区间 [0, 1] 的有限面角单列。含非有限坐标的面不参与面积、边断开与岛数判定。
    同一顶点的有限面角任一轴跨度超限即为分裂。网格的缝标记独立于实际 UV 连通性。
    """
    if len(geo.edges) != len(geo.seams) or len(geo.faces) != len(geo.face_edges):
        raise QueryError("INVALID_GEOMETRY", "边与缝标记或面与邻边表数量不符。")
    result = dict.fromkeys(UV_FIELDS)
    result["marked_seams"] = marked_seams(geo.seams, limit)
    uv = geo.uv
    if uv is None:
        return result
    for key in _ISSUES:
        if key != "marked_seams":
            result[key] = {"count": 0, "indices": [], "truncated": False}

    bounds = None
    # UV 快照只需要顶点序号，无需复制坐标或读取未参与面的顶点。
    spans = {}
    sides = [None] * len(geo.edges)
    valid = []
    start = 0
    for face, vertices in enumerate(geo.faces):
        check_time()
        stop = start + len(vertices)
        if not vertices or stop > len(uv) or len(geo.face_edges[face]) != len(vertices):
            raise QueryError("INVALID_GEOMETRY", "面角、边与 UV 数量不一致。")
        finite = True
        for k, vertex in enumerate(vertices):
            check_time()
            i = start + k
            u, v = uv[i]
            if not (isfinite(u) and isfinite(v)):
                finite = False
                _record(result["nonfinite_loops"], i, limit)
            else:
                bounds = _extend(bounds, u, v)
                spans[vertex] = _extend(spans.get(vertex), u, v)
                if not (0 <= u <= 1 and 0 <= v <= 1):
                    _record(result["outside_loops"], i, limit)

            # 按两端顶点的身份对齐，不依赖相邻面的绕序。
            edge = geo.face_edges[face][k]
            j = (k + 1) % len(vertices)
            other = vertices[j]
            if (not 0 <= edge < len(geo.edges)
                    or tuple(geo.edges[edge]) not in ((vertex, other), (other, vertex))):
                raise QueryError("INVALID_GEOMETRY", "面角与引用边不符。", face=face)
            if vertex == other:
                continue
            if sides[edge] is None:
                sides[edge] = []
            if len(sides[edge]) < 3:  # 三个以上的面共用同一边时不做两面配对。
                a, b = (i, start + j) if vertex < other else (start + j, i)
                sides[edge].append((face, a, b))

        valid.append(finite)
        if finite:
            area = _area(uv, start, stop)
            if abs(area) <= epsilon * epsilon:
                _record(result["zero_area_faces"], face, limit)
            elif area < 0:
                _record(result["mirrored_faces"], face, limit)
        start = stop
    if start != len(uv):
        raise QueryError("INVALID_GEOMETRY", "面角与 UV 数量不一致。")
    if bounds is not None:
        result["bounds"] = {"min": bounds[:2], "max": bounds[2:]}
    for vertex in sorted(spans):
        check_time()
        span = spans[vertex]
        if span[2] - span[0] > epsilon or span[3] - span[1] > epsilon:
            _record(result["split_vertices"], vertex, limit)
    result["islands"] = _connect(sides, valid, uv, epsilon, result["split_edges"], limit,
                                 groups, split_ids)
    return result
