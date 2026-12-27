"""角色质量规则。场景单位只判一次，层级按骨架对象，权重按每个修改器的目标独立判断。"""

from hashlib import sha256
from math import isfinite
from struct import pack
from sys import float_info

from . import _bindings, _weights
from ._armature import _depth
from ._core import QueryError, checked
from ._materials import paging
from ._plans import _validate_uid, digest
from ._queries import _host, _identity, _invalid, _ordered, _page, _ref, _target, _uid
from ._rig import resolve_armature


DEFAULTS = {
    "units": dict(unit_system=None, unit_scale=None),
    "hierarchy": dict(min_roots=1, max_roots=1, root_name=None, min_deform_bones=1,
                      max_bones=None, max_depth=None),
    "binding": dict(min_vertices=1, min_bindings=1, max_bindings=1, max_unavailable=0,
                    max_external=0, max_viewport_disabled=None, max_render_disabled=None,
                    max_groups_disabled=0, max_missing_masks=0),
    "weights": dict(max_unbound=0, max_sum_anomalies=0, max_over_limit=0, max_unmatched_groups=None),
}


def _policy(rules):
    values = {k: v for group in DEFAULTS.values() for k, v in group.items()}
    if rules is not None:
        if type(rules) is not dict:
            _invalid("rules", "规则须为扁平字典")
        for key, value in rules.items():
            if type(key) is not str or key not in values:
                _invalid("rules", "未知角色规则，见 help")
            if value is not None:
                if key == "unit_scale":
                    valid = type(value) in (int, float) and 0 < value <= float_info.max
                elif key == "unit_system":
                    valid = type(value) is str and value in ("METRIC", "IMPERIAL", "NONE")
                elif key == "root_name":
                    valid = type(value) is str and value.strip() and "\x00" not in value
                    if valid:
                        try:
                            value.encode("utf8")
                        except UnicodeEncodeError:
                            valid = False
                else:
                    valid = type(value) is int and 0 <= value <= 2**53-1
                if not valid:
                    _invalid("rules", f"{key} 的值不符合规则类型或范围")
            values[key] = value
    for key in ("roots", "bindings"):
        lo, hi = values["min_"+key], values["max_"+key]
        if lo is not None and hi is not None and lo > hi:
            _invalid("rules", key+" 下限不能超过上限")
    if all(v is None for v in values.values()):
        _invalid("rules", "至少启用一条规则")
    return values


def _judge(group, metrics, policy, scale_tolerance=0):
    failures = []
    tested = 0
    for key in DEFAULTS[group]:
        limit = policy[key]
        if limit is None:
            continue
        tested += 1
        if key.startswith(("min_", "max_")):
            actual = metrics[key[4:]]
            failed = actual < limit if key.startswith("min_") else actual > limit
        else:
            actual = metrics[key]
            failed = abs(actual-limit) > scale_tolerance if key == "unit_scale" else actual != limit
        if failed:
            failures.append(dict(group=group, rule=key, actual=actual, limit=limit))
    return dict(metrics=metrics, tested=tested, failures=failures, passed=not failures if tested else None)


def _hierarchy(obj, policy, samples):
    depths, roots, links = {}, [], []
    deform = depth = 0
    for bone in checked(obj.data.bones):
        depth = max(depth, _depth(bone, depths))
        if bone.parent is None:
            roots.append(bone.name)
        deform += bone.use_deform
        links.append((bone.name, bone.parent.name if bone.parent else None, bone.use_deform, bone.use_connect))
    metrics = dict(roots=len(roots), root_name=roots[0] if len(roots) == 1 else None,
                   bones=len(links), deform_bones=deform, depth=depth)
    return dict(_judge("hierarchy", metrics, policy), roots=roots[:samples], roots_truncated=len(roots) > samples,
                hierarchy_digest=digest(links))


def _skin(obj, rig, policy, samples, max_influences, tolerance):
    groups, counts = _weights._groups(obj, rig)
    issues = {k: dict(count=0, indices=[], truncated=False) for k in _weights._ISSUES.values()}
    affected = peak = 0
    fingerprint = sha256(digest(groups).encode())
    for vertex in checked(obj.data.vertices):
        row = _weights._vertex(vertex, groups, max_influences, tolerance)
        peak = max(peak, row["influences"])
        affected += bool(row["issues"])
        # 即使点号样本已截断、分类计数未变，也能核对原始组及权重。
        fingerprint.update(pack("<II", row["index"], row["entry_total"]))
        for entry in checked(row["entries"]):
            fingerprint.update(pack("<Id", entry["index"], entry["weight"]))
        for issue in row["issues"]:
            evidence = issues[_weights._ISSUES[issue]]
            evidence["count"] += 1
            if evidence["count"] <= samples:
                evidence["indices"].append(row["index"])
            else:
                evidence["truncated"] = True
    metrics = {k: v["count"] for k, v in issues.items()}
    metrics.update(unmatched_groups=counts["UNMATCHED"], peak_influences=peak, affected=affected)
    return dict(_judge("weights", metrics, policy), issues=issues, group_counts=counts,
                weights_digest=fingerprint.hexdigest())


