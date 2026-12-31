"""按实际网格对象清单核对交付几何，不切换模式、选择或时间。"""

from ._core import QueryError, checked
from ._geometry import mesh_view
from ._geometry_result import _components, _instances
from ._materials import paging
from ._plans import _validate_uid, digest
from ._queries import _epsilon, _host, _invalid, _ordered, _page, _ref, _uid
from ._topology import inspect_topology


_ISSUES = ("short_edges", "degenerate_faces")
_COUNTS = ("vertices", "edges", "polygons", "triangles")


def _targets(scene, layer, ids, selected):
    if ids is None:
        return _ordered(obj for obj in checked(layer.objects)
                        if obj.type == "MESH" and obj.visible_get(view_layer=layer)
                        and (not selected or obj.select_get(view_layer=layer)))
    by_uid = {_uid(obj): obj for obj in checked(scene.objects)}
    members = {_uid(obj) for obj in checked(layer.objects)}
    result = []
    for uid in checked(ids):
        obj = by_uid.get(uid)
        if obj is None:
            raise QueryError("NOT_FOUND", "交付清单中有对象不属于当前场景", uid=uid)
        if obj.type != "MESH" or obj.data is None:
            raise QueryError("NOT_MESH", "交付清单只接受网格对象", uid=uid)
        if uid not in members:
            raise QueryError("NOT_IN_VIEW_LAYER", "清单中有对象不在当前视图层", uid=uid)
        result.append(obj)
    return result


def _measure(view, epsilon, sample_limit, topology):
    counts = view.counts({"triangles"})
    row = {k: counts[k] for k in _COUNTS}
    if topology:
        findings = inspect_topology(view.snapshot(topology=True), epsilon, sample_limit)
        row.update({k: findings[k] for k in _ISSUES})
    return row


def _extra(view):
    """to_mesh 只覆盖直接网格。不能把未实现的实例当成零成本。"""
    geometry = view.owner.evaluated_geometry()
    if geometry is None:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法确认求值几何组成")
    count = _instances(geometry)[1]
    components = [k for k in _components(geometry, count) if k != "mesh"]
    if view.owner.instance_type != "NONE":
        components.append("object_instancer")
    return components


def _add(total, row):
    for key in total:
        total[key] += row[key]["count"] if key in _ISSUES else row[key]


def delivery_check(*, object_uids=None, selected_only=False, epsilon=1e-6, topology=True,
                   max_triangles=None, expected_triangles=None, offset=0, limit=20, sample_limit=5):
    """对象模式下对照原始和求值网格，按对象累加三角数，检查短边、退化面。

    默认当前视图层可见网格，selected_only=True 进一步限选中对象。object_uids 显式清单
    按输入顺序检查，包括指定的隐藏网格，拒绝重复或失效 UID。空清单不回退到全场景。
    max_triangles 为求值总数上限，expected_triangles 用于导入后对照总数。
    topology=False 只计数。epsilon 为局部 BU。证据索引仅属该来源，没有跨来源对应关系。
    全范围汇总，分页只限对象明细。仅计当前依赖图的直接网格，其他几何组件标记 INCOMPLETE。
    """
    paging(offset, limit)
    epsilon = _epsilon(epsilon)
    if type(selected_only) is not bool or type(topology) is not bool:
        _invalid("selected_only/topology", "需要布尔值")
    if type(sample_limit) is not int or not 0 <= sample_limit <= 20:
        _invalid("sample_limit", "需要 0 至 20 的整数")
    for key, val in (("max_triangles", max_triangles), ("expected_triangles", expected_triangles)):
        if val is not None and (type(val) is not int or not 0 <= val < 2**53):
            _invalid(key, "需要非负安全整数或 null")
    ids = None
    if object_uids is not None:
        if selected_only or type(object_uids) not in (tuple, list):
            _invalid("object_uids", "需要对象 UID 数组，不能同时指定 selected_only")
        ids = tuple(object_uids)
        for uid in checked(ids):
            _validate_uid("object_uids", uid)
        if len(set(ids)) != len(ids):
            _invalid("object_uids", "重复 UID 会造成三角数重复累计")

    def read():
        bpy, scene, layer = _host()
        if bpy.context.mode != "OBJECT":
            raise QueryError("WRONG_MODE", "交付检查需要对象模式")
        frame = (scene.frame_current, scene.frame_subframe)
        objects = _targets(scene, layer, ids, selected_only)
        scope = "EXPLICIT" if ids is not None else "SELECTED_VISIBLE" if selected_only else "VISIBLE"
        totals = {k: dict.fromkeys(_COUNTS + (_ISSUES if topology else ()), 0)
                  for k in ("original", "evaluated")}
        cache, rows, hashes = {}, {}, []
        flagged = incomplete = 0
        for i, obj in enumerate(checked(objects)):
            data_uid = _uid(obj.data)
            if data_uid not in cache:
                with mesh_view(bpy, layer, obj, "ORIGINAL") as view:
                    cache[data_uid] = _measure(view, epsilon, sample_limit, topology)
            original = cache[data_uid]
            with mesh_view(bpy, layer, obj, "EVALUATED") as view:
                evaluated = _measure(view, epsilon, sample_limit, topology)
                extra = _extra(view)
            _add(totals["original"], original)
            _add(totals["evaluated"], evaluated)
            issues = {k: [issue for issue in _ISSUES if topology and part[issue]["count"]]
                      for k, part in (("original", original), ("evaluated", evaluated))}
            row = dict(object=_ref(obj), data_uid=data_uid, visible=obj.visible_get(view_layer=layer),
                       original=original, evaluated=evaluated, uncounted_components=extra,
                       triangle_delta=evaluated["triangles"] - original["triangles"],
                       issues=issues, evaluated_only=[k for k in issues["evaluated"] if k not in issues["original"]])
            flagged += any(issues.values())
            incomplete += bool(extra)
            hashes.append(digest(row))
            if offset <= i < offset + limit:
                rows[i] = row
        if (scene != bpy.context.scene or layer != bpy.context.view_layer
                or frame != (scene.frame_current, scene.frame_subframe)):
            raise QueryError("CONTEXT_CHANGED", "检查期间场景、视图层或帧发生改变")
        count = totals["evaluated"]["triangles"]
        over = count > max_triangles if max_triangles is not None and objects and not incomplete else None
        delta = count - expected_triangles if expected_triangles is not None and objects and not incomplete else None
        status = ("EMPTY" if not objects else "INCOMPLETE" if incomplete else
                  "FAIL" if flagged or over or delta else "PASS")
        config = dict(scene=_ref(scene), view_layer=layer.name, scope=scope, frame=frame[0], subframe=frame[1],
                      topology=topology, epsilon=epsilon, sample_limit=sample_limit, max_triangles=max_triangles,
                      expected_triangles=expected_triangles)
        page = _page(range(len(objects)), offset, limit, rows.__getitem__)
        return dict(page, **config, totals=totals, unique_meshes=len(cache), flagged_objects=flagged,
                    incomplete_objects=incomplete, over_budget=over, expected_delta=delta,
                    status=status, passed=None if status in ("EMPTY", "INCOMPLETE") else status == "PASS",
                    report_digest=digest([config, hashes]))
    return read
