"""只计算待写入的 UV 面角。与宿主相同的单精度舍入后再做保护检查。"""

from collections import Counter
from copy import copy
from math import cos, fsum, isfinite, radians, remainder, sin
from struct import pack, unpack
from sys import float_info

from ._core import QueryError, checked
from ._queries import _epsilon, _invalid, _text
from ._uv_islands import analyze
from ._uv_overlap import _report as overlap_report


def _number(key, value):
    if type(value) not in (int, float) or not -float_info.max <= value <= float_info.max:
        _invalid(key, "变换参数须为有限数")
    return float(value)


def _pair(key, pair):
    if type(pair) not in (tuple, list) or len(pair) != 2:
        _invalid(key, "需要两个数，依次为 U、V")
    return [_number(key, value) for value in pair]


def parameters(layer, islands, translate, scale, rotation, pivot, epsilon, limit):
    _text("layer", layer)
    if layer is None:
        _invalid("layer", "必须明确指定原始 UV 层名")
    if (type(islands) not in (list, tuple) or not 1 <= len(islands) <= 100
            or any(type(i) is not int or not 0 <= i <= 2**31 - 1 for i in islands)
            or len(set(islands)) != len(islands)):
        _invalid("islands", "须给出 1 到 100 个互不重复的非负整数岛 id")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    scale = _pair("scale", scale)
    if min(scale) <= 0:
        _invalid("scale", "只支持正缩放")
    return dict(layer=layer, islands=sorted(islands), translate=_pair("translate", translate),
                scale=scale, rotation=_number("rotation", rotation), pivot=_pair("pivot", pivot),
                epsilon=_epsilon(epsilon), limit=limit)


def _rotation(angle):
    # 整直角使用精确值，避免整数块边界被微小残差推到相邻块。
    angle = remainder(angle, 360.0)
    if angle % 90 == 0:
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[int(angle // 90) % 4]
    return cos(radians(angle)), sin(radians(angle))


def _map(point, spec, c, s):
    u, v = point
    x, y = spec["pivot"]
    su, sv = spec["scale"]
    du, dv = spec["translate"]
    try:
        # 展开枢轴项再求和，远处枢轴与反向平移相消时保留小坐标。
        a = fsum((c * su * u, -s * sv * v, -c * su * x, s * sv * y, x, du))
        b = fsum((s * su * u, c * sv * v, -s * su * x, -c * sv * y, y, dv))
        value = unpack("!ff", pack("!ff", a, b))
    except (OverflowError, ValueError):
        return None
    return value if all(isfinite(z) for z in value) else None


def transform(geo, spec):
    eps, limit = spec["epsilon"], spec["limit"]
    original = analyze(geo, eps, limit)
    missing = [key for key in spec["islands"] if key not in original.groups]
    if missing:
        raise QueryError("UV_ISLAND_NOT_FOUND", "当前原始层没有指定的岛 id", ids=missing[:limit])
    faces = sorted(f for key in spec["islands"] for f in checked(original.groups[key]))
    details = {"layer": spec["layer"], "uv_before": original.summary(faces, limit)}
    issues, updates = {}, {}
    if spec.get("check_overlaps"):
        allowed = {tuple(pair) for pair in spec["allow_pairs"]}
        details["overlap_before"] = overlap_report(geo, eps, allowed, 0, limit, groups=original.groups)
        details["overlap_after"] = None
        if not details["overlap_before"]["complete"]:
            issues["overlap_incomplete"] = spec["islands"]
    if original.invalid:
        issues["invalid_faces"] = original.invalid
    # 岛检查仅配对两面共边。选中多面共边时无法证明变换保留各侧关系。
    uses = Counter(e for edges in geo.face_edges for e in checked(edges))
    ambiguous = {e for f in faces for e in checked(geo.face_edges[f]) if uses[e] > 2}
    if ambiguous:
        issues["multi_face_edges"] = sorted(ambiguous)
    c, s = _rotation(spec["rotation"])
    coords = list(geo.uv)
    for face in checked(faces):
        for i in checked(original.corners(face)):
            value = _map(geo.uv[i], spec, c, s)
            if value is None:
                issues.setdefault("overflow_loops", []).append(i)
            elif value != tuple(geo.uv[i]):
                coords[i] = updates[i] = value
                if geo.pins[i]:
                    issues.setdefault("pinned_loops", []).append(i)

    if "overflow_loops" in issues:
        return dict(details, uv_after=None, changed_loops=None), issues, {}

    result = copy(geo)
    result.uv = coords
    proposed = analyze(result, eps, limit)
    details.update(changed_loops=len(updates), uv_after=proposed.summary(faces, limit))
    # 岛总数不变仍可能改变局部断边。必须按边号比较整层。
    changed = set(original.split_ids).symmetric_difference(proposed.split_ids)
    if changed:
        issues["split_edges"] = sorted(changed)
    for face in checked(faces):
        a, b = original.areas[face], proposed.areas[face]
        corners = original.corners(face)
        for i in checked(corners):
            j = i + 1 if i + 1 < corners.stop else corners.start
            if coords[i] == coords[j] and geo.uv[i] != geo.uv[j]:
                issues.setdefault("collapsed_edge_loops", []).append(i)
        if min(abs(a), abs(b)) <= eps * eps or (a < 0) != (b < 0):
            issues.setdefault("degenerate_or_flipped_faces", []).append(face)
        if original.tiles[face] is None or proposed.tiles[face] is None:
            issues.setdefault("unknown_tile_faces", []).append(face)
    if spec.get("check_overlaps"):
        if changed or original.groups != proposed.groups:
            # 旧的岛号不能套在新分区上，即便两个分区的岛数相同。
            issues["overlap_partition_changed"] = spec["islands"]
        else:
            unlisted = set()
            after = overlap_report(result, eps, allowed, 0, limit,
                                   groups=proposed.groups, unexpected_ids=unlisted)
            details["overlap_after"] = after
            if not after["complete"]:
                issues["overlap_incomplete"] = spec["islands"]
            if unlisted:
                issues["overlap_islands"] = sorted(unlisted)
    return details, issues, updates
