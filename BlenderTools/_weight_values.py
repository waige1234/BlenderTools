"""校验原始点号和绝对权重，计算整批试算与逐条变更，不持有宿主数据。"""

from math import fsum
from struct import pack, unpack

from ._core import QueryError, checked
from ._plans import _validate_name, _validate_uid
from ._queries import _invalid
from ._weight_preview import preview
from ._weights import _members, _vertex


def _values(values):
    if type(values) is not dict or not values:
        _invalid("values", "SET 需要非空的组名到绝对权重的字典")
    result = {}
    for name, value in checked(values.items()):
        try:
            _validate_name("values", name)
        except QueryError:
            _invalid("values", "组名须为非空文本，不能含空字符，UTF-8 最多 63 字节")
        if type(value) not in (int, float) or not 0 <= value <= 1:
            _invalid("values", "绝对权重须为 0 到 1 的有限数值")
        rounded = unpack("!f", pack("!f", value))[0]
        if value > 0 and rounded == 0:
            _invalid("values", "正权重转换为单精度后不能为零")
        result[name] = rounded or 0.0
    return dict(sorted(result.items()))


def validate(uid, modifier, armature_uid, indices, operation, values, max_influences, tolerance, limit):
    _validate_uid("uid", uid)
    _validate_uid("armature_uid", armature_uid)
    _validate_name("modifier", modifier)
    if (type(indices) not in (list, tuple) or not 1 <= len(indices) <= 10000
            or any(type(i) is not int or not 0 <= i < 2**31 for i in checked(indices))
            or len(set(indices)) != len(indices)):
        _invalid("indices", "需要 1 到 10000 个互异的非负 32 位有符号整数")
    if type(operation) is not str or operation not in ("SET", "NORMALIZE"):
        _invalid("operation", "仅支持 SET 或 NORMALIZE")
    if operation == "SET":
        values = _values(values)
    elif values is not None:
        _invalid("values", "NORMALIZE 不接受指定权重")
    if type(max_influences) is not int or not 1 <= max_influences < 2**31:
        _invalid("max_influences", "影响上限须为正的 32 位有符号整数")
    if type(tolerance) not in (int, float) or not 0 <= tolerance < 1:
        _invalid("tolerance", "绝对容差须大于等于 0 且小于 1")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    return dict(action="WEIGHT_EDIT", uid=uid, modifier=modifier, armature_uid=armature_uid,
                indices=sorted(indices), operation=operation, values=values,
                max_influences=max_influences, tolerance=float(tolerance) or 0.0, limit=limit)


def _group_errors(groups, values):
    by_name = {g["name"]: g for g in checked(groups.values())}
    if len(by_name) != len(groups):
        raise QueryError("INVALID_GROUP", "顶点组名称重复，无法按名称指定权重")
    errors = []
    for name in checked(values or ()):
        group = by_name.get(name)
        if group is None:
            errors.append(dict(name=name, reason="GROUP_NOT_FOUND"))
        elif group["kind"] != "DEFORM":
            errors.append(dict(name=name, reason="NON_DEFORM_GROUP"))
        elif group["locked"]:
            errors.append(dict(name=name, reason="LOCKED_GROUP"))
    return errors


def _set(entries, values, cap):
    """仅替换已有记录，显式零和未分配分开处理。允许总和偏离 1。"""
    assignments = {e["name"] for e in checked(entries)}
    for name in checked(values):
        if name not in assignments:
            return dict(blockers=["MISSING_ASSIGNMENT"], missing_group=name, changes=[])
    active, changes = [], []
    for entry in checked(entries):
        if entry["kind"] != "DEFORM":
            continue
        name, before = entry["name"], entry["weight"]
        after = values.get(name, before)
        if after > 0:
            active.append(after)
        if before != after:
            changes.append(dict(index=entry["index"], name=name, before=before, after=after))
    if not active:
        return dict(blockers=["UNBOUND"], changes=[])
    if len(active) > cap:
        return dict(blockers=["OVER_LIMIT"], changes=[])
    return dict(blockers=[], after_sum=fsum(active), after_influences=len(active), changes=changes)


def propose(spec, groups, vertices):
    """检查完整网格。返回有限证据、全部阻止原因和未截断的候选，任一阻止原因使整批不可写。"""
    if spec["indices"][-1] >= len(vertices):
        raise QueryError("INDEX_OUT_OF_RANGE", "顶点索引超出原始网格", total=len(vertices))
    selected = set(spec["indices"])
    values, limit = spec["values"], spec["limit"]
    cap, tolerance = spec["max_influences"], spec["tolerance"]
    errors = _group_errors(groups, values)
    group_reasons = list(dict.fromkeys(e["reason"] for e in errors))
    blockers = dict.fromkeys(group_reasons)
    samples, blocked, changes = [], [], []
    changed_count = blocked_count = 0
    for index, vertex in enumerate(checked(vertices)):
        if vertex.index != index:
            raise QueryError("INVALID_GEOMETRY", "原始顶点号与存储位置不一致", index=index)
        if index not in selected:
            # 独立副本同时保留非目标点，不能复制非法权重或无效组号。
            for _ in _members(vertex, groups):
                pass
            continue
        row = _vertex(vertex, groups, cap, tolerance)
        if errors:
            result = dict(blockers=group_reasons, changes=[])
        elif spec["operation"] == "SET":
            result = _set(row["entries"], values, cap)
        else:
            result = preview(row["entries"], cap, tolerance)
        reasons = result["blockers"]
        sample = dict(vertex=index, before_sum=row["weight_sum"], locked_sum=row["locked_sum"],
                      before_influences=row["influences"], after_sum=result.get("after_sum"),
                      after_influences=None if reasons else result.get("after_influences", row["influences"]),
                      blockers=reasons)
        if "missing_group" in result:
            sample["missing_group"] = result["missing_group"]
        if len(samples) < limit:
            samples.append(sample)
        if reasons:
            blockers.update(dict.fromkeys(reasons))
            blocked_count += 1
            if len(blocked) < limit:
                blocked.append(sample)
        elif result["changes"]:
            changed_count += 1
            changes.extend(dict(vertex=index, **change) for change in checked(result["changes"]))

    details = dict(requested_count=len(selected), changed_count=changed_count, change_total=len(changes),
                   changes=changes[:limit], changes_truncated=len(changes) > limit,
                   samples=samples, samples_truncated=len(selected) > limit,
                   blocked_count=blocked_count, blocked_vertices=blocked, blocked_truncated=blocked_count > limit,
                   blocked_group_count=len(errors), blocked_groups=errors[:limit],
                   blocked_groups_truncated=len(errors) > limit)
    return details, list(blockers), changes
