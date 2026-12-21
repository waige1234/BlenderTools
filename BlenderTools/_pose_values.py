"""局部姿势通道的绝对目标、存储精度及分量锁检查。仅读取 PoseBone。"""

from math import hypot
from struct import pack, unpack

from ._core import QueryError, checked
from ._plans import _validate_uid
from ._pose import _ROTATION
from ._queries import _invalid


_MAX_FLOAT = float.fromhex("0x1.fffffep127")
_UNIT_TOLERANCE = 1e-6
_EULER = {"XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX"}


def _vector(name, value):
    if value is None:
        return None
    lengths = (3, 4) if name == "rotation" else (3,)
    if type(value) not in (tuple, list) or len(value) not in lengths:
        _invalid(name, "旋转需要 3 或 4 项" if name == "rotation" else "需要 XYZ 三项")
    result = []
    for x in checked(value):
        if type(x) not in (int, float) or not -_MAX_FLOAT <= x <= _MAX_FLOAT:
            _invalid(name, "各项须为单精度范围内的有限数")
        stored = unpack("!f", pack("!f", x))[0]
        if x and stored == 0:
            _invalid(name, "非零分量转换为单精度后不能为零")
        if name == "scale" and stored <= 0:
            _invalid(name, "目标缩放各项必须为正")
        result.append(stored or 0.0)
    return result


def validate(uid, bone, location, rotation, scale, limit):
    """只校验调用参数。旋转的长度和单位要求取决于目标骨当前的模式。"""
    _validate_uid("uid", uid)
    if type(bone) is not str or not bone.strip() or "\0" in bone:
        _invalid("bone", "须指定非空的精确骨名")
    try:
        bone.encode("utf-8")
    except UnicodeEncodeError:
        _invalid("bone", "骨名须可编码为 UTF-8")
    if location is None and rotation is None and scale is None:
        _invalid("location", "location、rotation、scale 至少指定一个")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 到 100 的整数")
    return dict(action="POSE_EDIT", uid=uid, bone=bone, limit=limit,
                location=_vector("location", location), rotation=_vector("rotation", rotation),
                scale=_vector("scale", scale))


def _rotation_property(mode, target):
    if mode not in _EULER and mode not in _ROTATION:
        raise QueryError("INVALID_RESULT", "无法识别当前姿势旋转模式", mode=mode)
    if target is not None:
        if mode in _EULER:
            if len(target) != 3:
                _invalid("rotation", "当前欧拉模式需要 XYZ 三个弧度值")
        else:
            if len(target) != 4:
                _invalid("rotation", "当前四元数或轴角模式需要四项")
            unit = target if mode == "QUATERNION" else target[1:]
            if abs(hypot(*unit) - 1) > _UNIT_TOLERANCE:
                _invalid("rotation", "四元数 WXYZ 或轴角中的 XYZ 轴须为单位向量，长度容差 1e-6")
    return _ROTATION.get(mode, "rotation_euler")


def propose(spec, p):
    """按位置、旋转、缩放顺序列出实际变化。任一冲突阻止整次操作。"""
    mode = p.rotation_mode
    rotation = _rotation_property(mode, spec["rotation"])
    props = {"location": "location", "rotation": rotation, "scale": "scale"}
    locks = dict(location=list(p.lock_location), rotation=list(p.lock_rotation), scale=list(p.lock_scale),
                 rotation_w=p.lock_rotation_w, rotations_4d=p.lock_rotations_4d,
                 ik=[p.lock_ik_x, p.lock_ik_y, p.lock_ik_z])
    connected = p.bone.use_connect
    channels, read_only = {}, {}
    changes, conflicts = [], []
    for channel, prop in checked(props.items()):
        current = list(getattr(p, prop))
        size = 4 if channel == "rotation" and mode in _ROTATION else 3
        if len(current) != size or any(not -_MAX_FLOAT <= x <= _MAX_FLOAT for x in current):
            raise QueryError("INVALID_RESULT", "当前姿势通道的长度或数值异常", property=prop)
        channels[channel] = current
        read_only[channel] = p.is_property_readonly(prop)
        target = spec[channel]
        if target is None or current == target:
            continue
        changed = [i for i in range(size) if current[i] != target[i]]
        mask = locks[channel]
        if size == 4:
            mask = [locks["rotation_w"], *mask]
            # 未启用四维分量锁时，不能把旋转轴的锁直接映射到四元数或轴角分量。
            if not locks["rotations_4d"] and any(mask):
                mask = [True] * 4
        locked = [i for i in changed if mask[i]]
        if locked:
            conflicts.append(dict(property=prop, indices=locked, reason="LOCKED_" + channel.upper()))
        if connected and channel == "location":
            conflicts.append(dict(property=prop, indices=changed, reason="CONNECTED_LOCATION"))
        if read_only[channel]:
            conflicts.append(dict(property=prop, indices=changed, reason="READ_ONLY_CHANNEL"))
        changes.append(dict(property=prop, before=current, after=list(target)))

    blockers = list(dict.fromkeys(c["reason"] for c in conflicts))
    details = dict(channels=channels, rotation_mode=mode, rotation_property=rotation,
                   locks=locks, connected=connected, read_only=read_only, conflicts=conflicts,
                   changes=changes, changed_count=len(changes))
    return details, blockers, changes
