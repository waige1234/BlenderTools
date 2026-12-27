"""按材质、组实例路径和插口标识符查询，不进入节点编辑器。"""

from collections import Counter
from itertools import chain

from ._core import QueryError, checked
from ._exchange_materials import _image_info, _MISSING
from ._materials import describe, paging, resolve
from ._plans import _validate_uid
from ._queries import _host, _invalid, _ordered, _page, _ref, _uid
from ._shader_graph import Graph, enabled, endpoint, pin, walk


TARGETS = ("CYCLES", "EEVEE", "ALL")


def _options(offset, limit, max_depth):
    paging(offset, limit)
    if type(max_depth) is not int or not 0 <= max_depth <= 32:
        _invalid("max_depth", "max_depth 须为 0 至 32 的整数")


def _text(key, name):
    if type(name) is not str or not name or len(name) > 1024 or "\0" in name:
        _invalid(key, "请提供非空名称或标识符")


def _material(uid, target):
    if type(target) is not str or target not in TARGETS:
        _invalid("target", "请选择 CYCLES、EEVEE 或 ALL")
    _validate_uid("material_uid", uid)


def _graph(uid, depth, target):
    bpy, _, _ = _host()
    mat = resolve(bpy.data.materials, uid, "MATERIAL")
    return bpy, mat, Graph(mat.node_tree, depth, target)


def shader_instances(*, group_uid, max_depth=8, offset=0, limit=20):
    """查全文件材质中的着色组实例。path 是从材质根逐层进入的节点名数组，含该组节点。

    每条路径单列。材质内未连接的实例也统计，group.users 另含其他引用。范围不含世界、灯光和孤立组的内部引用。
    默认进入 8 层。max_depth 限制进入层数，边界层仍列出可见的组节点。complete 为假时总数仅覆盖已遍历路径。
    """
    _validate_uid("group_uid", group_uid)
    _options(offset, limit, max_depth)

    def read():
        bpy, _, _ = _host()
        group = resolve(bpy.data.node_groups, group_uid, "NODE_GROUP")
        if group.bl_idname != "ShaderNodeTree":
            raise QueryError("TYPE_MISMATCH", "需要着色节点组")
        warnings, materials, rows = set(), set(), []
        count = 0
        for mat in _ordered(bpy.data.materials):
            for path, tree, node in walk(mat.node_tree, max_depth, warnings):
                count += 1
                if count > 100000:
                    raise QueryError("GRAPH_LIMIT", "全文件节点展开量过大，请减小 max_depth")
                if node.type == "GROUP" and _uid(node.node_tree) == group_uid:
                    materials.add(mat.session_uid)
                    rows.append((mat, path+(node.name,), tree, node))

        def row(item):
            mat, path, tree, node = item
            return dict(material=describe(mat), path=list(path), parent=_ref(tree), mute=node.mute)

        return dict(_page(rows, offset, limit, row), group=describe(group), materials=len(materials),
                    complete=not warnings, warnings=sorted(warnings), max_depth=max_depth)
    return read


def shader_nodes(*, material_uid, node_type=None, target="CYCLES", check_files=False,
                 max_depth=8, offset=0, limit=20):
    """按实例分页展开材质节点。node_type 按 RNA type 精确筛选，如 GROUP、TEX_IMAGE。统计覆盖全部已展开节点。

    group.users 为直接引用计数，instances 为本材质中已展开的路径数。图块仅列前五项。
    path 是所在树的组节点名数组。OUTPUT 为到活动输出的结构路径，POSSIBLE 为可能相关，UNUSED 未连通，
    UNKNOWN 表示检查不完整。静音用内部旁路。check_files 仅检查文件元数据，has_data 单列缓存，不加载图像。
    """
    _material(material_uid, target)
    _options(offset, limit, max_depth)
    if type(check_files) is not bool:
        _invalid("check_files", "须为布尔值")
    if node_type is not None:
        _text("node_type", node_type)

    def read():
        bpy, mat, graph = _graph(material_uid, max_depth, target)
        images, rows = {}, []
        groups, missing, status_counts = Counter(), Counter(), Counter()
        empty = 0
        for (path, name), node in checked(graph.nodes.items()):
            status = graph.status(path, chain(node.inputs, node.outputs))
            status_counts[status] += 1
            if node.type == "GROUP" and node.node_tree is not None:
                groups[node.node_tree.session_uid] += 1
            info = None
            if node.type in ("TEX_IMAGE", "TEX_ENVIRONMENT"):
                img = node.image
                if img is None:
                    empty += 1
                else:
                    if img.session_uid not in images:
                        meta = _image_info(bpy, img, check_files, 0, 5)
                        images[img.session_uid] = dict(meta, has_data=img.has_data)
                    info = images[img.session_uid]
                    if info["status"] in _MISSING or (info["tiles"] and info["tiles"]["missing"]):
                        missing[status] += 1
            if node_type is None or node.type == node_type:
                rows.append((path, name, status, info))

        def row(item):
            path, name, status, image = item
            node = graph.nodes[path, name]
            group = node.node_tree if node.type == "GROUP" else None
            return dict(path=list(path), tree=_ref(graph.trees[path]), name=name, type=node.type,
                        label=node.label, connection=status, mute=node.mute, bypass=len(node.internal_links),
                        inputs=len(node.inputs), outputs=len(node.outputs), group=describe(group), active_output=getattr(node, "is_active_output", None),
                        output_target=getattr(node, "target", None) if node.type == "OUTPUT_MATERIAL" else None,
                        instances=groups[_uid(group)] if group else None, image=image)

        return dict(_page(rows, offset, limit, row), target=target, material=describe(mat),
                    graph=graph.summary(), groups=len(groups), group_instances=sum(groups.values()),
                    images=len(images), empty_images=empty, missing_instances=dict(missing),
                    connections=dict(status_counts), check_files=check_files, max_depth=max_depth)
    return read


