"""检查骨架对象或单根姿势骨骼的约束，分别读取原始栈与求值状态。"""

from itertools import islice

from ._core import QueryError, checked
from ._queries import _page, _ref
from ._rig import evaluated_armature, pose_bone, resolve_armature, rig_info, rig_options


_STATE = ("influence", "mute", "enabled", "is_valid", "error_location", "error_rotation")
CONSTRAINT_DEFAULT_FIELDS = (
    "index", "name", "type", "target", "subtarget", "owner_space", "target_space",
    *_STATE, "settings", "evaluated",
)
CONSTRAINT_FIELDS = CONSTRAINT_DEFAULT_FIELDS + (
    "active", "is_override_data", "space_object", "space_subtarget",
)

_AXES = ("use_x", "use_y", "use_z")
_INVERT = ("invert_x", "invert_y", "invert_z")
_BOUNDS = ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z", "use_transform_limit")
_LIMITS = ("use_min_x", "use_min_y", "use_min_z", "use_max_x", "use_max_y", "use_max_z")
_SETTINGS = {
    "COPY_LOCATION": (*_AXES, *_INVERT, "head_tail", "use_bbone_shape", "use_offset"),
    "COPY_ROTATION": (*_AXES, *_INVERT, "euler_order", "mix_mode"),
    "COPY_SCALE": (*_AXES, "use_add", "use_offset", "use_make_uniform", "power"),
    "COPY_TRANSFORMS": ("head_tail", "use_bbone_shape", "mix_mode", "remove_target_shear"),
    "LIMIT_LOCATION": (*_BOUNDS, *_LIMITS),
    "LIMIT_ROTATION": (*_BOUNDS, "use_limit_x", "use_limit_y", "use_limit_z",
                       "euler_order", "use_legacy_behavior"),
    "LIMIT_SCALE": (*_BOUNDS, *_LIMITS),
    "IK": (
        "ik_type", "chain_count", "iterations", "use_tail", "use_stretch", "use_location",
        "use_rotation", "weight", "orient_weight", "reference_axis", "distance", "limit_mode",
        "lock_location_x", "lock_location_y", "lock_location_z", "lock_rotation_x",
        "lock_rotation_y", "lock_rotation_z", "pole_angle", "pole_subtarget",
    ),
    "ARMATURE": ("use_bone_envelopes", "use_current_location", "use_deform_preserve_volume"),
}


def _settings(constraint, limit):
    names = _SETTINGS.get(constraint.type)
    if names is None:
        return None
    result = {key: getattr(constraint, key) for key in names}
    if constraint.type == "IK":
        result["pole_target"] = _ref(constraint.pole_target)
    elif constraint.type == "ARMATURE":
        targets = constraint.targets
        result.update(target_total=len(targets), targets_truncated=len(targets) > limit,
                      targets=[{"target": _ref(t.target), "subtarget": t.subtarget, "weight": t.weight}
                               for t in islice(checked(targets), limit)])
    return result


def _row(index, original, evaluated, keys, limit):
    result = {}
    for key in keys:
        if key == "index":
            result[key] = index
        elif key in ("target", "space_object"):
            result[key] = _ref(getattr(original, key, None))
        elif key == "subtarget":
            result[key] = getattr(original, key, None)
        elif key == "settings":
            result[key] = _settings(original, limit)
        elif key == "evaluated":
            current = evaluated[index]
            if (current.name, current.type) != (original.name, original.type):
                raise QueryError("EVALUATION_MISMATCH", "约束名称或类型与求值栈不一致", index=index)
            result[key] = {field: getattr(current, field) for field in _STATE}
        else:
            result[key] = getattr(original, key)
    return result


def _stack(obj, bone):
    return obj.constraints if bone is None else pose_bone(obj, bone).constraints


def constraints(*, name=None, uid=None, bone=None, offset=0, limit=10, fields=None):
    """按顺序检查骨架对象约束。指定 bone 精确名称时只读该姿势骨骼的约束。

    对象或姿势模式。fields 筛选 items，index 从零开始。各行取原始约束，evaluated
    另列依赖图上的影响、开关、有效性及宿主残差。省略该字段可跳过求值。位置误差按
    BU，旋转误差按弧度。残差为零不能证明已达到目标，需另查最终姿势。
    settings 支持复制、位置旋转缩放限制、IK 和 ARMATURE。多目标取前 limit 项。
    """
    keys = rig_options("constraints", name, uid, offset, limit, fields, bone)

    def read():
        bpy, scene, layer, obj = resolve_armature(name, uid)
        stack = _stack(obj, bone)
        evaluated = None
        if "evaluated" in keys and offset < len(stack):
            current = evaluated_armature(bpy, layer, obj)
            stack = _stack(obj, bone)
            evaluated = _stack(current, bone)
            if len(stack) != len(evaluated):
                raise QueryError("EVALUATION_MISMATCH", "约束数量与求值栈不一致",
                                 original=len(stack), evaluated=len(evaluated))
        page = _page(range(len(stack)), offset, limit,
                     lambda i: _row(i, stack[i], evaluated, keys, limit))
        return {**rig_info(bpy, scene, obj, limit), "source": "ORIGINAL", "bone": bone,
                "owner": "OBJECT" if bone is None else "POSE_BONE", **page}

    return read
