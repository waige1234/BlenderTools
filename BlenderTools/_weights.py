"""原始 Mesh 的变形权重检查。仅把选定修改器目标中同名变形骨的正权重计入。"""

from math import fsum

from ._bindings import armature_modifiers, binding_info, resolve_mesh, target_status
from ._core import QueryError, checked
from ._modifiers import _settings
from ._queries import _invalid, _mesh_options, _page, _text
from ._weight_preview import preview


GROUP_KINDS = ("DEFORM", "AUXILIARY", "UNMATCHED")
_ISSUES = {"UNBOUND": "unbound", "SUM": "sum_anomalies", "OVER_LIMIT": "over_limit"}
WEIGHT_ISSUES = ("ANY", *_ISSUES, "LOCKED", "UNMATCHED", "AUXILIARY")
WEIGHT_DEFAULT_FIELDS = {
    "weight_groups": ("index", "name", "kind", "locked", "mask", "assignments", "positive"),
    "weights": ("index", "influences", "weight_sum", "locked_sum", "issues"),
}
WEIGHT_FIELDS = {
    "weight_groups": WEIGHT_DEFAULT_FIELDS["weight_groups"] + (
        "max_weight", "vertices", "vertices_truncated"),
    "weights": WEIGHT_DEFAULT_FIELDS["weights"] + (
        "entries", "entry_total", "entries_truncated", "preview"),
}


def _options(tool, name, uid, modifier, armature_uid, limit, fields, offset):
    _text("modifier", modifier)
    if armature_uid is not None and (type(armature_uid) is not int or armature_uid <= 0):
        _invalid("armature_uid", "须为骨架对象的正整数 UID")
    return _mesh_options(tool, name, uid, "ORIGINAL", limit, fields, offset)


def _binding(obj, modifier, armature_uid):
    candidates = armature_modifiers(obj)
    if not candidates:
        raise QueryError("NO_BINDING", "没有骨架修改器，无法按目标骨架判断权重")
    if modifier is not None:
        candidates = [(i, m) for i, m in candidates if m.name == modifier]
        if not candidates:
            raise QueryError("MODIFIER_NOT_FOUND", "指定名称没有对应的骨架修改器")
    if armature_uid is not None:
        candidates = [(i, m) for i, m in candidates
                      if m.object is not None and m.object.session_uid == armature_uid]
        if not candidates:
            raise QueryError("IDENTITY_MISMATCH", "骨架对象 UID 与绑定不符")
    if len(candidates) > 1:
        raise QueryError("AMBIGUOUS_BINDING", "存在多个候选，请先查 bindings 并指定修改器",
                         total=len(candidates))
    index, mod = candidates[0]
    status = target_status(mod.object)
    if status != "OK":
        raise QueryError("BINDING_UNAVAILABLE", "无法核准目标骨架的静止骨骼", status=status)
    return index, mod


def _groups(obj, rig):
    bones = {bone.name: bone.use_deform for bone in checked(rig.data.bones)}
    groups = {}
    counts = dict.fromkeys(GROUP_KINDS, 0)
    for group in checked(obj.vertex_groups):
        if group.index in groups:
            raise QueryError("INVALID_GROUP", "顶点组序号重复", group=group.index)
        kind = ("UNMATCHED" if group.name not in bones else
                "DEFORM" if bones[group.name] else "AUXILIARY")
        groups[group.index] = dict(index=group.index, name=group.name, kind=kind, locked=group.lock_weight)
        counts[kind] += 1
    return groups, counts


def _inspect(name, uid, modifier, armature_uid, limit):
    bpy, scene, _, obj = resolve_mesh(name, uid)
    index, mod = _binding(obj, modifier, armature_uid)
    rig = mod.object
    groups, counts = _groups(obj, rig)
    info = binding_info(bpy, scene, obj, limit)
    info.update(vertices=len(obj.data.vertices), group_counts=counts, modifier=mod.name,
                modifier_index=index, armature_uid=rig.session_uid, armature_data_uid=rig.data.session_uid,
                pose_position=rig.data.pose_position, show_viewport=mod.show_viewport,
                show_render=mod.show_render, settings=_settings(mod))
    return info, groups, obj.data.vertices


def _members(vertex, groups):
    seen = set()
    for item in checked(vertex.groups):
        index = item.group
        if index not in groups or index in seen:
            raise QueryError("INVALID_GROUP", "顶点引用未知或重复的组", vertex=vertex.index, group=index)
        seen.add(index)
        if not 0 <= item.weight <= 1:
            raise QueryError("INVALID_WEIGHT", "权重非有限或超出范围", vertex=vertex.index, group=index)
        yield groups[index], item.weight


