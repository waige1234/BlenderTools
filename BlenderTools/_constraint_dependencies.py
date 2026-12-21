"""双骨架姿势约束的写入前置条件。依赖按完整栈和整个文件的直接引用核准。"""

from hashlib import sha256

from . import _pose_dependencies as pose
from ._constraints import _row
from ._core import checked
from ._data_edit import owners
from ._plans import _identity, digest
from ._pose_state import _rig_state
from ._queries import _invalid, _ordered, _page
from ._rig import matrix, pose_bone, resolve_armature, rig_info, rig_options


TARGET_SPACES = ("WORLD", "POSE", "LOCAL", "LOCAL_WITH_PARENT")
EDITABLE_TYPES = ("COPY_ROTATION", "COPY_LOCATION", "COPY_SCALE")
_PROPERTIES = ("index", "name", "type", "target", "subtarget", "owner_space", "target_space",
               "influence", "mute", "enabled", "is_valid")
DEPENDENCY_DEFAULT_FIELDS = (*_PROPERTIES, "blockers")
DEPENDENCY_FIELDS = (*DEPENDENCY_DEFAULT_FIELDS, "read_only", "target_dependency_id")


def _is_current(row, obj, bone, rig):
    """只豁免本骨的受支持约束。对外部引用还须逐条核实读取的目标。"""
    details = row["details"]
    if row["owner"]["uid"] != obj.session_uid or row["bone"] != bone or details["type"] not in EDITABLE_TYPES:
        return False
    target = details["target"]
    return rig == obj or (target is not None and target["uid"] == rig.session_uid)


def _dependencies(bpy, obj, bone, rig, channel):
    # 逐项核准豁免范围，并与 pose_dependencies 使用相同的未裁剪行及层级指纹。
    if channel is None:
        # 空骨架没有姿势通道，仍需核准对象和数据的动画。
        parents, relations, paths = {}, {}, {}
    else:
        parents, _, _, relations, paths = pose._hierarchy(rig, channel)
    signature = sha256(digest((rig.session_uid, rig.data.session_uid, channel, list(parents.items()))).encode())
    code = "POSE_CONSTRAINT" if rig == obj else "EXTERNAL_CONSTRAINT"
    prefix = "" if rig == obj else "TARGET_"
    reasons = {}
    for row in checked(pose._rows(bpy, rig, paths, relations)):
        signature.update(digest(row).encode())
        if row["blocker"] == code and _is_current(row, obj, bone, rig):
            continue
        reasons[prefix + row["blocker"]] = None
    return signature.hexdigest(), list(reasons)


def _read_only(rig):
    return any(x.library or x.override_library or not x.is_editable for x in (rig, rig.data))


def _parents(rig):
    seen = {rig.session_uid}
    parent = rig.parent
    while parent is not None:
        yield parent
        if parent.session_uid in seen:
            break
        seen.add(parent.session_uid)
        parent = parent.parent


def _cycle(target, obj):
    seen = {obj.session_uid, target.session_uid}
    for parent in checked(_parents(target)):
        if parent.session_uid in seen:
            return True
        seen.add(parent.session_uid)
    channels = target.pose.bones if target.pose else ()
    return (any(pose._references(c, obj) for c in checked(target.constraints))
            or any(pose._references(c, obj) for p in checked(channels) for c in checked(p.constraints)))


def _target(bpy, layer, obj, bone, target):
    reasons = []
    if target == obj or target.data == obj.data:
        reasons.append("SELF_TARGET")
    if not any(o == target for o in checked(layer.objects)):
        reasons.append("TARGET_OUTSIDE_LAYER")
    elif not target.visible_get(view_layer=layer):
        reasons.append("TARGET_NOT_VISIBLE")
    if _read_only(target):
        reasons.append("TARGET_READ_ONLY")
    if (target.is_evaluated or target.data.is_evaluated or target.mode not in ("OBJECT", "POSE")
            or target.data.is_editmode or target.data.pose_position != "POSE"):
        reasons.append("TARGET_ARMATURE_STATE")
    signature = None
    # 只需一次整骨架扫描，逐行的精确子目标另行检查。缺骨时也不漏掉其它骨上的依赖。
    if target != obj:
        if _cycle(target, obj):
            reasons.append("TARGET_CYCLE")
        name = target.pose.bones[0].name if target.pose and target.pose.bones else None
        signature, blockers = _dependencies(bpy, obj, bone, target, name)
        reasons.extend(blockers)
    return signature, reasons


