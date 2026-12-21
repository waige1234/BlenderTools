"""只读几何快照的拓扑诊断。证据按快照中的顶点、边、面序号分组。"""

from array import array
from itertools import product
from math import dist, floor, hypot, isfinite

from ._core import QueryError, check_time


TOPOLOGY_FIELDS = (
    "isolated_vertices", "duplicate_vertices", "disconnected_vertices", "short_edges", "duplicate_edges",
    "wire_edges", "boundary_edges", "multi_face_edges", "non_manifold_edges",
    "winding_conflicts", "duplicate_faces", "degenerate_faces", "invalid_normals",
    "invalid_materials",
)
_NEIGHBORS = tuple(product((0, -1, 1), repeat=3))


def _cell(value, epsilon):
    ratio = value / epsilon
    if isfinite(ratio):
        return floor(ratio)
    # 即使 epsilon 极小，也可用原始分数求格号。
    num, den = value.as_integer_ratio()
    step, scale = epsilon.as_integer_ratio()
    return num * scale // (den * step)


def _has_neighbor(cells, key, point, epsilon):
    x, y, z = key
    for dx, dy, dz in _NEIGHBORS:
        for candidate in cells.get((x + dx, y + dy, z + dz), ()):
            check_time()
            if dist(candidate, point) <= epsilon:
                return True
    return False


def _duplicates(vertices, epsilon):
    """每个与任一先前顶点足够接近的后续点计一次，保留链式邻接。"""
    cells = {}
    exact = set()
    for i, point in enumerate(vertices):
        check_time()
        point = tuple(point)
        if not all(map(isfinite, point)):
            raise QueryError("INVALID_RESULT", "顶点坐标含非有限值。", vertex=i)
        if epsilon == 0:
            if point in exact:
                yield i
            exact.add(point)
        else:
            key = tuple(_cell(x, epsilon) for x in point)
            bucket = cells.setdefault(key, set())
            if point in bucket or _has_neighbor(cells, key, point, epsilon):
                yield i
            bucket.add(point)


def _rotation(face):
    """求字典序最小的循环移位。对重复顶点的异常面也保持线性复杂度。"""
    n = len(face)
    ring = face + face
    i, j, k = 0, 1, 0
    while i < n and j < n and k < n:
        check_time()
        a, b = ring[i + k], ring[j + k]
        if a == b:
            k += 1
            continue
        if a > b:
            i += k + 1
            if i == j:
                i += 1
        else:
            j += k + 1
            if j == i:
                j += 1
        k = 0
    start = min(i, j)
    return ring[start:start + n]


def _area(vertices, face):
    """以第一角为原点累加有向三角形面积向量，取其模。"""
    x0, y0, z0 = vertices[face[0]]
    nx = ny = nz = 0.0
    ax = ay = az = 0.0
    for index in face[1:]:
        check_time()
        x, y, z = vertices[index]
        bx, by, bz = x - x0, y - y0, z - z0
        nx += ay * bz - az * by
        ny += az * bx - ax * bz
        nz += ax * by - ay * bx
        ax, ay, az = bx, by, bz
    return 0.5 * hypot(nx, ny, nz)


def _root(parent, node):
    while parent[node] >= 0:
        up = parent[node]
        if parent[up] >= 0:
            parent[node] = parent[up]
        node = up
    return node


def _join(parent, left, right):
    """按大小合并面扇。负值为根节点所辖端点数的相反数。"""
    a, b = _root(parent, left), _root(parent, right)
    if a == b:
        return
    if parent[a] > parent[b]:
        a, b = b, a
    parent[a] += parent[b]
    parent[b] = a


