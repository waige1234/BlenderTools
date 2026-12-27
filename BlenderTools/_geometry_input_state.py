"""几何节点输入的保护范围。原始配置和当前帧求值分开取证。"""

from array import array
from hashlib import sha256
import os

from ._core import QueryError, check_time, checked
from ._geometry_attributes import _NUMERIC, _VALUES
from ._geometry_nodes import _group, _inputs
from ._geometry_result import _instances, _kind, evaluated, geometry_result
from ._material_state import _tree, _value, link_key, local
from ._plans import _geometry_id, active, digest, resolve, stack
from ._queries import _uid


def locate(spec):
    bpy, scene, layer, obj, _ = resolve(spec)
    local(obj)
    local(obj.data)
    if len(obj.users_scene) != 1:
        raise QueryError("SHARED_SCENE", "目标对象被多个场景使用")
    if obj.animation_data or obj.data.animation_data or obj.data.shape_keys:
        raise QueryError("ANIMATED_INPUT", "暂不调整含动画数据、驱动或形态键的目标")
    matches = [(i, m) for i, m in enumerate(checked(obj.modifiers))
               if m.type == "NODES" and m.persistent_uid == spec["modifier_uid"]]
    if len(matches) != 1:
        raise QueryError("NOT_FOUND", "无法在目标对象唯一定位几何节点修改器")
    index, mod = matches[0]
    group = _group(mod)
    if group is None or group.session_uid != spec["group_uid"]:
        raise QueryError("IDENTITY_MISMATCH", "节点组缺失或组 UID 不匹配")
    if not mod.show_viewport or mod.bakes:
        raise QueryError("UNSAFE_MODIFIER", "仅支持视口启用且无烘焙项的几何节点修改器")
    sockets = [s for s in _inputs(group) if s.identifier == spec["identifier"]]
    if len(sockets) != 1:
        raise QueryError("NOT_FOUND", "组输入标识符不存在或不唯一")
    return bpy, scene, layer, obj, index, mod, sockets[0]


def _attributes(data, *, instances=False):
    """仅公开命名属性。适配点云的 position 不能作为实例坐标读取。"""
    rows = []
    if data is None:
        return rows
    for attr in checked(data.attributes):
        if attr.name == "position" or attr.is_internal or attr.name.startswith("."):
            continue
        if instances and attr.name == "instance_transform":
            continue
        kind = attr.data_type
        key = "value" if kind in _NUMERIC else _VALUES.get(kind)
        if not key:
            raise QueryError("UNSUPPORTED_ATTRIBUTE", "无法核对命名属性", attribute=attr.name)
        h = sha256()
        width = {"INT": 1, "FLOAT": 1, "FLOAT_VECTOR": 3, "FLOAT_COLOR": 4}.get(kind)
        if width and len(attr.data):
            values = array("i" if kind == "INT" else "f", [0]) * (width * len(attr.data))
            attr.data.foreach_get(key, values)
            h.update(values)
            check_time()
        else:
            for item in checked(attr.data):
                value = getattr(item, key)
                h.update(digest(value.hex() if isinstance(value, bytes) else _value(value)).encode())
        rows.append((attr.name, kind, attr.domain, len(attr.data), h.hexdigest()))
    return sorted(rows)


