"""按对象读取修改器栈。仅访问明确列出的属性，不触发网格求值。"""

from ._core import checked
from ._sculpt_state import MULTIRES_SETTINGS
from ._queries import _host, _identity, _mesh_options, _page, _ref, _target


MODIFIER_DEFAULT_FIELDS = (
    "index", "name", "type", "persistent_uid", "show_viewport", "show_render",
    "show_in_editmode", "use_pin_to_last", "settings",
)
MODIFIER_FIELDS = MODIFIER_DEFAULT_FIELDS + (
    "show_on_cage", "is_override_data", "is_active", "show_expanded",
)

# 原样报告配置，包括当前未启用的选项。对象引用只保留身份，避免递归读取。
_SETTINGS = {
    "ARMATURE": (
        "object", "use_vertex_groups", "use_bone_envelopes", "use_deform_preserve_volume",
        "use_multi_modifier", "vertex_group", "invert_vertex_group",
    ),
    "MULTIRES": MULTIRES_SETTINGS,
    "ARRAY": (
        "fit_type", "count", "fit_length", "curve", "use_relative_offset",
        "relative_offset_displace", "use_constant_offset", "constant_offset_displace",
        "use_object_offset", "offset_object", "use_merge_vertices", "merge_threshold",
        "use_merge_vertices_cap", "start_cap", "end_cap", "offset_u", "offset_v",
    ),
    "BOOLEAN": (
        "operand_type", "operation", "solver", "object", "collection", "material_mode",
        "double_threshold", "use_self", "use_hole_tolerant",
    ),
    "BEVEL": (
        "affect", "offset_type", "width", "width_pct", "segments", "profile_type",
        "profile", "limit_method", "angle_limit", "edge_weight", "vertex_group", "invert_vertex_group",
        "use_clamp_overlap", "harden_normals", "material", "mark_seam", "mark_sharp",
    ),
    "SOLIDIFY": (
        "solidify_mode", "thickness", "offset", "use_rim", "use_rim_only", "use_even_offset",
        "use_flip_normals", "vertex_group", "invert_vertex_group", "thickness_vertex_group",
        "material_offset", "material_offset_rim", "nonmanifold_thickness_mode",
        "nonmanifold_boundary_mode",
    ),
    "MIRROR": (
        "use_axis", "use_bisect_axis", "use_bisect_flip_axis", "bisect_threshold",
        "mirror_object", "use_clip", "use_mirror_merge", "merge_threshold",
        "use_mirror_vertex_groups", "use_mirror_u", "use_mirror_v",
    ),
    "SUBSURF": (
        "subdivision_type", "levels", "render_levels", "quality", "uv_smooth",
        "boundary_smooth", "use_creases", "use_limit_surface", "use_custom_normals",
        "show_only_control_edges", "use_adaptive_subdivision",
    ),
}
_REFERENCES = {"curve", "offset_object", "start_cap", "end_cap", "object", "collection", "mirror_object"}
_VECTORS = {
    "relative_offset_displace", "constant_offset_displace", "use_axis",
    "use_bisect_axis", "use_bisect_flip_axis",
}


def _settings(modifier):
    names = _SETTINGS.get(modifier.type)
    if names is None:
        return None
    result = {}
    for key in names:
        value = getattr(modifier, key)
        if key in _REFERENCES:
            value = _ref(value)
        elif key in _VECTORS:
            value = list(value)
        result[key] = value
    return result


def _row(index, modifier, keys):
    result = {}
    for key in keys:
        if key == "index":
            result[key] = index
        elif key == "settings":
            result[key] = _settings(modifier)
        else:
            result[key] = getattr(modifier, key)
    return result


def modifiers(*, name=None, uid=None, offset=0, limit=20, fields=None):
    """按栈顺序分页读取当前场景网格对象的修改器。省略目标时读取活动对象。

    fields 只筛选 items。index 与 active_index 从零开始，无活动项时后者为空。
    settings 列出 ARRAY、BOOLEAN、BEVEL、SOLIDIFY、MIRROR、SUBSURF、MULTIRES 和 ARMATURE 的常用配置，
    含未启用选项，其余类型为空。owner_total 按全文件网格使用对象计，shape_keys 含基形。
    编辑模式也读取对象的原始栈，不切换模式。开关值不代表修改器已实际参与求值。
    """
    keys = _mesh_options("modifiers", name, uid, "ORIGINAL", limit, fields, offset)

    def read():
        bpy, scene, layer = _host()
        obj = _target(scene, layer, name, uid)
        data = obj.data
        owners = sum(1 for other in checked(bpy.data.objects) if other.data == data)
        active = obj.modifiers.active
        active_index = None
        stack = []
        for i, modifier in enumerate(checked(obj.modifiers)):
            if modifier == active:
                active_index = i
            stack.append((i, modifier))
        page = _page(stack, offset, limit, lambda pair: _row(*pair, keys))
        shape_keys = data.shape_keys
        return {
            **_identity(obj), "mode": obj.mode, "active_index": active_index,
            "shared": owners > 1, "users": data.users, "owner_total": owners,
            "shape_keys": len(shape_keys.key_blocks) if shape_keys is not None else 0,
            "vertex_groups": len(obj.vertex_groups), **page,
        }

    return read
