"""几何节点修改器和按接口标识符绑定的输入。读取原始配置，不触发求值。"""

from collections import Counter

from ._core import QueryError, checked
from ._materials import describe, paging
from ._plans import _validate_uid
from ._queries import _host, _identity, _page, _ref, _target, _text


def _group(mod):
    group = mod.node_group
    if group is None or group.is_missing:
        return None
    return group


def _inputs(group):
    return [item for item in checked(group.interface.items_tree)
            if item.item_type == "SOCKET" and item.in_out == "INPUT"]


def _details(index, mod):
    group = _group(mod)
    row = dict(index=index, name=mod.name, modifier_uid=mod.persistent_uid, group=describe(mod.node_group),
               show_viewport=mod.show_viewport, show_render=mod.show_render, show_in_editmode=mod.show_in_editmode,
               bake_target=mod.bake_target, bakes=len(mod.bakes), missing_group=group is None)
    if group is not None:
        types = Counter(n.type for n in checked(group.nodes))
        row.update(inputs=len(_inputs(group)), nodes=len(group.nodes), links=len(group.links),
                   nested_groups=types["GROUP"], instance_on_points=types["INSTANCE_ON_POINTS"],
                   realize_instances=types["REALIZE_INSTANCES"],
                   store_domains=dict(Counter(n.domain for n in checked(group.nodes)
                                              if n.type == "STORE_NAMED_ATTRIBUTE")))
    return row


def geometry_nodes(*, uid, offset=0, limit=20):
    """按原始栈顺序列出网格对象的几何节点修改器，包含停用项和缺组项。

    index 为整栈零基位置，modifier_uid 在当前对象内定位。节点和写入域按根树统计，
    包括未连通分支，不代表实际执行。group.users 是数据块引用数。
    """
    _validate_uid("uid", uid)
    paging(offset, limit)

    def read():
        _, scene, layer = _host()
        obj = _target(scene, layer, None, uid)
        rows = [(i, m) for i, m in enumerate(checked(obj.modifiers)) if m.type == "NODES"]
        return dict(_page(rows, offset, limit, lambda row: _details(*row)), object=_identity(obj),
                    stack_size=len(obj.modifiers), data_users=obj.data.users, mode=obj.mode)
    return read


def _value(v):
    if v is None or isinstance(v, (bool, str, int, float)):
        return v
    if isinstance(v, bytes):
        return v.decode('utf8', errors='replace')
    if hasattr(v, "session_uid"):
        return _ref(v)
    # 仅转换短向量、颜色和矩阵，不展开任意自定义属性或宿主对象。
    if hasattr(v, "__len__") and len(v) <= 16 and not hasattr(v, "keys"):
        return [_value(x) for x in v]
    return None


def _input(obj, mod, index, socket):
    key = socket.identifier
    geometry = socket.socket_type == "NodeSocketGeometry"
    attr = bool(mod.get(key+"_use_attribute", False))
    name = mod.get(key+"_attribute_name", "") if attr else None
    value = mod.get(key)
    source = ("GEOMETRY" if geometry else "ATTRIBUTE" if attr else
              "VALUE" if key in mod.keys() else "UNBOUND")
    original = None
    if name and not obj.data.is_editmode:
        found = obj.data.attributes.get(name)
        if found is not None:
            original = dict(domain=found.domain, data_type=found.data_type, count=len(found.data))
    return dict(index=index, name=socket.name, identifier=key, socket_type=socket.socket_type,
                hide_in_modifier=socket.hide_in_modifier, interface_domain=socket.attribute_domain,
                default=_value(getattr(socket, "default_value", None)), stored=_value(value),
                source=source, attribute=name, original_attribute=original,
                vertex_group=bool(name and obj.vertex_groups.get(name) is not None))


def geometry_inputs(*, uid, modifier_uid, identifier=None, offset=0, limit=20):
    """按修改器持久 ID 和输入 identifier 查询，重名插口仍分开。包含几何入口和隐藏项。

    区分接口默认值、保存的常量和按名称取属性。original_attribute 仅核对原网格，
    前序修改器可能产生或移除该属性。编辑中不读原网格属性，不推断驱动或字段的运行值。
    """
    _validate_uid("uid", uid)
    _validate_uid("modifier_uid", modifier_uid)
    _text("identifier", identifier)
    paging(offset, limit)

    def read():
        _, scene, layer = _host()
        obj = _target(scene, layer, None, uid)
        matches = [m for m in checked(obj.modifiers) if m.type == "NODES" and m.persistent_uid == modifier_uid]
        if len(matches) != 1:
            raise QueryError("NOT_FOUND", "无法在该对象唯一定位几何节点修改器")
        mod = matches[0]
        group = _group(mod)
        if group is None:
            raise QueryError("NO_NODE_GROUP", "修改器没有可读取的组")
        sockets = _inputs(group)
        names = Counter(s.name for s in sockets)
        rows = [(i, s) for i, s in enumerate(sockets) if identifier is None or s.identifier == identifier]
        return dict(_page(rows, offset, limit, lambda r: dict(_input(obj, mod, *r),
                                                            same_name=names[r[1].name])),
                    object=_identity(obj), modifier_uid=modifier_uid, group=describe(group),
                    attribute_scope=None if obj.data.is_editmode else "ORIGINAL")
    return read