def _inspect(index, c, bpy, layer, obj, bone, targets):
    row = _row(index, c, None, _PROPERTIES, 0)
    reasons = []
    if c.type not in EDITABLE_TYPES:
        reasons.append("UNSUPPORTED_CONSTRAINT")
    if c.type == "COPY_LOCATION" and c.use_bbone_shape and c.head_tail != 0:
        reasons.append("BBONE_TARGET")
    if not c.is_valid:
        reasons.append("INVALID_CONSTRAINT")
    if c.mute:
        reasons.append("MUTED_CONSTRAINT")
    if not c.enabled:
        reasons.append("DISABLED_CONSTRAINT")
    read_only = [key for key in ("influence", "target_space") if c.is_property_readonly(key)]
    if read_only or c.is_override_data:
        reasons.append("READ_ONLY_CONSTRAINT")
    if c.owner_space not in TARGET_SPACES or c.target_space not in TARGET_SPACES or c.space_object:
        reasons.append("UNSUPPORTED_SPACE")
    target = getattr(c, "target", None)
    signature = None
    if target is None or target.is_missing:
        reasons.append("MISSING_TARGET")
    elif target.type != "ARMATURE":
        reasons.append("NOT_ARMATURE_TARGET")
    elif target.data is None or target.data.is_missing:
        reasons.append("MISSING_TARGET")
    else:
        if target.session_uid not in targets:
            targets[target.session_uid] = _target(bpy, layer, obj, bone, target)
        signature, blockers = targets[target.session_uid]
        reasons.extend(blockers)
        sub = row["subtarget"]
        p = target.pose.bones.get(sub) if sub and target.pose else None
        if p is None or p.name != sub:
            reasons.append("MISSING_SUBTARGET")
    return dict(row, blockers=reasons, read_only=read_only, target_dependency_id=signature)


def _scan(bpy, layer, obj, bone, offset, limit, fields):
    channel = pose_bone(obj, bone)
    owner_id, reasons = _dependencies(bpy, obj, bone, obj, bone)
    if _read_only(obj):
        reasons.append("READ_ONLY")
    if obj.data.pose_position != "POSE":
        reasons.append("ARMATURE_STATE")
    if not any(o == obj for o in checked(layer.objects)) or not obj.visible_get(view_layer=layer):
        reasons.append("ARMATURE_NOT_VISIBLE")
    if not channel.constraints:
        reasons.append("EMPTY_STACK")
    targets = {}
    rows = [_inspect(i, c, bpy, layer, obj, bone, targets) for i, c in enumerate(checked(channel.constraints))]
    blockers = dict.fromkeys(reasons)
    for row in checked(rows):
        blockers.update(dict.fromkeys(row["blockers"]))
    return dict(
        blockers=list(blockers), owner_blockers=reasons, owner_dependency_id=owner_id,
        target_total=len(targets), dependency_id=digest((owner_id, reasons, rows)),
        **_page(rows, offset, limit, lambda row: {key: row[key] for key in fields}),
    )


def inspect_dependencies(bpy, layer, obj, bone, limit):
    """编辑预检与公开查询共用。证据只取首屏，保护范围不随 limit 缩小。"""
    return _scan(bpy, layer, obj, bone, 0, limit, DEPENDENCY_DEFAULT_FIELDS)


def _transform_state(obj):
    return (_identity(obj), obj.parent_type, obj.parent_bone, matrix(obj.matrix_parent_inverse),
            matrix(obj.matrix_basis), matrix(obj.matrix_world))


def target_state_id(bpy, layer, obj, bone):
    """只用于无阻止项的栈。按目标去重，不含所有者栈的顺序、影响值或空间。"""
    stack = pose_bone(obj, bone).constraints
    states = []
    for rig in _ordered(c.target for c in checked(stack)):
        data = rig.data
        states.append((_transform_state(rig), [_transform_state(p) for p in checked(_parents(rig))],
                       _identity(data), rig.users, data.users, owners(bpy, data), rig.mode,
                       data.pose_position, rig.visible_get(view_layer=layer), _rig_state(rig, None, None)))
    return digest(states)


def constraint_dependencies(*, name=None, uid=None, bone, offset=0, limit=10, fields=None):
    """按骨名检查原始约束栈的可编辑条件。对象或姿势模式。只读，不运行依赖图或表达式。

    仅支持复制旋转、位置和缩放，须直接指向另一可见骨架的现有姿势骨，双方须使用不同的
    骨架数据。空间限 WORLD、POSE、LOCAL、LOCAL_WITH_PARENT。静音、无效和禁用项也保护。
    owner_blockers 列出所属骨架的整体冲突。items 包含各约束和目标骨架的冲突，目标依赖
    码以 TARGET_ 开头。blockers 汇总所有阻止项。target_total 按目标骨架对象去重。
    offset、limit、fields 只影响 items。仅追踪直接引用。完整写入资格另看编辑预检。
    """
    if bone is None or (type(bone) is str and "\0" in bone):
        _invalid("bone", "须提供精确骨名")
    keys = rig_options("constraint_dependencies", name, uid, offset, limit, fields, bone)

    def read():
        bpy, scene, layer, obj = resolve_armature(name, uid)
        return {**rig_info(bpy, scene, obj, limit), "source": "ORIGINAL", "bone": bone,
                **_scan(bpy, layer, obj, bone, offset, limit, keys)}

    return read
