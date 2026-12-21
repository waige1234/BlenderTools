"""骨架查询共同的身份、模式和求值边界。入口不创建骨架或姿势通道。"""

from ._core import QueryError, checked
from ._queries import _host, _identity, _invalid, _options, _ref, _target, _text


def vector(value):
    return list(value)


def matrix(value):
    return [vector(row) for row in value]


def rig_options(tool, name, uid, offset, limit, fields, bone=None):
    _text("name", name)
    _text("bone", bone)
    if uid is not None and (type(uid) is not int or uid <= 0):
        _invalid("uid", "uid 须为正整数")
    return _options(tool, limit, fields, offset)


def resolve_armature(name, uid, *, edit=False):
    bpy, scene, layer = _host()
    obj = _target(scene, layer, name, uid, expected="ARMATURE")
    if obj.is_evaluated or obj.data.is_evaluated:
        raise QueryError("EVALUATED", "须从原始骨架对象定位")
    if edit:
        valid = bpy.context.mode == "EDIT_ARMATURE" and obj.mode == "EDIT" and obj.data.is_editmode
    else:
        valid = (bpy.context.mode in ("OBJECT", "POSE") and obj.mode in ("OBJECT", "POSE")
                 and not obj.data.is_editmode)
    if not valid:
        raise QueryError("WRONG_MODE", "目标须在骨架编辑模式" if edit else "需要对象或姿势模式",
                         context_mode=bpy.context.mode, object_mode=obj.mode)
    return bpy, scene, layer, obj


def rig_info(bpy, scene, obj, limit):
    ids = sorted(o.session_uid for o in checked(bpy.data.objects) if o.data == obj.data)
    return dict(_identity(obj), mode=obj.mode, pose_position=obj.data.pose_position,
                users=obj.data.users, owner_total=len(ids), owner_uids=ids[:limit],
                owners_truncated=len(ids) > limit, shared=len(ids) > 1, object_parent=_ref(obj.parent),
                frame=scene.frame_current, subframe=scene.frame_subframe,
                units=scene.unit_settings.system, scale=scene.unit_settings.scale_length)


def evaluated_armature(bpy, layer, obj):
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "当前视图层不含骨架，无法核准求值")
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(graph)
    if (not evaluated.is_evaluated or evaluated.original != obj or evaluated.type != "ARMATURE"
            or evaluated.data is None or evaluated.data.original != obj.data):
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准依赖图中的骨架身份")
    return evaluated


def pose_bone(obj, bone):
    channel = obj.pose.bones.get(bone) if obj.pose is not None else None
    if channel is None:
        raise QueryError("BONE_NOT_FOUND", "找不到指定的姿势骨骼", bone=bone)
    return channel