def socket_options(path, node, direction, identifier, max_depth, offset, limit):
    _options(offset, limit, max_depth)
    _text("node", node)
    if type(path) not in (list, tuple) or len(path) > max_depth:
        _invalid("path", "须为不超过 max_depth 的组节点名称数组")
    path = tuple(path)
    for name in path:
        _text("path", name)
    if type(direction) is not str or direction not in ("BOTH", "INPUT", "OUTPUT"):
        _invalid("direction", "请选择 BOTH、INPUT 或 OUTPUT")
    if identifier is not None:
        _text("identifier", identifier)
    return path


def socket_page(graph, path, node, direction, identifier, offset, limit, file_rank=None):
    selected = graph.nodes.get((path, node))
    if selected is None:
        raise QueryError("NOT_FOUND", "未找到该组实例路径或节点", warnings=sorted(graph.warnings))
    rows = []
    count = 0
    for side, sockets in (("INPUT", selected.inputs), ("OUTPUT", selected.outputs)):
        if direction not in ("BOTH", side):
            continue
        for i, socket in enumerate(checked(sockets)):
            if identifier is not None and identifier != socket.identifier:
                continue
            count += 1
            for link in checked(graph.peers.get(pin(path, socket)) or (None,)):
                rows.append((i, socket, link))

    def row(item):
        index, socket, edge = item
        peer = kind = state = None
        if edge:
            kind, state, other, sock = edge
            peer = endpoint(other, sock)
        data = dict(index=index, name=socket.name, identifier=socket.identifier, type=socket.type,
                    direction="OUTPUT" if socket.is_output else "INPUT", enabled=enabled(socket),
                    linked=socket.is_linked, connection=graph.status(path, (socket,)),
                    kind=kind, state=state, peer=peer)
        if file_rank is not None:
            data["file_connection"] = graph.status(path, (socket,), file_rank)
            value = getattr(socket, "default_value", None)
            if isinstance(value, (bool, int, float)):
                data["default"] = value
            elif value is not None and socket.type in ("RGBA", "VECTOR"):
                data["default"] = list(value)
        return data

    return dict(_page(rows, offset, limit, row), path=list(path), node=node, tree=_ref(graph.trees[path]),
                mute=selected.mute, sockets=count, graph=graph.summary())


def shader_sockets(*, material_uid, node, path=(), direction="BOTH", identifier=None,
                   target="CYCLES", max_depth=8, offset=0, limit=20):
    """按实例路径和节点名检查插口及连接。根路径为空数组，direction 可选 INPUT、OUTPUT、BOTH。

    identifier 按插口标识符精确匹配，名称只作显示。一个插口每个对端一行，无对端保留空行。
    LINK 是树内连线，INTERFACE 是组边界对应，BYPASS 是静音旁路。状态与结构可达性分别报告。
    """
    _material(material_uid, target)
    path = socket_options(path, node, direction, identifier, max_depth, offset, limit)

    def read():
        _, mat, graph = _graph(material_uid, max_depth, target)
        page = socket_page(graph, path, node, direction, identifier, offset, limit)
        return dict(page, material=describe(mat), target=target)
    return read
