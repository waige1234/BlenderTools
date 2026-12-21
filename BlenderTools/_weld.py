"""只读预演按位置焊接。使用原始序号，不修改输入，不依赖 Blender。"""

from math import dist, isfinite

from ._core import QueryError, check_time, checked
from ._topology import _NEIGHBORS, _area, _cell, _join, _root, _rotation


def _neighbor(cells, key, point, epsilon, index):
    """返回唯一邻组的保留点。没有前邻时自成一组，跨组或接触歧义点返回 None。"""
    x, y, z = key
    found = index
    for dx, dy, dz in _NEIGHBORS:
        bucket = cells.get((x + dx, y + dy, z + dz))
        if not bucket:
            continue
        for target, members in checked(bucket.items()):
            if target == found:
                continue
            if any(dist(point, q) <= epsilon for q in checked(members)):
                if target is None or found != index:
                    return None
                found = target
    return found


def _extend(group, point, epsilon):
    """组内任意两点相距至多 epsilon。包围盒能证明时跳过逐点比较。"""
    low, high, members = group
    corner = [max(abs(x - a), abs(x - b)) for x, a, b in zip(point, low, high)]
    if dist(corner, (0, 0, 0)) > epsilon:
        if any(dist(point, q) > epsilon for q in checked(members)):
            return False
    for axis, value in enumerate(point):
        low[axis] = min(value, low[axis])
        high[axis] = max(value, high[axis])
    members.append(point)
    return True


def _candidates(vertices, epsilon):
    mapping, ambiguous = {}, []
    exact, cells, groups = {}, {}, {}
    for i, point in enumerate(checked(vertices)):
        if not all(map(isfinite, point)):
            raise QueryError("INVALID_RESULT", "顶点坐标含非有限值。", vertex=i)
        if point in exact:
            target = exact[point]
        elif epsilon == 0:
            target = exact[point] = i
        else:
            key = tuple(_cell(x, epsilon) for x in point)
            target = _neighbor(cells, key, point, epsilon, i)
            if target is not None and target != i:
                if target not in groups:
                    first = vertices[target]
                    groups[target] = (list(first), list(first), [first])
                if not _extend(groups[target], point, epsilon):
                    target = None
            cells.setdefault(key, {}).setdefault(target, []).append(point)
            exact[point] = target
        if target is None:
            ambiguous.append(i)
        elif target != i:
            mapping[i] = target
    return mapping, ambiguous


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _ring(face):
    return min(_rotation(face), _rotation(face[::-1]))


def _side(nodes, parents, center, neighbor):
    node = nodes.setdefault((center, neighbor), len(nodes))
    if node == len(parents):
        parents.append(-1)
    return node


def _new_fans(nodes, parents, incident, mapping):
    # 每个连通面扇恰有一个根。同一原顶点若已出现在全部投影面扇中，则分离原本就存在。
    counts = {}
    for (center, _), node in checked(nodes.items()):
        if parents[node] < 0:
            counts[center] = counts.get(center, 0) + 1
    for source, sides in checked(incident.items()):
        center = mapping.get(source, source)
        if center not in counts:
            continue
        if counts[center] == 1 or len({_root(parents, i) for i in checked(sides)}) == counts[center]:
            del counts[center]
    return sorted(counts)


def analyze(vertices, edges, faces, epsilon):
    """返回源点到最低序号保留点的直接映射和冲突表。任一冲突均须放弃整次焊接。

    mapping 的源与 ambiguous_vertices 合起来等于 topology 的重复点。后者含跨组、
    链式邻接或组内距离超限的后续点，出现时不推测拓扑。epsilon 为已校验的局部长度。
    collapsed_edges、collapsed_faces、duplicate_faces 给出原始序号。折叠面包括顶点合并
    或面积减小且结果不超过 epsilon² 的面。
    multi_face_edges 和 winding_conflicts 按合并后的边各记一次，取最小原边号。
    disconnected_vertices 给出合并后出现多组分离面扇且没有单一原点曾参与全部组的保留点号。
    线框、孤点不产生面扇。与合并无关的既有缺陷不计入冲突。
    """
    mapping, ambiguous = _candidates(vertices, epsilon)
    if ambiguous:
        return mapping, {"ambiguous_vertices": ambiguous}
    if not mapping:
        return {}, {}

    conflicts = {}
    targets = set(checked(mapping.values()))
    edge_ids = {}
    for i, (a, b) in enumerate(checked(edges)):
        if not (0 <= a < len(vertices) and 0 <= b < len(vertices)):
            raise QueryError("INVALID_GEOMETRY", "边引用了无效的顶点序号。", edge=i)
        u, v = mapping.get(a, a), mapping.get(b, b)
        if u == v and a != b:
            conflicts.setdefault("collapsed_edges", []).append(i)
        elif u in targets or v in targets:
            edge_ids.setdefault(_edge(u, v), i)

    # 同一保留点处共用邻边的面角相连，线框不参与。保留每个原顶点参与的投影面扇。
    nodes, parents, incident = {}, [], {}
    uses, seen = {}, {}
    for i, face in enumerate(checked(faces)):
        projected = tuple(mapping.get(v, v) for v in checked(face))
        if not any(v in targets for v in checked(projected)):
            continue
        if any(not 0 <= v < len(vertices) for v in checked(face)):
            raise QueryError("INVALID_GEOMETRY", "面引用了无效的顶点序号。", face=i)
        if len(set(projected)) < len(set(face)):
            conflicts.setdefault("collapsed_faces", []).append(i)
            continue
        if face != projected and len(face) >= 3:
            area = _area(vertices, projected)
            if area <= epsilon * epsilon and area < _area(vertices, face):
                conflicts.setdefault("collapsed_faces", []).append(i)
        other = seen.setdefault(_ring(projected), i)
        if other != i and _ring(faces[other]) != _ring(face):
            conflicts.setdefault("duplicate_faces", []).append(i)

        used = set()
        for j, u in enumerate(checked(projected)):
            a = face[j]
            if u in targets:
                left = _side(nodes, parents, u, projected[j - 1])
                right = _side(nodes, parents, u, projected[(j + 1) % len(face)])
                _join(parents, left, right)
                incident.setdefault(a, []).append(left)
            k = (j + 1) % len(face)
            v = projected[k]
            if u not in targets and v not in targets:
                continue
            key = _edge(u, v)
            if key not in edge_ids:
                raise QueryError("INVALID_GEOMETRY", "面缺少对应的邻边。", face=i)
            if key not in used:
                used.add(key)
                uses.setdefault(key, []).append((_edge(a, face[k]), u < v))

    for key, index in checked(edge_ids.items()):
        sides = uses.get(key, ())
        if len(sides) < 2 or all(edge == sides[0][0] for edge, _ in checked(sides)):
            continue
        if len(sides) > 2:
            conflicts.setdefault("multi_face_edges", []).append(index)
        elif sides[0][1] == sides[1][1]:
            conflicts.setdefault("winding_conflicts", []).append(index)

    disconnected = _new_fans(nodes, parents, incident, mapping)
    if disconnected:
        conflicts["disconnected_vertices"] = disconnected
    check_time()
    return mapping, conflicts
