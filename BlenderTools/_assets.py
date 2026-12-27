"""原始网格资产的只读规则检查。规则失败是数据，宿主错误由统一入口处理。"""

from collections import Counter

from ._core import checked
from ._geometry import mesh_view
from ._materials import paging
from ._plans import _validate_uid, digest
from ._queries import _epsilon, _host, _identity, _invalid, _ordered, _page, _ref, _target, _text, _uid
from ._topology import inspect_topology
from ._uv import inspect_uv


DEFAULTS = {
    "geometry": dict(min_faces=1, max_vertices=None, max_triangles=None, max_ngons=None,
                     max_isolated_vertices=0, max_wire_edges=0, max_degenerate_faces=0,
                     max_non_manifold_edges=None),
    "uv": dict(max_missing_uv=0, max_uv_layers=None, max_nonfinite_loops=0,
               max_zero_area_faces=0, max_outside_loops=None),
    "material": dict(max_slots=None, max_empty_slots=0, max_unassigned_faces=0),
    "sharing": dict(max_mesh_objects=None, max_material_objects=None),
}


_UV_METRICS = ("nonfinite_loops", "zero_area_faces", "outside_loops")


def _policy(rules):
    values = {key: value for group in DEFAULTS.values() for key, value in group.items()}
    if rules is not None:
        if type(rules) is not dict:
            _invalid("rules", "规则须为扁平字典，键见 help")
        for key, value in rules.items():
            if type(key) is not str or key not in values:
                _invalid("rules", "未知资产规则，请核对 help")
            if value is not None and (type(value) is not int or not 0 <= value <= 2**53-1):
                _invalid("rules", f"{key} 须为非负安全整数或 null")
            values[key] = value
    if not any(value is not None and key[4:] not in _UV_METRICS for key, value in values.items()):
        _invalid("rules", "须至少启用一项不依赖目标 UV 存在的检查，如 max_missing_uv")
    return values


def _judge(metrics, policy):
    failures, skipped = [], []
    for group, names in DEFAULTS.items():
        for name in names:
            limit = policy[name]
            if limit is None:
                continue
            bound, key = name.split("_", 1)
            actual = metrics[key]
            if actual is None:
                skipped.append(name)
            elif (actual < limit if bound == "min" else actual > limit):
                failures.append(dict(group=group, rule=name, actual=actual, limit=limit))
    return failures, skipped


def _owners(objects):
    meshes, materials = Counter(), Counter()
    for obj in checked(objects):
        if obj.type == "MESH":
            meshes[_uid(obj.data)] += 1
        materials.update({_uid(s.material) for s in checked(obj.material_slots) if s.material is not None})
    return meshes, materials


def _measure(view, uv_name, epsilon):
    layer = view.layers.active if uv_name is None else view.layers.get(uv_name)
    geo = view.snapshot(topology=True, layer=layer)
    topology = inspect_topology(geo, epsilon, 0)
    values = dict(vertices=len(geo.vertices), faces=len(geo.faces), triangles=len(view.data.loop_triangles),
                  ngons=sum(len(f) > 4 for f in checked(geo.faces)), uv_layers=len(view.layers),
                  missing_uv=int(layer is None))
    for key in ("isolated_vertices", "wire_edges", "degenerate_faces", "non_manifold_edges"):
        values[key] = topology[key]["count"]
    if layer is not None:
        geo.seams = list(view.seams())
        uv = inspect_uv(geo, epsilon, 0)
    for key in _UV_METRICS:
        values[key] = None if layer is None else uv[key]["count"]
    return values, Counter(checked(geo.materials)), layer.name if layer is not None else None


def _row(obj, measurement, meshes, materials, policy):
    counts, faces, uv_name = measurement
    slots = [(s.link, _uid(s.material)) for s in checked(obj.material_slots)]
    unassigned = sum(n for i, n in checked(faces.items()) if not 0 <= i < len(slots) or slots[i][1] is None)
    owners = [materials[uid] for _, uid in checked(slots)]
    peak = max(owners, default=0)
    metrics = dict(counts, slots=len(slots), empty_slots=sum(uid is None for _, uid in slots),
                   unassigned_faces=unassigned, mesh_objects=meshes[_uid(obj.data)], material_objects=peak)
    failures, skipped = _judge(metrics, policy)
    return dict(object=_identity(obj), uv=uv_name, metrics=metrics, failures=failures, skipped=skipped,
                passed=not failures, most_used_material_uid=slots[owners.index(peak)][1] if peak else None,
                slots_digest=digest([slots, owners, sorted(faces.items())]))


def asset_check(*, uid=None, rules=None, uv_layer=None, epsilon=1e-6, offset=0, limit=20):
    """检查当前场景全部原始网格（含隐藏对象），或指定单个对象 UID。共享使用者按全文件实际对象计。

    rules 按规则名覆盖默认值，min_ 为下限，max_ 为上限，等于阈值合格，None 禁用。
    至少保留一项不依赖 UV 存在的检查。UV 默认活动层，缺少目标层时跳过该层面角和面积检查。epsilon 用于拓扑及 UV 面积判定。
    status 为 PASS、FAIL 或 EMPTY。规则违规仍为 ok，空范围 passed 为 None。
    每页重算全范围，report_digest 覆盖所有对象的报告及配置，不能替代资产内容指纹。
    """
    if uid is not None:
        _validate_uid("uid", uid)
    paging(offset, limit)
    _text("uv_layer", uv_layer)
    if uv_layer is not None:
        try:
            uv_layer.encode("utf8")
        except UnicodeEncodeError:
            _invalid("uv_layer", "需要 UTF-8 名称")
        if "\x00" in uv_layer:
            _invalid("uv_layer", "名称不能包含空字符")
    epsilon = _epsilon(epsilon)
    policy = _policy(rules)

    def read():
        bpy, scene, layer = _host()
        targets = ([_target(scene, layer, None, uid)] if uid is not None else
                   _ordered(o for o in checked(scene.objects) if o.type == "MESH"))
        meshes, materials = _owners(bpy.data.objects) if targets else ({}, {})
        cache, hashes, rows = {}, [], {}
        failed = 0
        groups = dict.fromkeys(DEFAULTS, 0)
        for i, obj in enumerate(checked(targets)):
            key = _uid(obj.data)
            with mesh_view(bpy, layer, obj, "ORIGINAL") as view:
                if key not in cache:
                    cache[key] = _measure(view, uv_layer, epsilon)
            row = _row(obj, cache[key], meshes, materials, policy)
            failed += not row["passed"]
            for issue in row["failures"]:
                groups[issue["group"]] += 1
            hashes.append(digest(row))
            if offset <= i < offset + limit:
                rows[i] = row
        config = dict(scene=_ref(scene), source="ORIGINAL", uid=uid, rules=policy, uv_layer=uv_layer, epsilon=epsilon)
        page = _page(range(len(targets)), offset, limit, rows.__getitem__)
        return dict(page, **config, unique_meshes=len(cache), failed_objects=failed, violations=groups,
                    status="EMPTY" if not targets else "FAIL" if failed else "PASS",
                    passed=not failed if targets else None, report_digest=digest([config, hashes]))
    return read
