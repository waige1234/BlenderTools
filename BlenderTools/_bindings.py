"""原始网格与骨架修改器的对应关系。父级关系单列，不假定已经产生形变。"""

from ._core import QueryError, checked
from ._data_edit import owners
from ._queries import _context, _host, _identity, _mesh_options, _page, _ref, _target, _uid


BINDING_DEFAULT_FIELDS = (
    "index", "name", "object", "data_uid", "mode", "pose_position", "available", "status",
    "bone_total", "deform_total", "show_viewport", "show_render", "use_vertex_groups",
    "use_bone_envelopes", "vertex_group", "invert_vertex_group", "use_multi_modifier",
    "use_deform_preserve_volume",
)
BINDING_FIELDS = BINDING_DEFAULT_FIELDS + ("persistent_uid", "mask_exists")


def resolve_mesh(name, uid):
    bpy, scene, layer = _host()
    obj = _target(scene, layer, name, uid)
    mesh = obj.data
    if obj.is_evaluated or mesh.is_evaluated:
        raise QueryError("EVALUATED", "须从原始网格对象定位绑定")
    if (bpy.context.mode not in ("OBJECT", "POSE", "PAINT_WEIGHT")
            or obj.mode not in ("OBJECT", "WEIGHT_PAINT") or mesh.is_editmode):
        raise QueryError("WRONG_MODE", "检查绑定需要对象、姿势或权重绘制上下文中的原始网格",
                         context_mode=bpy.context.mode, object_mode=obj.mode)
    if any(o.use_dynamic_topology_sculpting for o in checked(bpy.data.objects) if o.data == mesh):
        raise QueryError("DYNTOPO", "共享网格存在动态拓扑使用者，无法核实原始顶点权重")
    return bpy, scene, layer, obj


def binding_info(bpy, scene, obj, limit):
    mesh, parent = obj.data, obj.parent
    ids = owners(bpy, mesh)
    keys = mesh.shape_keys
    return {
        **_identity(obj), **_context(scene, obj, "ORIGINAL"),
        "users": mesh.users, "shared": len(ids) > 1, "owner_total": len(ids),
        "owner_uids": ids[:limit], "owners_truncated": len(ids) > limit,
        "parent": _ref(parent), "parent_object_type": parent.type if parent else None,
        "parent_type": obj.parent_type if parent else None,
        "parent_bone": obj.parent_bone if parent and obj.parent_type == "BONE" else None,
        "vertex_groups": len(obj.vertex_groups),
        "locked_groups": sum(g.lock_weight for g in checked(obj.vertex_groups)),
        "shape_keys": len(keys.key_blocks) if keys else 0,
    }


def armature_modifiers(obj):
    return [(i, mod) for i, mod in enumerate(checked(obj.modifiers)) if mod.type == "ARMATURE"]


def target_status(rig):
    if rig is None:
        return "NO_TARGET"
    if rig.type != "ARMATURE" or rig.data is None:
        return "INVALID_TARGET"
    if rig.is_evaluated or rig.data.is_evaluated:
        return "EVALUATED"
    if rig.mode == "EDIT" or rig.data.is_editmode:
        return "EDIT_ARMATURE"
    return "OK"


def _row(obj, index, mod, keys):
    rig = mod.object
    status = target_status(rig)
    data = rig.data if status == "OK" else None
    row = {}
    for key in keys:
        if key == "index":
            row[key] = index
        elif key == "object":
            row[key] = _ref(rig)
        elif key == "data_uid":
            row[key] = _uid(rig.data) if rig else None
        elif key == "mode":
            row[key] = rig.mode if rig else None
        elif key == "pose_position":
            row[key] = data.pose_position if data else None
        elif key == "available":
            row[key] = data is not None
        elif key == "status":
            row[key] = status
        elif key == "bone_total":
            row[key] = len(data.bones) if data else None
        elif key == "deform_total":
            row[key] = sum(b.use_deform for b in checked(data.bones)) if data else None
        elif key == "mask_exists":
            row[key] = obj.vertex_groups.get(mod.vertex_group) is not None if mod.vertex_group else None
        else:
            row[key] = getattr(mod, key)
    return row


def bindings(*, name=None, uid=None, offset=0, limit=10, fields=None):
    """分页检查原始网格的骨架修改器。省略目标时使用活动网格。父级和修改器分别报告。

    fields 筛选行。total 包含禁用或无目标的骨架修改器，index 为完整栈内的零基序号。
    object 为目标骨架对象引用，data_uid 为目标数据块 UID。available 仅表示能读静止骨，
    实际参与形变还取决于开关、姿势、权重及求值。mask_exists 在未指定遮罩组时为空。
    owner_total 按全文件网格使用对象计，locked_groups 包括全部锁定组，shape_keys 含基形。
    """
    keys = _mesh_options("bindings", name, uid, "ORIGINAL", limit, fields, offset)

    def read():
        bpy, scene, _, obj = resolve_mesh(name, uid)
        page = _page(armature_modifiers(obj), offset, limit, lambda pair: _row(obj, *pair, keys))
        return {**binding_info(bpy, scene, obj, limit), **page}

    return read
