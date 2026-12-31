"""对同岛的面角三角形做精确正面积相交检查，结果按原面去重。"""

from . import _uv_overlap as overlap
from ._core import checked
from ._geometry import mesh_view
from ._plans import digest
from ._queries import _DIAGNOSTIC, _context, _epsilon, _host, _mesh_options, _target, _text
from ._uv import inspect_uv
from ._uv_islands import _sample
from ._uv_tiles import _side


SELF_OVERLAP_DEFAULT_FIELDS = _DIAGNOSTIC + (
    "layer", "uv_layers", "island_count", "complete", "status", "invalid_faces", "budget_exhausted",
    "total", "known_total", "items", "offset", "limit", "next_offset", "truncated",
)
SELF_OVERLAP_FIELDS = SELF_OVERLAP_DEFAULT_FIELDS + ("report_digest",)


def capture_triangles(view):
    """保留 Blender 实际三角剖分的面内角序号。编辑态不读取或重写元素 index。"""
    mesh = view.data
    if view.edit:
        faces = list(checked(mesh.faces))
        result = [[] for _ in faces]
        positions = {loop: (i, j) for i, face in enumerate(faces) for j, loop in enumerate(checked(face.loops))}
        for tri in checked(mesh.calc_loop_triangles()):
            face = positions[tri[0]][0]
            result[face].append(tuple(positions[loop][1] for loop in tri))
        return result
    starts = [face.loop_start for face in checked(mesh.polygons)]
    result = [[] for _ in starts]
    for tri in checked(mesh.loop_triangles):
        face = tri.polygon_index
        result[face].append(tuple(i-starts[face] for i in tri.loops))
    return result


def _face(points, indices, budget):
    """统一为逆时针。退化三角形、剖分缺失或非法角号均不能证明整面无折叠。"""
    n = len(points)
    overlap._charge(budget, n)
    if n < 3:
        return None
    if indices is None:
        # 仅平面快照无宿主剖分时，只接受任一剖分都等价的严格凸面。
        triangles = overlap._triangles(points, budget)
        if triangles is None:
            return None
        return triangles
    if len(indices) != n-2:
        return None
    triangles = []
    for corners in checked(indices):
        if len(corners) != 3 or any(not 0 <= i < n for i in corners):
            return None
        a, b, c = (points[i] for i in corners)
        area = _side(a, b, c)
        if not area:
            return None
        triangles.append((a, b, c) if area > 0 else (a, c, b))
    return triangles


def inspect_self(geo, epsilon, limit, *, offset=0, context=None):
    """无宿主时使用已保存的面角剖分。没有剖分的非凸面不推测其实际对角线。"""
    groups, hits, invalid = {}, {}, []
    budget = [overlap._MAX_WORK]
    exhausted = False
    present = geo is not None and geo.uv is not None
    if present:
        inspect_uv(geo, epsilon, limit, groups=groups)
        owners = {face: island for island, faces in groups.items() for face in checked(faces)}
        triangles = getattr(geo, "uv_triangles", None)

        def triangulate(i, points, remaining):
            if triangles is not None:
                return _face(points, triangles[i] if i < len(triangles) else (), remaining)
            n = len(points)
            if n > 3:
                turns = [_side(points[j-2], points[j-1], points[j]) for j in checked(range(n))]
                if not (all(t > 0 for t in turns) or all(t < 0 for t in turns)):
                    return None
            return _face(points, None, remaining)

        try:
            _, shapes = overlap._shapes(geo, owners, invalid, budget, triangulate=triangulate)
            overlap._scan(shapes, hits, budget, within=True)
        except overlap._Exhausted:
            exhausted = True
    complete = present and not invalid and not exhausted
    status = ("NO_UV" if not present else "INCOMPLETE" if not complete else "EMPTY" if not groups
              else "FAIL" if hits else "PASS")
    order = sorted(hits)
    stop = offset + limit
    items = [dict(island=island, faces=[a, b], kind="FOLDED_FACE" if a == b else "FACE_PAIR")
             for island, a, b in order[offset:stop]]
    invalid.sort()
    result = dict(island_count=len(groups) if present else None, complete=complete, status=status,
                  invalid_faces=_sample(invalid, limit), budget_exhausted=exhausted, known_total=len(hits),
                  total=len(hits) if complete else None, items=items, offset=offset, limit=limit,
                  next_offset=stop if stop < len(hits) else None, truncated=stop < len(hits))
    if context is not None:
        result["report_digest"] = digest((context, result["island_count"], status, invalid, exhausted, order))
    return result


def uv_self_overlaps(*, name=None, uid=None, source="ORIGINAL", layer=None, epsilon=1e-6,
                     offset=0, limit=10, fields=None):
    """只读检查一个网格同一 UV 岛内的正面积覆盖。不同岛另用 uv_overlaps。

    按 Blender 的面角三角剖分检测，边或点接触不计。epsilon 仅决定岛连通性。
    items 按岛和面号分页。FACE_PAIR 表示不同面重叠，FOLDED_FACE 用相同的两个面号标出折叠。
    无 UV、无效面或预算耗尽时 complete=False，total 未知，known_total 只是下界。
    """
    keys = _mesh_options("uv_self_overlaps", name, uid, source, limit, fields, offset)
    _text("layer", layer)
    epsilon = _epsilon(epsilon)
    if "items" in keys:
        keys += tuple(k for k in ("total", "known_total", "offset", "next_offset", "truncated") if k not in keys)
    keys += tuple(k for k in ("complete", "status") if k not in keys)

    def read():
        bpy, scene, view_layer = _host()
        obj = _target(scene, view_layer, name, uid)
        values = {**_context(scene, obj, source), "epsilon": epsilon}
        with mesh_view(bpy, view_layer, obj, source) as view:
            selected = view.uv_layer(layer)
            values.update(layer=selected.name if selected is not None else None, uv_layers=len(view.layers))
            geo = None
            if selected is not None:
                geo = view.snapshot(topology=False, layer=selected)
                geo.uv_triangles = capture_triangles(view)
        context = values if "report_digest" in keys else None
        values.update(inspect_self(geo, epsilon, limit, offset=offset, context=context))
        return {k: values[k] for k in keys}

    return read
