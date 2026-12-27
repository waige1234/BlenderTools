"""局部材质编辑的只读保护范围。回执和恢复记录均不持有 RNA。"""

import os

from ._core import QueryError, checked
from ._materials import _stored, resolve as block
from ._plans import digest, resolve
from ._queries import _identity, _uid
from ._shader_graph import Graph


def local(data):
    if (data.library or data.override_library or not data.is_editable or data.is_missing
            or data.is_evaluated or data.is_runtime_data):
        raise QueryError("READ_ONLY", "需要本地可编辑的原始数据，不支持库覆盖")


def locate(spec):
    bpy, scene, layer, obj, _ = resolve(spec)
    local(obj)
    local(obj.data)
    if len(obj.users_scene) != 1:
        raise QueryError("SHARED_SCENE", "对象级覆盖会影响多个场景")
    if spec["slot"] >= len(obj.material_slots):
        raise QueryError("NOT_FOUND", "材质槽不存在")
    return bpy, scene, layer, obj, obj.material_slots[spec["slot"]]


def link_key(link):
    return (link.from_node.name, link.from_socket.identifier, link.to_node.name, link.to_socket.identifier)


def links(tree):
    return sorted(link_key(link) for link in checked(tree.links))


def graph(mat):
    local(mat)
    if mat.node_tree is None:
        raise QueryError("NO_TREE", "材质没有着色节点树")
    g = Graph(mat.node_tree, 8, "CYCLES")
    if g.warnings or g.muted or g.disabled or g.invalid:
        raise QueryError("UNSAFE_GRAPH", "请先消除不完整、无效、禁用或静音的链接", graph=g.summary())
    return g


# 跳过运行时状态、派生属性和已在外层单独处理的结构。只读 RNA，不加载图片或触发求值。
_SKIP = frozenset("""
rna_type original library library_weak_reference asset_data override_library preview animation_data
texture_paint_images texture_paint_slots nodes links interface inputs outputs internal_links node parent
tag use_nodes use_screen_refraction blend_method show_transparent_back use_sss_translucency refraction_depth
location_absolute frame_current
""".split())


def _value(value):
    if hasattr(value, "session_uid"):
        return ("ID", value.session_uid)
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    if isinstance(value, dict):
        return {k: _value(v) for k, v in value.items()}
    if value is None or isinstance(value, (bool, str, int, float)):
        return value
    if isinstance(value, set):
        return sorted(value)
    return [_value(v) for v in value]


def _properties(item, depth=0):
    if depth > 6:
        raise QueryError("UNSAFE_GRAPH", "节点属性嵌套超过保护范围")
    data = {}
    try:
        custom = set(item.keys())
    except (AttributeError, TypeError):
        custom = set()
    for prop in checked(item.bl_rna.properties):
        name = prop.identifier
        if (name in _SKIP or name.startswith("bl_") or
                (getattr(prop, "is_runtime", False) and name != "cycles")):
            continue
        if prop.type in ("POINTER", "COLLECTION"):
            v = getattr(item, name)
            if prop.type == "COLLECTION":
                data[name] = [_properties(x, depth+1) for x in checked(v)]
            elif v is None or hasattr(v, "session_uid"):
                data[name] = _uid(v)
            else:
                data[name] = _properties(v, depth+1)
        elif not prop.is_readonly:
            data[name] = _value(getattr(item, name))
    for key in custom:
        data["custom:"+key] = _value(item[key])
    return data


def _stamp(data):
    local(data)
    if data.animation_data or data.asset_data:
        raise QueryError("UNSAFE_GRAPH", "暂不编辑带动画、驱动或资产标记的材质和节点树")
    return data.session_uid, data.users, _properties(data)


def _socket(s):
    return s.identifier, s.bl_idname, s.is_unavailable, _properties(s)


def defaults(tree):
    return [(n.name, s.identifier, _value(getattr(s, "default_value", None)))
            for n in checked(tree.nodes) for s in checked(n.inputs)]


def _tree(tree):
    nodes = []
    for n in checked(tree.nodes):
        if n.type in {"CUSTOM", "CUSTOM_GROUP", "SCRIPT", "UNDEFINED"}:
            raise QueryError("UNSAFE_GRAPH", "不支持脚本或自定义节点")
        nodes.append((n.bl_idname, n.name, n.parent.name if n.parent else None, _properties(n),
                      [_socket(s) for s in checked(n.inputs)], [_socket(s) for s in checked(n.outputs)]))
    interface = [(i.identifier, i.item_type, getattr(i, "in_out", None), _properties(i))
                 for i in checked(tree.interface.items_tree)]
    return digest((_stamp(tree), nodes, interface, links(tree)))


def snapshot(spec, copies=()):
    """核对原材质和副本全部可达的树，含非目标分支，以及相关使用者和数据槽。"""
    bpy, scene, layer, obj, slot = locate(spec)
    ids = [spec["material_uid"], *copies[:1]]
    mats, trees = [], {}
    for uid in ids:
        mat = block(bpy.data.materials, uid, "MATERIAL")
        g = graph(mat)
        mats.append(_stamp(mat))
        for tree in g.trees.values():
            if tree.session_uid not in trees:
                trees[tree.session_uid] = _tree(tree)
    if any(uid not in trees for uid in copies[1:]):
        raise QueryError("CHANGE_MISMATCH", "副本节点组已脱离材质")
    users = []
    for owner in checked(bpy.data.objects):
        for i, s in enumerate(checked(owner.material_slots)):
            backing = _uid(_stored(owner, i))
            if owner.data == obj.data or backing in ids or _uid(s.material) in ids:
                users.append((owner.session_uid, _uid(owner.data), i, s.link, _uid(s.material), backing))
    return digest((os.getpid(), bpy.data.filepath, scene.session_uid, layer.as_pointer(),
                   _identity(obj), obj.data.users, obj.active_material_index, slot.link, _uid(slot.material),
                   [p.material_index for p in checked(obj.data.polygons)], sorted(users), mats, trees))