def effect(uid):
    """几何摘要加原型、变换和属性指纹。等包围盒不代表等几何。"""
    row = geometry_result(uid=uid)()
    if not row["expanded"]["complete"]:
        raise QueryError("INCOMPLETE_GEOMETRY", "当前输出超出可核验网格范围",
                         warnings=row["expanded"]["warnings"])
    bpy, _, owner, root, _ = evaluated(uid)
    shapes, fields = [], []

    def visit(tree, path):
        mesh = tree.mesh
        refs, count, indices, transforms = _instances(tree)
        uses = [(indices[i].value, _value(transforms[i].value)) for i in checked(range(count))]
        shapes.append((path, _geometry_id(mesh) if mesh is not None else None, uses))
        cloud = tree.instances_pointcloud()
        for component, attrs in (("MESH", _attributes(mesh)), ("INSTANCES", _attributes(cloud, instances=True))):
            if attrs:
                fields.append((path, component, attrs))
        for index in checked(sorted({i for i, _ in uses})):
            if len(path) >= 8 or not 0 <= index < len(refs) or _kind(bpy, refs[index]) != "GEOMETRY":
                raise QueryError("INCOMPLETE_GEOMETRY", "无法核对当前实例引用")
            visit(refs[index], (*path, index))

    visit(root, ())
    return dict(direct=row["direct"], instances=row["instances"], expanded=row["expanded"],
                geometry_id=digest((_value(owner.matrix_world), shapes)), attribute_id=digest(fields),
                warnings=row["node_warnings"], warning_count=row["warning_count"])


def _trees(obj):
    trees = {}

    def walk(group, depth):
        if group.session_uid in trees:
            return
        if depth > 8 or len(trees) >= 64:
            raise QueryError("UNSAFE_GRAPH", "节点组超过保护范围")
        links = [(link_key(link), link.is_muted, link.is_valid, link.multi_input_sort_id)
                 for link in checked(group.links)]
        trees[group.session_uid] = (_tree(group), links)
        for node in checked(group.nodes):
            if node.type == "GROUP":
                if not node.node_tree:
                    raise QueryError("UNSAFE_GRAPH", "嵌套节点组缺失")
                walk(node.node_tree, depth+1)
            if node.bl_idname.startswith(("GeometryNodeSimulation", "GeometryNodeBake")):
                raise QueryError("UNSAFE_GRAPH", "不支持模拟或烘焙节点")

    for mod in checked(obj.modifiers):
        if mod.type == "NODES" and mod.node_group:
            walk(mod.node_group, 0)
    return trees


def keys(identifier):
    return identifier, identifier+"_use_attribute", identifier+"_attribute_name"


def selected(mod, identifier):
    names = keys(identifier)
    if not all(k in mod.keys() for k in names):
        raise QueryError("UNBOUND_INPUT", "缺少现有常量、绑定开关或属性名，不创建自定义属性")
    value, enabled, name = (_value(mod[k]) for k in names)
    if type(enabled) is not bool or type(name) is not str:
        raise QueryError("UNBOUND_INPUT", "输入绑定字段类型异常")
    return dict(value=value, use_attribute=enabled, attribute_name=name)


def protected(spec, target):
    """固定输入三项之外的作用域。纳入文件内相关使用者及其修改器绑定。"""
    bpy, scene, layer, obj, _, mod, _ = target
    mesh = obj.data
    trees = _trees(obj)
    excluded = keys(spec["identifier"])
    owners, users = [], []
    for other in checked(bpy.data.objects):
        shared = other.data == mesh
        inputs = []
        for m in checked(other.modifiers):
            if m.type != "NODES":
                continue
            group_uid = _uid(m.node_group)
            if other != obj and not shared and group_uid not in trees:
                continue
            values = {k: _value(v) for k, v in checked(m.items())
                      if not (other == obj and m == mod and k in excluded)}
            inputs.append((m.persistent_uid, group_uid, values))
            if group_uid == spec["group_uid"]:
                users.append(dict(uid=other.session_uid, modifier_uid=m.persistent_uid))
        if shared or inputs:
            owners.append((other.session_uid, _uid(other.data), stack(other), inputs))
    context = (os.getpid(), bpy.data.filepath, scene.session_uid, layer.as_pointer(),
               scene.frame_current, scene.frame_subframe, _uid(layer.objects.active),
               sorted(o.session_uid for o in checked(bpy.context.selected_objects)))
    guard = digest((context, trees, sorted(owners), obj.name, active(obj), _value(obj.matrix_world),
                    mesh.session_uid, mesh.users, _geometry_id(mesh), _attributes(mesh),
                    [(v.name, v.lock_weight) for v in checked(obj.vertex_groups)]))
    return guard, users
