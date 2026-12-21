"""单个骨端的前向运动学。普通值、列向量、XYZ 弧度，不依赖宿主或场景帧。"""

from dataclasses import dataclass
from math import dist

from ._core import QueryError, check_time, checked
from ._retarget_map import _basis, _vector
from ._retarget_motion import _object_frame, _relative, _sub, _transform
from ._transfer_math import _transpose, _xyz, local_rest


_ZERO = (0, 0, 0)


@dataclass(frozen=True)
class _Chain:
    origin: list
    axes: list
    scale: float
    links: tuple
    tip: tuple


def _add(a, b):
    return [x + y for x, y in zip(a, b, strict=True)]


def _xyz_vector(value):
    if not _vector(value, 3):
        raise QueryError("INVALID_RESULT", "支撑点计算需要三个有限分量")
    return value


def prepare(rest, world, root, support, point):
    """预计算支撑骨至根的静止变换。只接受标准继承、单位姿势缩放和根局部位移。"""
    check_time()
    if (not isinstance(world, (tuple, list)) or len(world) != 4
            or not all(_vector(r, 4) for r in world) or tuple(world[3]) != (0, 0, 0, 1)):
        raise QueryError("INVALID_TRANSFORM", "对象世界矩阵无效")
    origin, axes, scale = _object_frame(world)
    if not isinstance(rest, dict) or point not in ("HEAD", "TAIL"):
        raise QueryError("INVALID_SUPPORT", "须指定有效的静止骨架及支撑骨端")
    links, seen = [], set()
    name = support
    while True:
        check_time()
        if not isinstance(name, str) or name in seen or not isinstance(rest.get(name), dict):
            raise QueryError("INVALID_HIERARCHY", "支撑链缺少骨骼或存在环路")
        seen.add(name)
        bone = rest[name]
        parent = bone.get("parent")
        if (parent is None) != (name == root) or not (parent is None or isinstance(parent, str)):
            raise QueryError("INVALID_HIERARCHY", "支撑链不属于指定顶层根骨", bone=name)
        if (not bone.get("local_location", True) or not bone.get("inherit_rotation", True)
                or bone.get("inherit_scale", "FULL") != "FULL"):
            raise QueryError("BONE_INHERITANCE", "支撑链需要标准继承", bone=name)
        basis = local_rest(rest, name)
        head, tail = bone.get("head"), bone.get("tail")
        if not _vector(head, 3) or not _vector(tail, 3) or dist(head, tail) <= 1e-8:
            raise QueryError("INVALID_REST", "支撑链静止端点无效", bone=name)
        if name == support:
            tip = _ZERO if point == "HEAD" else (0, dist(head, tail), 0)
        if parent is None:
            links.append((name, basis, tuple(head)))
            break
        # 子骨头部相对于父骨头部的偏移，保留不连接时的间隙与侧向分量。
        parent_head = rest[parent].get("head")
        if not _vector(parent_head, 3):
            raise QueryError("INVALID_REST", "父骨头部无效", bone=parent)
        offset = _transform(_basis(rest[parent]["matrix"]), _sub(head, parent_head))
        links.append((name, basis, offset))
        name = parent
    return _Chain(origin, axes, scale, tuple(links), tip)


def position(prepared, location, rotations):
    """把支撑骨端逐层换算到父空间，最后返回世界位置。省略的骨骼旋转视为零。"""
    check_time()
    if not isinstance(rotations, dict):
        raise QueryError("INVALID_RESULT", "须按骨名提供局部旋转")
    p = prepared.tip
    for name, basis, offset in checked(prepared.links):
        angles = _xyz_vector(rotations.get(name, _ZERO))
        if any(angles):
            p = _transform(_xyz(angles), p)
        p = _add(offset, _transform(basis, p))
    # 根位置沿静止基施加，不受本帧根旋转影响。
    root = prepared.links[-1][1]
    p = _add(p, _transform(root, _xyz_vector(location)))
    return _xyz_vector(_add(prepared.origin, _transform(prepared.axes, p, prepared.scale)))


def root_offset(prepared, delta):
    """将世界位置增量逆变换为根位置通道增量，不引入对象或骨架原点。"""
    check_time()
    local = _transform(_transpose(prepared.axes), _xyz_vector(delta), 1 / prepared.scale)
    return _xyz_vector(_transform(_transpose(prepared.links[-1][1]), local))


def map_offset(source_prepared, target_prepared, scale, delta):
    """沿两对象坐标轴换算世界位移，scale 只含骨架空间的长度比。"""
    check_time()
    if type(scale) not in (int, float) or not 0 < scale <= 1e100:
        raise QueryError("INVALID_TRANSFORM", "骨长比例须为正有限数")
    alignment = _relative(target_prepared.axes, source_prepared.axes)
    factor = scale * target_prepared.scale / source_prepared.scale
    return _xyz_vector(_transform(alignment, _xyz_vector(delta), factor))