def inspect_topology(geo, epsilon, limit):
    """位置、边长以对象局部坐标计，面退化阈值为 epsilon 的平方。

    重复边和面按顶点身份判定，忽略起点和绕序。非流形边按不同邻面数不为 2
    判定，恰有两个邻面但同向经过公共边的情形另列 winding_conflicts。
    同顶点处共用邻边的面相连。含多个互不连通面扇的顶点记为 disconnected_vertices，
    孤点和线框边不产生面扇。
    """
    results = {k: {"count": 0, "indices": [], "truncated": False} for k in TOPOLOGY_FIELDS}

    def note(key, index):
        row = results[key]
        row["count"] += 1
        if row["count"] <= limit:
            row["indices"].append(index)
        else:
            row["truncated"] = True

    for i in _duplicates(geo.vertices, epsilon):
        note("duplicate_vertices", i)

    if not len(geo.faces) == len(geo.face_edges) == len(geo.normals) == len(geo.materials):
        raise QueryError("INVALID_GEOMETRY", "面、邻边表、法线与材质索引数量不符。")
    uses = [0] * len(geo.edges)
    forward = [0] * len(geo.edges)
    # 以每条边的两端为独立节点，只在同一个顶点处连接相邻边。
    # 所有共用该边的面复用端点，无需为每个顶点创建邻接表或两两比较面。
    fans = array("q", [-1]) * (2 * len(geo.edges))
    seen_faces = set()
    for i, face in enumerate(geo.faces):
        check_time()
        face = tuple(face)
        if len(face) != len(geo.face_edges[i]):
            raise QueryError("INVALID_GEOMETRY", "面角与邻边数量不符。", face=i)
        # 同一面即使重复经过某边也只能贡献一个邻面。
        used = set()
        repeated = len(set(face)) != len(face)
        visits = {} if repeated else None
        previous = first = None
        for corner, edge in enumerate(geo.face_edges[i]):
            check_time()
            a, b = face[corner], face[(corner + 1) % len(face)]
            if (not 0 <= a < len(geo.vertices) or not 0 <= edge < len(geo.edges)
                    or tuple(geo.edges[edge]) not in ((a, b), (b, a))):
                raise QueryError("INVALID_GEOMETRY", "面角与引用的顶点或边不符。", face=i)
            if edge not in used:
                used.add(edge)
                uses[edge] += 1
                forward[edge] += a == geo.edges[edge][0]
            start = 2 * edge + (a != geo.edges[edge][0])
            if previous is None:
                first = start
            else:
                _join(fans, previous, start)
            if visits is not None:
                _join(fans, visits.setdefault(a, start), start)
            previous = 2 * edge + (b != geo.edges[edge][0])
        if first is not None:
            _join(fans, previous, first)
        key = min(_rotation(face), _rotation(face[::-1]))
        if key in seen_faces:
            note("duplicate_faces", i)
        seen_faces.add(key)
        if len(face) < 3 or repeated or _area(geo.vertices, face) <= epsilon * epsilon:
            note("degenerate_faces", i)
        normal = geo.normals[i]
        if not all(map(isfinite, normal)) or not any(normal):
            note("invalid_normals", i)
        if not 0 <= geo.materials[i] < max(1, geo.slots):
            note("invalid_materials", i)
    del seen_faces
    seen_edges = set()
    attached = bytearray(len(geo.vertices))
    components = bytearray(len(geo.vertices))
    for i, (a, b) in enumerate(geo.edges):
        check_time()
        if not (0 <= a < len(geo.vertices) and 0 <= b < len(geo.vertices)):
            raise QueryError("INVALID_GEOMETRY", "边引用了无效的顶点序号。", edge=i)
        attached[a] = attached[b] = 1
        if uses[i]:
            if fans[2 * i] < 0:
                components[a] = min(2, components[a] + 1)
            if a != b and fans[2 * i + 1] < 0:
                components[b] = min(2, components[b] + 1)
        key = (a, b) if a < b else (b, a)
        if key in seen_edges:
            note("duplicate_edges", i)
        seen_edges.add(key)
        if dist(geo.vertices[a], geo.vertices[b]) <= epsilon:
            note("short_edges", i)
        if uses[i] == 2:
            if forward[i] != 1:
                note("winding_conflicts", i)
        else:
            note("non_manifold_edges", i)
            if uses[i] == 0:
                note("wire_edges", i)
            elif uses[i] == 1:
                note("boundary_edges", i)
            else:
                note("multi_face_edges", i)
    for i, linked in enumerate(attached):
        check_time()
        if not linked:
            note("isolated_vertices", i)
        elif components[i] > 1:
            note("disconnected_vertices", i)
    return results
