"""两节局部 Z 铰链的解析 IK。只求单时刻的角度，不改根运动与上级姿势。"""

from math import atan2, cos, dist, floor, hypot, pi, remainder, sin, sqrt, tau

from ._core import check_time, checked
from ._retarget_map import _cross, _dot, _vector
from ._retarget_motion import _sub, _transform
from ._support_fk import position
from ._transfer_math import _transpose, _xyz


_ZERO = (0., 0., 0.)
_EPS = 1e-6


def validate(chain):
    """只接受根以下两节、以下段骨尾为目标的共面链。连接标志由宿主层核对。"""
    check_time()
    if len(chain.links) < 3 or chain.tip[1] <= 1e-8:
        return dict(reason="IK_CHAIN", detail="TWO_LINK_TAIL")
    _, rest, (x, y, z) = chain.links[0]
    if y <= 1e-8 or hypot(x, z) > _EPS*y:
        return dict(reason="IK_CHAIN", detail="JOINT_OFFSET")
    if dist(rest[2], (0, 0, 1)) > _EPS:
        return dict(reason="IK_CHAIN", detail="HINGE_AXIS")
    return None


def _rest_angle(chain):
    # 静止下段朝向减去上段头到下段头的方向。局部 +Y 为角度零点。
    _, basis, (x, y, _) = chain.links[0]
    return atan2(-basis[0][1], basis[1][1]) - atan2(-x, y)


def branch(chain, lower_z):
    """返回弯曲角所在的半圈编号。伸直或完全折叠附近没有稳定分支。"""
    angle = _rest_angle(chain) + lower_z
    return None if abs(sin(angle)) <= _EPS else floor(angle / pi)


def _local(chain, location, rotations, goal):
    """逐层反解上段旋转前的目标。根位移沿静止基，须先于根姿势的逆旋转扣除。"""
    x, y, z = _transpose(chain.axes)
    inverse = [_cross(y, z), _cross(z, x), _cross(x, y)]
    p = _transform(inverse, _sub(goal, chain.origin), 1 / (chain.scale * _dot(x, inverse[0])))
    p = _sub(p, _transform(chain.links[-1][1], location))
    for name, basis, offset in checked(reversed(chain.links[1:])):
        p = _transform(_transpose(basis), _sub(p, offset))
        if name != chain.links[1][0]:
            p = _transform(_transpose(_xyz(rotations.get(name, _ZERO))), p)
    return p


def solve(chain, location, rotations, goal, max_angle):
    """以世界点为目标，返回最接近原角的 (上段 Z, 下段 Z) 弧度或阻止原因。"""
    issue = validate(chain)
    if issue:
        return None, issue
    if (not _vector(location, 3) or not _vector(goal, 3)
            or not _vector((max_angle,), 1) or max_angle <= 0):
        return None, dict(reason="IK_PRECISION", detail="INPUT")
    if not isinstance(rotations, dict) or any(
            not _vector(rotations.get(name, _ZERO), 3) for name, _, _ in checked(chain.links)):
        return None, dict(reason="IK_ROTATION")
    lower, upper = chain.links[0][0], chain.links[1][0]
    first, second = rotations.get(upper, _ZERO), rotations.get(lower, _ZERO)
    if first[0] or first[1] or second[0] or second[1]:
        return None, dict(reason="IK_ROTATION")
    side = branch(chain, second[2])
    if side is None:
        return None, dict(reason="IK_SINGULAR", detail="POSE")

    x, y, z = _local(chain, location, rotations, goal)
    dx, dy, dz = chain.links[0][2]
    a, b = hypot(dx, dy), chain.tip[1]
    if abs(z-dz) > _EPS*(a+b):
        return None, dict(reason="IK_PLANE", distance=abs(z-dz)*chain.scale)
    d = hypot(x, y)
    inner, outer = abs(a-b), a+b
    gap = max(inner-d, d-outer)
    if gap > outer*1e-14:
        return None, dict(reason="IK_UNREACHABLE", distance=gap*chain.scale)

    # 余弦定理的半角形式，在内外半径附近仍保留较小的距离差。
    bend = 2*atan2(sqrt(max(0., (outer-d)*(outer+d))), sqrt(max(0., (d-inner)*(d+inner))))
    if sin(bend) <= _EPS:
        return None, dict(reason="IK_SINGULAR", detail="GOAL")
    if side % 2:
        bend = -bend
    heading = atan2(-x, y) - atan2(b*sin(bend), a+b*cos(bend))
    u = first[2] + remainder(heading - atan2(-dx, dy) - first[2], tau)
    v = second[2] + remainder(bend - _rest_angle(chain) - second[2], tau)
    change = max(abs(u-first[2]), abs(v-second[2]))
    if change > max_angle or change >= pi-_EPS:
        return None, dict(reason="IK_ANGLE_LIMIT", angle=change)
    corrected = {**rotations, upper: (0, 0, u), lower: (0, 0, v)}
    error = dist(position(chain, location, corrected), goal)
    if branch(chain, v) != side or error > 2*_EPS*outer*chain.scale:
        return None, dict(reason="IK_PRECISION", error=error)
    return (u, v), None
