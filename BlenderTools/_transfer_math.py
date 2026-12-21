"""静止基补偿。行存储、列向量，XYZ 欧拉角用弧度。只求指定时刻，不插值。"""

from math import atan2, cos, dist, hypot, isclose, pi, remainder, sin, tau
from sys import float_info

from ._core import QueryError, check_time, checked
from ._keyframe_values import _single
from ._retarget_map import _basis, _local, _vector
from ._retarget_motion import _angle, _multiply, _relative, _transform
from ._retarget_values import axes


_ANGULAR_EPS = 1e-6
_GIMBAL_EPS = 1e-5
_STORAGE_EPS = 2e-5


def _transpose(matrix):
    return [list(row) for row in zip(*matrix, strict=True)]


def local_rest(bones, name):
    """从静止骨架快照取相对直接父骨的旋转基。根骨保留骨架空间朝向。"""
    check_time()

    def basis(key):
        bone = bones.get(key)
        result = _basis(bone.get("matrix")) if isinstance(bone, dict) and "parent" in bone else None
        if result is None:
            raise QueryError("INVALID_REST", "无法核准静止骨旋转基", bone=key)
        return result

    child = basis(name)
    parent = bones[name]["parent"]
    if parent == name:
        raise QueryError("INVALID_REST", "静止骨不能指向自身", bone=name)
    return _transpose(child if parent is None else _local(child, basis(parent)))


def _rotation(matrix):
    if (not isinstance(matrix, (list, tuple)) or len(matrix) != 3
            or not all(_vector(row, 3) for row in matrix)):
        raise QueryError("INVALID_REST", "静止旋转须为有限的 3×3 矩阵")
    length, basis, issue = axes(matrix)
    if issue or not isclose(length, 1, rel_tol=1e-5):
        raise QueryError("INVALID_REST", "静止旋转基须正交、右手且无缩放")
    return basis


def _xyz(angles):
    """Blender XYZ 输入对应 Rz @ Ry @ Rx。"""
    x, y, z = angles
    cx, cy, cz = cos(x), cos(y), cos(z)
    sx, sy, sz = sin(x), sin(y), sin(z)
    return [[cz*cy, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx],
            [sz*cy, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx],
            [-sy, cy*sx, cy*cx]]


def _continuous(matrix, anchor, first, blockers):
    """在两组等价 XYZ 解中，分别逐轴加减整圈，再比较到参考角的距离。"""
    a, b, c = matrix
    cy = hypot(a[0], b[0])
    if cy <= _GIMBAL_EPS:
        blockers.append("GIMBAL_LOCK")
        return None
    x, y, z = atan2(c[1], c[2]), atan2(-c[0], cy), atan2(b[0], a[0])
    candidates = []
    for angles in ((x, y, z), (x+pi, pi-y, z+pi)):
        row = [base + remainder(angle - base, tau) for angle, base in zip(angles, anchor, strict=True)]
        candidates.append((dist(row, anchor), row))
    (best, row), (other, _) = sorted(candidates)
    if not first and (other - best <= _ANGULAR_EPS or _jump(row, anchor)):
        blockers.append("EULER_JUMP")
    return row


def _jump(row, last):
    return any(abs(a-b) >= pi - _ANGULAR_EPS for a, b in zip(row, last, strict=True))


def _store(raw, source, blockers, location):
    """阻止溢出和不可接受的舍入；返回的占位行不能用于执行受阻计划。"""
    if _vector(raw, 3):
        stored = [_single(x) for x in raw]
        rel = 2e-6 if location else 0.0
        if all((not x or y != 0) and isclose(x, y, rel_tol=rel, abs_tol=_STORAGE_EPS)
               for x, y in zip(raw, stored, strict=True)):
            return stored
    blockers.append("LOCATION_PRECISION" if location else "ROTATION_PRECISION")
    return [_single(x) for x in source]


def transform(source_rest, target_rest, values, *, location, scale, compensate_rest):
    """将逐键 XYZ 向量转到目标局部空间，返回单精度结果和去重阻止码。

    平移以目标/源长度比缩放。仅在补偿且基不同的情况下重解欧拉角，首键参考源角，
    后续参考上一目标键。直接传递保留源多圈。任何阻止码均使整批结果不可写入。
    """
    check_time()
    if type(location) is not bool or type(compensate_rest) is not bool:
        raise QueryError("INVALID_ARGUMENT", "位置与补偿标志须为布尔值")
    if type(scale) not in (int, float) or not 0 < scale <= float_info.max:
        raise QueryError("INVALID_RESULT", "传递比例须为正有限数")
    if not isinstance(values, (list, tuple)):
        raise QueryError("INVALID_RESULT", "通道数据须为三元向量序列")
    src, dst = _rotation(source_rest), _rotation(target_rest)
    different = any(dist(a, b) > 1e-7 for a, b in zip(src, dst, strict=True))
    change = _multiply(_transpose(dst), src) if compensate_rest and different else None
    rows, blockers = [], []
    previous = previous_matrix = None
    for i, row in enumerate(checked(values)):
        if not _vector(row, 3):
            raise QueryError("INVALID_RESULT", "通道值须为有限单精度范围内的三个数", index=i)
        if location:
            raw = _transform(change, row, scale) if change else [scale*x for x in row]
            stored = _store(raw, row, blockers, True)
        else:
            desired, raw = _xyz(row), row
            if change:
                desired = _multiply(change, desired)
                if previous is not None and (_jump(row, previous)
                        or _angle(_relative(desired, previous_matrix)) >= 180 - 1e-5):
                    blockers.append("EULER_JUMP")
                raw = _continuous(desired, rows[-1] if rows else row, i == 0, blockers)
            if raw is None:
                stored = [_single(x) for x in row]
            else:
                stored = _store(raw, row, blockers, False)
                if change and rows and _jump(stored, rows[-1]):
                    blockers.append("EULER_JUMP")
                actual = _xyz(stored)
                if any(dist(a, b) > _STORAGE_EPS for a, b in zip(actual, desired, strict=True)):
                    blockers.append("ROTATION_PRECISION")
            previous, previous_matrix = row, desired
        rows.append(stored)
    return rows, list(dict.fromkeys(blockers))
