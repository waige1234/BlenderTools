"""骨架空间静止骨映射。只使用脱离宿主的值，保留全部输入行及精确骨名。"""

from collections import Counter
from math import atan2, degrees, dist, hypot, isclose
from statistics import median

from ._core import check_time, checked


_FLOAT_MAX = float.fromhex("0x1.fffffep127")
_ANGLE_EPS = 0.001  # 度
_REL_EPS = 2e-5


def _vector(value, n):
    return (isinstance(value, (tuple, list)) and len(value) == n
            and all(type(x) in (int, float) and -_FLOAT_MAX <= x <= _FLOAT_MAX for x in value))


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def _unit(v):
    length = hypot(*v)
    return tuple(x / length for x in v)


def _basis(matrix):
    """以列向量表示右手旋转基，拒绝奇异、镜像和明显非正交的矩阵。"""
    if (not isinstance(matrix, (tuple, list)) or len(matrix) != 4
            or not all(_vector(row, 4) for row in matrix)):
        return None
    x, y, z = [tuple(row[i] for row in matrix[:3]) for i in range(3)]
    if (any(abs(hypot(*axis)-1) > 1e-4 for axis in (x, y, z))
            or abs(_dot(x, y)) > 1e-4 or dist(_cross(x, y), z) > 2e-4):
        return None
    # 用 Y 轴保留骨长方向，去掉单精度累积的微小非正交误差。
    y, z = _unit(y), _unit(_cross(x, y))
    return _cross(y, z), y, z


def _local(basis, parent):
    return tuple(tuple(_dot(p, axis) for p in parent) for axis in basis)


def _angle(left, right):
    # 相对旋转的反对称部分和迹分别给出 2sin 与 2cos，兼顾接近 0 和 180 度。
    r = _local(right, left)
    sine = hypot(r[1][2]-r[2][1], r[2][0]-r[0][2], r[0][1]-r[1][0])
    return degrees(atan2(sine, r[0][0] + r[1][1] + r[2][2] - 1))


def _hierarchy(bones, mapped):
    """一次记忆每根骨骼的根、深度、祖先是否全有一对一映射。支持任意存储顺序。"""
    tree = {}
    for name in checked(bones):
        branch = {}
        while name in bones and name not in tree and name not in branch:
            check_time()
            branch[name] = None
            name = bones[name]["parent"]
        for child in checked(reversed(branch)):
            parent = bones[child]["parent"]
            if parent is None:
                tree[child] = (child, 0, True)
            elif parent not in tree or tree[parent][0] is None:
                tree[child] = (None, None, False)  # 父级丢失或环路
            else:
                root, depth, closed = tree[parent]
                tree[child] = (root, depth + 1, closed and parent in mapped)
    return tree


def _facts(bones, names, mapped, root, side):
    tree = _hierarchy(bones, mapped)
    axes = {name: _basis(bone["matrix"]) for name, bone in checked(bones.items())}
    facts = {}
    for name in checked(names):
        if name not in bones:
            continue
        bone = bones[name]
        parent = bone["parent"]
        top, depth, closed = tree[name]
        errors = []
        if top is None:
            errors.append("INVALID_HIERARCHY")
        elif top != root:
            errors.append("OUTSIDE_ROOT")
        if not closed:
            errors.append("UNMAPPED_ANCESTOR")
        head, tail = (list(bone[k]) if _vector(bone[k], 3) else None for k in ("head", "tail"))
        basis = axes[name]
        local = basis
        if parent is not None:
            local = _local(basis, axes[parent]) if basis and axes.get(parent) else None
        length = dist(head, tail) if head and tail else None
        if not local or length is None:
            errors.append("INVALID_REST")
        if length is None or length <= 1e-8:
            errors.append("INVALID_LENGTH")
        if bone["connected"]:
            joint = bones[parent]["tail"] if parent in bones else None
            if not head or not _vector(joint, 3) or dist(head, joint) > max(1e-5, (length or 0)*_REL_EPS):
                errors.append("BROKEN_CONNECTION")
        fields = dict(parent=parent, depth=depth, head=head, tail=tail, length=length,
                      connected=bone["connected"], deform=bone["deform"])
        facts[name] = (basis, local, errors, {side + "_" + k: v for k, v in fields.items()})
    return facts