def weight_groups(*, name=None, uid=None, modifier=None, armature_uid=None,
                  kind=None, locked=None, offset=0, limit=10, fields=None):
    """按原始顶点组顺序检查指定骨架的同名关系。多绑定时明确指定 modifier 或 armature_uid。

    kind 可筛选 DEFORM 变形骨、AUXILIARY 非变形骨、UNMATCHED 无同名骨。locked 筛选锁。
    mask 另标修改器遮罩。无对应骨的组也可能有其他用途。assignments 含显式零值，positive
    只计正权重。vertices 给出正权重点号样本。group_counts 始终统计所有组。只读，不求值。
    """
    keys = _options("weight_groups", name, uid, modifier, armature_uid, limit, fields, offset)
    if kind is not None and (type(kind) is not str or kind not in GROUP_KINDS):
        _invalid("kind", "请指定 DEFORM、AUXILIARY 或 UNMATCHED")
    if locked is not None and type(locked) is not bool:
        _invalid("locked", "须为布尔值或 None")
    if "vertices" in keys:
        keys += tuple(k for k in ("positive", "vertices_truncated") if k not in keys)

    def read():
        info, groups, vertices = _inspect(name, uid, modifier, armature_uid, limit)
        filtered = [g for g in checked(groups.values()) if (kind is None or g["kind"] == kind)
                    and (locked is None or g["locked"] == locked)]
        selected = {}
        for group in filtered[offset:offset + limit]:
            selected[group["index"]] = dict(group, mask=group["name"] == info["settings"]["vertex_group"],
                                            assignments=0, positive=0, max_weight=None,
                                            vertices=[], vertices_truncated=False)
        if selected and any(k in keys for k in ("assignments", "positive", "max_weight",
                                                 "vertices", "vertices_truncated")):
            for vertex in checked(vertices):
                for group, weight in _members(vertex, groups):
                    row = selected.get(group["index"])
                    if row is None:
                        continue
                    row["assignments"] += 1
                    row["max_weight"] = max(row["max_weight"] or 0.0, weight)
                    if weight > 0:
                        row["positive"] += 1
                        if row["positive"] <= limit:
                            row["vertices"].append(vertex.index)
                        else:
                            row["vertices_truncated"] = True
        page = _page(filtered, offset, limit, lambda g: {k: selected[g["index"]][k] for k in keys})
        return dict(info, **page)

    return read


def _vertex(vertex, groups, max_influences, tolerance):
    entries = [dict(g, weight=w) for g, w in _members(vertex, groups)]
    active = [e for e in entries if e["kind"] == "DEFORM" and e["weight"] > 0]
    total = fsum(e["weight"] for e in active)
    issues = []
    if not active:
        issues.append("UNBOUND")
    elif abs(total - 1.0) > tolerance:
        issues.append("SUM")
    if len(active) > max_influences:
        issues.append("OVER_LIMIT")
    return dict(index=vertex.index, influences=len(active), weight_sum=total,
                locked_sum=fsum(e["weight"] for e in active if e["locked"]),
                entries=entries, entry_total=len(entries), issues=issues)


def _matches(row, issue):
    if issue is None:
        return True
    if issue == "ANY":
        return bool(row["issues"])
    if issue in _ISSUES:
        return issue in row["issues"]
    return any(e["weight"] > 0 and (e["locked"] if issue == "LOCKED" else e["kind"] == issue)
               for e in row["entries"])


def _describe(row, keys, limit, max_influences, tolerance):
    entries = row["entries"]
    if "preview" in keys:
        result = preview(entries, max_influences, tolerance)
        changes = result["changes"]
        row["preview"] = dict(result, changes=changes[:limit], change_total=len(changes),
                              changes_truncated=len(changes) > limit)
    row["entries_truncated"] = len(entries) > limit
    row["entries"] = entries[:limit]
    return {k: row[k] for k in keys}


def _thresholds(max_influences, tolerance):
    if type(max_influences) is not int or not 1 <= max_influences < 2**31:
        _invalid("max_influences", "影响上限须为正的 32 位有符号整数")
    if type(tolerance) not in (int, float) or not 0 <= tolerance < 1:
        _invalid("tolerance", "绝对容差须大于等于 0 且小于 1")


def weights(*, name=None, uid=None, modifier=None, armature_uid=None, issue=None,
            max_influences=4, tolerance=1e-5, offset=0, limit=10, fields=None):
    """按原始顶点号分页。只统计选定骨架中同名变形骨的正权重，不推断实际形变。

    多绑定用 modifier 精确名称或 armature_uid 定位。检查原始存储值，遮罩、包络、视口
    开关和前置修改器不会改变统计。unbound、sum_anomalies、over_limit 按全网格计数。
    未绑定点不重复计入和异常。max_influences 为正整数，tolerance 是相对目标 1 的绝对容差。
    issue 省略时返回所有点，ANY 筛选前三类问题的并集。另可按 LOCKED、UNMATCHED、
    AUXILIARY 筛选含相应正权重的点。entries 包括零权重，preview 仅读取并试算归一化，
    不改锁定项、辅助组和无对应骨的组，不添加影响或自动剪枝。limit 也限制每份证据。
    """
    keys = _options("weights", name, uid, modifier, armature_uid, limit, fields, offset)
    if issue is not None and (type(issue) is not str or issue not in WEIGHT_ISSUES):
        _invalid("issue", "筛选项须为 " + "、".join(WEIGHT_ISSUES))
    _thresholds(max_influences, tolerance)
    if "entries" in keys:
        keys += tuple(k for k in ("entry_total", "entries_truncated") if k not in keys)

    def read():
        info, groups, vertices = _inspect(name, uid, modifier, armature_uid, limit)
        samples = {key: dict(count=0, indices=[], truncated=False) for key in _ISSUES.values()}
        items = []
        matched = affected = 0
        # 只保存本页数据。先检查整点，再截断条目、变更及全网格证据。
        for vertex in checked(vertices):
            row = _vertex(vertex, groups, max_influences, tolerance)
            if row["issues"]:
                affected += 1
            for key in row["issues"]:
                group = samples[_ISSUES[key]]
                group["count"] += 1
                if group["count"] <= limit:
                    group["indices"].append(row["index"])
                else:
                    group["truncated"] = True
            if _matches(row, issue):
                if offset <= matched < offset + limit:
                    items.append(_describe(row, keys, limit, max_influences, tolerance))
                matched += 1
        more = offset + limit < matched
        return dict(info, **samples, affected=affected, issue=issue, max_influences=max_influences,
                    tolerance=tolerance, total=matched, limit=limit, offset=offset, items=items,
                    next_offset=offset + limit if more else None, truncated=more)

    return read
