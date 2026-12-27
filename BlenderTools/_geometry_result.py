"""只借用当前依赖图的 GeometrySet。直接网格与引用几何单列，不应用修改器。"""

from collections import Counter
from math import isfinite

from ._core import QueryError, checked, check_time
from ._geometry import MeshView
from ._materials import paging
from ._plans import _validate_uid
from ._queries import _host, _identity, _invalid, _page, _ref, _target


_COUNTS = ("vertices", "edges", "polygons", "loops")
MAX_DEPTH = 16
MAX_INSTANCES = 100000
MAX_VERTICES = 2000000


def validate_path(path):
    if (type(path) not in (list, tuple) or len(path) > MAX_DEPTH
            or any(type(i) is not int or i < 0 for i in path)):
        _invalid("reference_path", "需要至多 16 层的非负引用索引列表")
    return tuple(path)


def evaluated(uid):
    bpy, scene, layer = _host()
    stamp = scene.session_uid, layer.as_pointer(), scene.frame_current, scene.frame_subframe
    deps = bpy.context.evaluated_depsgraph_get()
    check_time()
    bpy, scene, layer = _host()
    if stamp != (scene.session_uid, layer.as_pointer(), scene.frame_current, scene.frame_subframe):
        raise QueryError("CONTEXT_CHANGED", "求值期间场景、视图层或时间发生变化")
    obj = _target(scene, layer, None, uid)
    if bpy.context.mode != "OBJECT" or obj.mode != "OBJECT" or obj.data.is_editmode:
        raise QueryError("WRONG_MODE", "最终几何检查需要对象模式")
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "目标不在当前视图层")
    owner = obj.evaluated_get(deps)
    if not owner.is_evaluated or owner.original != obj or not hasattr(owner, "evaluated_geometry"):
        raise QueryError("EVALUATION_UNAVAILABLE", "无法读取当前构建中的求值几何集合")
    geometry = owner.evaluated_geometry()
    if geometry is None:
        raise QueryError("EVALUATION_UNAVAILABLE", "目标没有返回求值几何集合")
    return bpy, obj, owner, geometry, dict(
        object=_identity(obj), frame=scene.frame_current, subframe=scene.frame_subframe, evaluation=deps.mode)


def _kind(bpy, ref):
    if ref is None:
        return "EMPTY"
    if isinstance(ref, bpy.types.GeometrySet):
        return "GEOMETRY"
    if isinstance(ref, bpy.types.Object):
        return "OBJECT"
    if isinstance(ref, bpy.types.Collection):
        return "COLLECTION"
    return "UNKNOWN"


def follow(bpy, root, path):
    current = root
    for i in checked(path):
        refs = current.instance_references()
        if i >= len(refs):
            raise QueryError("NOT_FOUND", "引用索引超出范围", reference=i)
        current = refs[i]
        if _kind(bpy, current) != "GEOMETRY":
            raise QueryError("UNSUPPORTED_REFERENCE", "路径只可深入几何集合引用", reference=i)
    return current


def _instances(geometry):
    cloud = geometry.instances_pointcloud()
    refs = geometry.instance_references()
    count = len(cloud.points) if cloud is not None else 0
    if not count:
        return refs, 0, (), ()
    index = cloud.attributes.get(".reference_index")
    transforms = cloud.attributes.get("instance_transform")
    if (not index or not transforms or index.data_type != "INT" or transforms.data_type != "FLOAT4X4"
            or len(index.data) != count or len(transforms.data) != count):
        raise QueryError("INVALID_RESULT", "实例的引用索引或变换列不完整")
    return refs, count, index.data, transforms.data


def _index(refs, indices, i):
    index = indices[i].value
    if not 0 <= index < len(refs):
        raise QueryError("INVALID_RESULT", "实例引用越界", instance=i, reference=index)
    return index


def _counts(mesh):
    if mesh is None:
        return dict.fromkeys(_COUNTS, 0)
    return dict(vertices=len(mesh.vertices), edges=len(mesh.edges), polygons=len(mesh.polygons), loops=len(mesh.loops))


def _components(geometry, count):
    keys = ("mesh", "curves", "pointcloud", "volume", "grease_pencil")
    return [k for k in keys if getattr(geometry, k) is not None] + (["instances"] if count else [])


def _matrix(mat):
    return [list(row) for row in mat]