def _compare(row, left, right, pairs):
    blockers, warnings = row["blockers"], row["warnings"]
    a, b = row["source_parent"], row["target_parent"]
    if (a is None) != (b is None) or (a in pairs and pairs[a] != b):
        blockers.append("PARENT_MISMATCH")
    if row["source_connected"] != row["target_connected"]:
        blockers.append("CONNECTION_MISMATCH")
    if row["source_deform"] != row["target_deform"]:
        warnings.append("DEFORM_MISMATCH")
    if "INVALID_LENGTH" not in blockers:
        source, target = row["source_length"], row["target_length"]
        row["ratio"] = target / source
        if not isclose(source, target, rel_tol=_REL_EPS, abs_tol=1e-7):
            warnings.append("LENGTH_DIFFERENCE")
        vectors = []
        for side in ("source", "target"):
            head, tail = row[side + "_head"], row[side + "_tail"]
            vectors.append(_unit([t-h for t, h in zip(tail, head)]))
        row["direction_angle_deg"] = degrees(atan2(hypot(*_cross(*vectors)), _dot(*vectors)))
        if row["direction_angle_deg"] > _ANGLE_EPS:
            warnings.append("DIRECTION_DIFFERENCE")
    for i, key in enumerate(("armature_angle_deg", "rest_angle_deg")):
        if left[i] and right[i]:
            row[key] = _angle(left[i], right[i])
    if row["rest_angle_deg"] is not None and row["rest_angle_deg"] > _ANGLE_EPS:
        warnings.append("REST_ORIENTATION")
    for field in ("head", "tail"):
        source, target = row["source_" + field], row["target_" + field]
        if source and target:
            row[field + "_distance"] = dist(source, target)


def _offset(row, source, target, scale):
    """根骨直接比较骨架空间起点。非连接子骨按所选比例比较各自父骨局部的离尾向量。"""
    if row["source_connected"]:
        return
    if row["source_parent"] is None:
        row["offset_space"] = "ARMATURE"
        a, b = row["source_head"], row["target_head"]
    else:
        row["offset_space"] = "PARENT"
        offsets = []
        for side, bones, factor in (("source", source, scale), ("target", target, 1)):
            parent = bones[row[side + "_parent"]]
            delta = [x-y for x, y in zip(row[side + "_head"], parent["tail"])]
            offsets.append([factor*_dot(axis, delta) for axis in _basis(parent["matrix"])])
        a, b = offsets
    row["rest_offset"] = dist(a, b)
    if row["rest_offset"] > max(1e-5, _REL_EPS * max(hypot(*a), hypot(*b))):
        row["warnings"].append("REST_OFFSET")


