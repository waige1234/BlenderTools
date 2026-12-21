"""对照原始约束栈、外部源骨和约束后的五空间姿势及蒙皮。"""

from math import atan2, dist, hypot

from ._constraint_dependencies import inspect_dependencies, target_state_id
from ._constraints import CONSTRAINT_DEFAULT_FIELDS, _row, _settings
from ._core import QueryError, checked
from ._plans import digest
from ._pose import _transform
from ._pose_state import _rig_state, measure, rig_context, rig_scope
from ._rig import evaluated_armature, matrix, pose_bone, resolve_armature


_FIELDS = ("name", "type", "target", "subtarget", "owner_space", "target_space", "influence",
           "mute", "enabled", "is_valid", "settings", "space_object", "space_subtarget", "active")
_VARIABLES = ("influence", "target_space")


def _stack_state(stack, name):
    """只有选中项的影响值、目标空间及顺序可变。其余参数和各项身份单独核准。"""
    fixed, order = {}, []
    for i, c in enumerate(checked(stack)):
        row = _row(i, c, None, _FIELDS, 1)
        order.append(c.name)
        if c.name == name:
            for prop in _VARIABLES:
                del row[prop]
        fixed[c.name] = (c.as_pointer(), row)
    selected = stack[name]
    return digest(fixed), dict(order=order, influence=selected.influence, target_space=selected.target_space)


def _propose(spec, stack):
    name = spec["constraint"]
    index = stack.find(name)
    if index < 0:
        raise QueryError("CONSTRAINT_NOT_FOUND", "目标骨没有该名称的约束", constraint=name)
    if spec["to_index"] is not None and spec["to_index"] >= len(stack):
        raise QueryError("INDEX_OUT_OF_RANGE", "目标序号超出约束栈", total=len(stack))
    c = stack[index]
    changes = []
    for key, prop in (("influence", "influence"), ("target_space", "target_space"), ("to_index", "index")):
        value = spec[key]
        old = index if prop == "index" else getattr(c, prop)
        if value is not None and value != old:
            changes.append(dict(constraint=name, property=prop, before=old, after=value))
    return dict(constraint=name, constraint_type=c.type, from_index=index,
                to_index=index if spec["to_index"] is None else spec["to_index"],
                changes=changes, changed_count=len(changes))


def capture(spec):
    bpy, scene, layer, obj = resolve_armature(None, spec["uid"])
    p = pose_bone(obj, spec["bone"])
    details = _propose(spec, p.constraints)
    deps = inspect_dependencies(bpy, layer, obj, p.name, spec["limit"])
    plan, state = rig_scope(bpy, scene, layer, obj, spec, list(deps["blockers"]))
    plan.update(details, dependencies=deps)
    if plan["blockers"]:
        return plan, None, None, state
    fixed, values = _stack_state(p.constraints, spec["constraint"])
    # 栈调整不改输入通道，连目标骨的局部值也要纳入保护。
    guard = rig_context(scene, state, _rig_state(obj, None, None), fixed,
                        target_state_id(bpy, layer, obj, p.name))
    return plan, guard, values, state


def _simple(c):
    if not (c.use_x and c.use_y and c.use_z):
        return False
    if c.type == "COPY_SCALE":
        return c.power == 1 and not (c.use_offset or c.use_add or c.use_make_uniform)
    if c.invert_x or c.invert_y or c.invert_z:
        return False
    if c.type == "COPY_LOCATION":
        return c.head_tail == 0 and not c.use_offset
    return c.mix_mode == "REPLACE"


def _gap(c, owner, target):
    """最终整栈结果与本项完整复制目标的差距，不把部分影响当作求解失败。"""
    if not _simple(c):
        return None
    if c.type == "COPY_LOCATION":
        return dict(quantity="LOCATION", unit="BU", value=dist(owner.translation, target.translation))
    for transform in (owner, target):
        basis = transform.to_3x3()
        if basis.determinant() <= 0 or not basis.is_orthogonal_axis_vectors:
            return None
    if c.type == "COPY_SCALE":
        return dict(quantity="SCALE", unit="FACTOR", value=dist(owner.to_scale(), target.to_scale()))
    q = owner.to_quaternion().rotation_difference(target.to_quaternion())
    return dict(quantity="ROTATION", unit="RAD", value=2 * atan2(hypot(q.x, q.y, q.z), abs(q.w)))


def _check_pair(c, current):
    props = ("name", "type", "influence", "target_space", "owner_space", "subtarget", "mute", "enabled")
    if (not current.is_valid or current.target is None or current.target.original != c.target
            or any(getattr(c, prop) != getattr(current, prop) for prop in props)
            or _settings(c, 1) != _settings(current, 1)):
        raise QueryError("EVALUATION_MISMATCH", "约束求值栈与原始目标或配置不符", constraint=c.name)


def effects(spec, state):
    bpy, layer, obj, _ = state
    result = measure(spec, state)
    owner = evaluated_armature(bpy, layer, obj)
    p = pose_bone(obj, spec["bone"])
    final = pose_bone(owner, spec["bone"])
    stack = p.constraints
    if len(stack) != len(final.constraints):
        raise QueryError("EVALUATION_MISMATCH", "求值约束数量不符")
    rows, sources, rigs = [], {}, {}
    limit = spec["limit"]
    for i, c in enumerate(checked(stack)):
        _check_pair(c, final.constraints[i])
        if c.target.session_uid not in rigs:
            rigs[c.target.session_uid] = evaluated_armature(bpy, layer, c.target)
        source = rigs[c.target.session_uid]
        target = pose_bone(source, c.subtarget)
        sources[c.name] = (matrix(source.matrix_world), matrix(target.matrix), matrix(target.matrix_basis))
        if i >= limit and c.name != spec["constraint"]:
            continue
        row = _row(i, c, final.constraints, CONSTRAINT_DEFAULT_FIELDS, limit)
        if i < limit:
            rows.append(row)
        if c.name == spec["constraint"]:
            owner_matrix = _transform(owner, final, c.owner_space)
            target_matrix = _transform(source, target, c.target_space)
            result.update(selected=row, owner_matrix=matrix(owner_matrix), target_matrix=matrix(target_matrix),
                          target_gap=_gap(c, owner_matrix, target_matrix))
    result.update(stack=rows, stack_total=len(stack), stack_truncated=len(stack) > len(rows),
                  target_pose_id=digest(sources))
    return result