def _mesh(obj, scene_ids, policy, samples, max_influences, tolerance):
    modifiers = _bindings.armature_modifiers(obj)
    metrics = dict(vertices=len(obj.data.vertices), bindings=len(modifiers), unavailable=0, external=0,
                   viewport_disabled=0, render_disabled=0, groups_disabled=0, missing_masks=0)
    rows, hashes = [], []
    tested = failures = inspected = 0
    for i, mod in modifiers:
        info = _bindings._row(obj, i, mod, _bindings.BINDING_FIELDS)
        if info["status"] in ("EVALUATED", "EDIT_ARMATURE"):
            raise QueryError("BINDING_UNAVAILABLE", "无法核实原始静止骨", status=info["status"])
        metrics["unavailable"] += not info["available"]
        metrics["viewport_disabled"] += not info["show_viewport"]
        metrics["render_disabled"] += not info["show_render"]
        metrics["groups_disabled"] += not info["use_vertex_groups"]
        metrics["missing_masks"] += info["mask_exists"] is False
        info["in_scene"] = _uid(mod.object) in scene_ids if mod.object is not None else None
        metrics["external"] += info["in_scene"] is False
        info["weights"] = None
        if info["available"]:
            skin = _skin(obj, mod.object, policy, samples, max_influences, tolerance)
            inspected += 1
            info["weights"] = skin
            tested += skin["tested"]
            failures += len(skin["failures"])
        hashes.append(digest(info))
        if len(rows) < samples:
            rows.append(info)
    result = _judge("binding", metrics, policy)
    result["tested"] += tested
    result["passed"] = not (result["failures"] or failures) if result["tested"] else None
    return dict(result, parent=_ref(obj.parent), bindings=rows, bindings_truncated=len(modifiers) > samples,
                bindings_digest=digest(hashes), inspected_bindings=inspected, weight_violations=failures)


def _scope(scene, layer, uid):
    scene_ids = {_uid(o) for o in checked(scene.objects)}
    if uid is None:
        targets = (o for o in checked(scene.objects) if o.type in ("ARMATURE", "MESH"))
    else:
        obj = _target(scene, layer, None, uid, expected=None)
        if obj.type not in ("ARMATURE", "MESH"):
            raise QueryError("WRONG_TYPE", "目标须为网格或骨架对象", type=obj.type)
        targets = [obj]
        if obj.type == "MESH":
            targets.extend(mod.object for _, mod in _bindings.armature_modifiers(obj)
                           if _uid(mod.object) in scene_ids and mod.object.type == "ARMATURE")
    return _ordered(targets), scene_ids


def rig_check(*, uid=None, rules=None, max_influences=4, tolerance=1e-5, scale_tolerance=1e-6,
              sample_limit=10, offset=0, limit=20):
    """检查当前场景网格、静止骨架及单位。指定网格 UID 时包含场景内修改器目标，骨架 UID 仅查该骨架。

    rules 为扁平字典，None 禁用，min_/max_ 为含端点的数量限制。unit_system 精确匹配
    METRIC、IMPERIAL、NONE，unit_scale 用绝对容差 scale_tolerance。root_name 要求唯一同名根。
    每个可读绑定独立统计原始正变形权重，和容差 tolerance，影响上限 max_influences。
    max_unbound、max_sum_anomalies、max_over_limit 限制每个绑定的问题点数量。
    sample_limit 限制根、修改器与各类点号样本。status 看全范围，违规 FAIL 仍为 ok。
    EMPTY 表示没有可判定的角色对象且没有单位违规。只读，不推断实际形变。
    """
    if uid is not None:
        _validate_uid("uid", uid)
    paging(offset, limit)
    if type(sample_limit) is not int or not 1 <= sample_limit <= 100:
        _invalid("sample_limit", "样本数须为 1 至 100 的整数")
    if type(scale_tolerance) not in (int, float) or not 0 <= scale_tolerance <= float_info.max:
        _invalid("scale_tolerance", "单位比例绝对容差须为非负有限数")
    _weights._thresholds(max_influences, tolerance)
    policy = _policy(rules)

    def read():
        _, scene, layer = _host()
        targets, scene_ids = _scope(scene, layer, uid)
        settings = scene.unit_settings
        if not isfinite(settings.scale_length) or settings.scale_length <= 0:
            raise QueryError("INVALID_RESULT", "场景单位比例无效")
        units = _judge("units", dict(unit_system=settings.system, unit_scale=settings.scale_length),
                       policy, scale_tolerance)
        counts = dict.fromkeys(DEFAULTS, 0)
        counts["units"] = len(units["failures"])
        failed = tested = 0
        rows, hashes = {}, []
        for i, obj in enumerate(checked(targets)):
            if obj.type == "ARMATURE":
                resolve_armature(None, _uid(obj))
                row = _hierarchy(obj, policy, sample_limit)
                counts["hierarchy"] += len(row["failures"])
            else:
                _bindings.resolve_mesh(None, _uid(obj))
                row = _mesh(obj, scene_ids, policy, sample_limit, max_influences, tolerance)
                counts["binding"] += len(row["failures"])
                counts["weights"] += row["weight_violations"]
            row.update(object=_identity(obj), kind=obj.type)
            failed += row["passed"] is False
            tested += row["passed"] is not None
            hashes.append(digest(row))
            if offset <= i < offset+limit:
                rows[i] = row
        config = dict(scene=_ref(scene), uid=uid, rules=policy, max_influences=max_influences,
                      tolerance=tolerance, scale_tolerance=scale_tolerance, sample_limit=sample_limit)
        page = _page(range(len(targets)), offset, limit, rows.__getitem__)
        status = "FAIL" if failed or counts["units"] else "PASS" if tested else "EMPTY"
        return dict(page, **config, units=units, failed_objects=failed, tested_objects=tested, violations=counts,
                    status=status, passed=None if status == "EMPTY" else status == "PASS",
                    report_digest=digest([config, units, hashes]))
    return read