def analyze(source, target, mapping, root, supports, scale_bone):
    """按输入顺序保留完整诊断。覆盖率只计两端均存在且唯一的对应，比例仅取结构有效行。

    坐标和距离均在各自骨架空间。rest_angle_deg 比较相对直接父骨的完整旋转基，
    根骨使用自身的骨架空间基。direction_angle_deg 仅比较头尾方向，无法检测绕轴旋转。
    rest_offset 见 offset_space。位置容限为 1e-5 与较大向量长度乘 2e-5 中的较大者。
    """
    counts = {side: Counter(pair[side] for pair in checked(mapping)) for side in ("source", "target")}
    pairs = {p["source"]: p["target"] for p in checked(mapping)
             if p["source"] in source and p["target"] in target
             and counts["source"][p["source"]] == counts["target"][p["target"]] == 1}
    targets = set(pairs.values())
    target_root = pairs.get(root)
    valid_root = (target_root is not None and source[root]["parent"] is None
                  and target[target_root]["parent"] is None)
    left = _facts(source, counts["source"], pairs, root, "source")
    right = _facts(target, counts["target"], targets, target_root, "target")
    items, unique = [], {}
    for index, pair in enumerate(checked(mapping)):
        a, b = pair["source"], pair["target"]
        row = dict(index=index, source=a, target=b, same_name=a == b, ratio=None, rest_angle_deg=None,
                   direction_angle_deg=None, armature_angle_deg=None, head_distance=None, tail_distance=None,
                   rest_offset=None, offset_space=None, blockers=[], warnings=[])
        for side, name, facts in (("source", a, left), ("target", b, right)):
            if counts[side][name] > 1:
                row["blockers"].append("DUPLICATE_" + side.upper())
            if name not in facts:
                row["blockers"].append("MISSING_" + side.upper())
                for key in ("parent", "depth", "head", "tail", "length", "connected", "deform"):
                    row[side + "_" + key] = None
            else:
                row["blockers"].extend(facts[name][2])
                row.update(facts[name][3])
        if a == root and not valid_root:
            row["blockers"].append("INVALID_ROOT")
        if a in left and b in right:
            _compare(row, left[a], right[b], pairs)
        row["blockers"] = list(dict.fromkeys(row["blockers"]))
        if a in pairs:
            unique[a] = row
        items.append(row)

    # 即使输入是从末端到根的逆序，支撑点也不能绕过祖先的结构错误。
    for row in checked(sorted(unique.values(), key=lambda r: r["source_depth"] or 0)):
        parent = unique.get(row["source_parent"])
        if parent and parent["blockers"] and not row["blockers"]:
            row["blockers"].append("INVALID_ANCESTOR")

    blockers = [] if valid_root else ["INVALID_ROOT"]
    checks = []
    for entry in checked(supports):
        row = unique.get(entry["bone"])
        issues = [] if valid_root and row and not row["blockers"] else ["INVALID_SUPPORT"]
        checks.append(dict(entry, target=pairs.get(entry["bone"]), blockers=issues))
        blockers.extend(issues)

    ratios = {name: row["ratio"] for name, row in checked(unique.items()) if not row["blockers"]}
    low, high = (min(ratios.values()), max(ratios.values())) if ratios else (None, None)
    if scale_bone is not None:
        scale = ratios.get(scale_bone)
        if scale is None:
            blockers.append("INVALID_SCALE_BONE")
    else:
        scale = median(ratios.values()) if ratios else None
    unmapped_source = [name for name in checked(source) if name not in pairs]
    unmapped_target = [name for name in checked(target) if name not in targets]
    warnings = ["PARTIAL_MAPPING"] if unmapped_source or unmapped_target else []
    if ratios and not isclose(low, high, rel_tol=_REL_EPS):
        warnings.append("NON_UNIFORM_SCALE")
    for row in checked(items):
        if scale and not row["blockers"]:
            _offset(row, source, target, scale)
        if scale and row["ratio"] and not isclose(row["ratio"], scale, rel_tol=_REL_EPS):
            row["warnings"].append("NON_UNIFORM_SCALE")
        blockers.extend(row["blockers"])
        warnings.extend(row["warnings"])
    return dict(items=items, blockers=list(dict.fromkeys(blockers)), warnings=list(dict.fromkeys(warnings)),
                root=root, target_root=target_root, supports=checks, scale=scale, scale_bone=scale_bone,
                scale_method="BONE" if scale_bone is not None else "MEDIAN", ratio_min=low, ratio_max=high,
                source_total=len(source), target_total=len(target), mapped_total=len(pairs), valid_total=len(ratios),
                source_coverage=len(pairs)/len(source) if source else 0,
                target_coverage=len(pairs)/len(target) if target else 0,
                unmapped_source=unmapped_source, unmapped_target=unmapped_target)