def geometry_instances(*, uid, reference_path=(), offset=0, limit=20):
    """最终几何集合的直接实例。reference_path 按逐层引用表索引进入原型，不用实例行号。

    matrix 相对当前集合，world_matrix 仅根层提供。reference_users 统计该层使用同一引用的实例。
    物体和集合引用仅返回身份。索引仅用于当前求值，修改场景后应重查。
    """
    _validate_uid("uid", uid)
    paging(offset, limit)
    path = validate_path(reference_path)

    def read():
        bpy, _, owner, root, context = evaluated(uid)
        geometry = follow(bpy, root, path)
        refs, count, indices, transforms = _instances(geometry)
        uses = Counter(_index(refs, indices, i) for i in checked(range(count)))
        kinds = Counter()
        for index, amount in checked(uses.items()):
            kinds[_kind(bpy, refs[index])] += amount

        def row(i):
            index = _index(refs, indices, i)
            ref = refs[index]
            kind = _kind(bpy, ref)
            matrix = transforms[i].value
            item = dict(index=i, reference=index, reference_users=uses[index], kind=kind,
                        matrix=_matrix(matrix), world_matrix=None if path else _matrix(owner.matrix_world @ matrix))
            if kind == "GEOMETRY":
                nested = _instances(ref)[1]
                item.update(reference_path=[*path, index], mesh=_counts(ref.mesh), instances=nested,
                            components=_components(ref, nested))
            elif kind in ("OBJECT", "COLLECTION"):
                item["id"] = _ref(ref.original if ref.is_evaluated else ref)
            return item

        return dict(_page(range(count), offset, limit, row), **context, reference_path=list(path),
                    references=len(refs), used_references=len(uses), kinds=dict(kinds))
    return read


def _include(box, point):
    if not all(isfinite(x) for x in point):
        raise QueryError("INVALID_RESULT", "实例几何存在非有限坐标")
    if box is None:
        return dict(min=list(point), max=list(point))
    for i, value in enumerate(point):
        box["min"][i] = min(box["min"][i], value)
        box["max"][i] = max(box["max"][i], value)
    return box


def _expanded(bpy, root, world, max_depth, direct, root_instances):
    totals = _counts(None)
    warnings = Counter()
    bounds, world_bounds = (None if direct[key] is None else {k: list(v) for k, v in direct[key].items()}
                            for key in ("bounds", "world_bounds"))
    visited = 0

    def visit(geometry, transform, depth):
        nonlocal visited, bounds, world_bounds
        check_time()
        refs, count, indices, transforms = root_instances if depth == 0 else _instances(geometry)
        for component in _components(geometry, count):
            if component not in ("mesh", "instances"):
                warnings["NON_MESH_"+component.upper()] += 1
        mesh = geometry.mesh
        for key, amount in _counts(mesh).items():
            totals[key] += amount
        if totals["vertices"] > MAX_VERTICES:
            raise QueryError("GEOMETRY_LIMIT", "展开后超过 200 万顶点")
        if depth and mesh is not None:
            for vertex in checked(mesh.vertices):
                point = transform @ vertex.co
                bounds = _include(bounds, point)
                world_bounds = _include(world_bounds, world @ point)
        if depth >= max_depth and count:
            warnings["DEPTH_LIMIT"] += count
            return
        visited += count
        if visited > MAX_INSTANCES:
            raise QueryError("GEOMETRY_LIMIT", "展开后超过 10 万实例")
        for i in checked(range(count)):
            ref = refs[_index(refs, indices, i)]
            kind = _kind(bpy, ref)
            if kind != "GEOMETRY":
                warnings[kind+"_REFERENCE"] += 1
                continue
            local = transforms[i].value
            visit(ref, local if transform is None else transform @ local, depth+1)

    visit(root, None, 0)
    return dict(**totals, bounds=bounds, world_bounds=world_bounds, visited_instances=visited,
                complete=not warnings, warnings=dict(warnings))


def geometry_result(*, uid, max_depth=8):
    """比较原始网格、整栈求值的直接网格及含实例的几何统计。只读计算，不执行实现实例。

    expanded 逐次累加内部几何引用的网格元素并按实际顶点计算局部及世界包围盒。
    截断、非网格组件、对象或集合引用令 complete 为假，结果仅覆盖已遍历的网格。
    max_depth 默认 8，范围 0 到 16。支持至多 10 万实例、200 万展开顶点。
    """
    _validate_uid("uid", uid)
    if type(max_depth) is not int or not 0 <= max_depth <= MAX_DEPTH:
        _invalid("max_depth", "深度应在 0 至 16 之间")

    def read():
        bpy, obj, owner, geometry, context = evaluated(uid)
        keys = (*_COUNTS, "bounds", "world_bounds")
        original = MeshView(obj, obj.data, "ORIGINAL").counts(keys)
        mesh = geometry.mesh
        direct = (MeshView(owner, mesh, "EVALUATED").counts(keys) if mesh is not None else
                  dict(_counts(None), bounds=None, world_bounds=None))
        root_instances = _instances(geometry)
        refs, count, _, _ = root_instances
        pointcloud = geometry.pointcloud
        curves = geometry.curves
        notes = []
        warnings = 0
        for mod in checked(owner.modifiers):
            if mod.type == "NODES":
                for note in checked(mod.node_warnings):
                    warnings += 1
                    if warnings <= 20:
                        notes.append(dict(modifier_uid=mod.persistent_uid, type=note.type, message=note.message))
        return dict(context, original=original, direct=direct, instances=count, references=len(refs),
                    pointcloud_points=len(pointcloud.points) if pointcloud is not None else 0,
                    curves=len(curves.curves) if curves is not None else 0,
                    curve_points=len(curves.points) if curves is not None else 0,
                    components=_components(geometry, count),
                    expanded=_expanded(bpy, geometry, owner.matrix_world, max_depth, direct, root_instances),
                    max_depth=max_depth, node_warnings=notes, warning_count=warnings)
    return read
