"""按求值对象的材质槽与着色组实例追踪静态 UV 坐标链。"""

from math import cos, isfinite, sin
from typing import NamedTuple

from ._core import QueryError, checked, check_time
from ._queries import _invalid, _ref
from ._shader_graph import Graph, enabled, pin
from ._shaders import socket_options


class _Texture(NamedTuple):
    slot: int
    node: str
    path: tuple


def validate_texture(texture):
    """冻结显式节点路径，不查宿主。"""
    if type(texture) is not dict or set(texture) not in ({"slot", "node"}, {"slot", "node", "path"}):
        _invalid("texture", "须明确给出 slot 和 node，可附加组节点路径 path")
    slot, node = texture["slot"], texture["node"]
    if type(slot) is not int or slot < 0:
        _invalid("texture.slot", "材质槽须为零基整数")
    path = socket_options(texture.get("path", ()), node, "INPUT", None, 32, 0, 1)
    return _Texture(slot, node, path)


def _static(block):
    for item in (block, getattr(block, "original", None)):
        data = getattr(item, "animation_data", None)
        if data and (data.action or data.drivers or data.nla_tracks):
            raise QueryError("DYNAMIC_MAPPING", "坐标链涉及有动画或驱动的数据块", name=item.name)


def _original_ref(block):
    # 求值副本可能没有会话 UID。图像可能已是原始 ID，不能按名称猜测。
    original = getattr(block, "original", None)
    if original is None and not getattr(block, "is_evaluated", False):
        original = block
    if (original is None or getattr(original, "is_evaluated", False) or original.is_missing
            or original.session_uid <= 0):
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准坐标链的原始数据块", name=block.name)
    return _ref(original)


def _input(node, identifier):
    items = [s for s in checked(node.inputs) if s.identifier == identifier]
    if len(items) != 1 or not enabled(items[0]):
        raise QueryError("UNSUPPORTED_MAPPING", "无法定位唯一可用输入", node=node.name, identifier=identifier)
    return items[0]


def _linked(graph, path, socket):
    # 静音或无效链接可能不计入 is_linked，也不能当作无连接的默认输入。
    return socket.is_linked or any(item[0] == "LINK" for item in checked(graph.peers.get(pin(path, socket), ())))


def _parameters(graph, path, node):
    values = {}
    for key in ("Location", "Rotation", "Scale"):
        socket = _input(node, key)
        if _linked(graph, path, socket):
            raise QueryError("DYNAMIC_MAPPING", "Mapping 仅支持未连接的静态变换参数",
                             node=node.name, identifier=key)
        vector = list(socket.default_value)
        if len(vector) != 3 or not all(map(isfinite, vector)):
            raise QueryError("UNSUPPORTED_MAPPING", "需要三个有限变换分量", node=node.name)
        values[key.lower()] = vector
    return values


def _matrix(steps):
    # 列是 u、v 与常数项。在多次 Mapping 之间保留 Z，最后才做 FLAT 投影。
    columns = [(1., 0., 0.), (0., 1., 0.), (0., 0., 0.)]
    for step in steps:
        if step["type"] != "MAPPING":
            continue
        rx, ry, rz = step["rotation"]
        sx, sy, sz = step["scale"]
        tx, ty, tz = step["location"]
        for i, (x, y, z) in enumerate(columns):
            x, y, z = x*sx, y*sy, z*sz
            y, z = y*cos(rx)-z*sin(rx), y*sin(rx)+z*cos(rx)
            x, z = x*cos(ry)+z*sin(ry), -x*sin(ry)+z*cos(ry)
            x, y = x*cos(rz)-y*sin(rz), x*sin(rz)+y*cos(rz)
            columns[i] = (x+tx, y+ty, z+tz) if i == 2 else (x, y, z)
            if not all(map(isfinite, columns[i])):
                raise QueryError("INVALID_RESULT", "坐标变换超出数值范围")
    return [list(row) for row in zip(*columns)][:2]


def _peer(graph, path, socket, kind):
    edges = [edge for edge in checked(graph.peers.get(pin(path, socket), ())) if edge[0] == kind]
    if len(edges) != 1 or edges[0][1] != "CONNECTED":
        raise QueryError("UNSUPPORTED_MAPPING", "坐标链接或组接口缺失、无效或不唯一",
                         node=socket.node.name, path=list(path), identifier=socket.identifier)
    return edges[0][2:]


def _steps(graph, spec, image_node, layers, layer):
    path = spec.path
    steps = [dict(type=image_node.type, node=image_node.name, path=list(path))]
    socket = _input(image_node, "Vector")
    source = ""
    visited = set()
    while True:
        check_time()
        key = pin(path, socket)
        if key in visited or len(visited) >= 256:
            raise QueryError("UNSUPPORTED_MAPPING", "坐标链循环或超过 256 个插口")
        visited.add(key)
        _static(graph.trees[path])
        node = socket.node
        if node.mute or not enabled(socket) or socket.type != "VECTOR":
            raise QueryError("UNSUPPORTED_MAPPING", "坐标链存在静音、禁用或非向量插口", node=node.name)
        if not socket.is_output:
            if node.type == "TEX_IMAGE" and not _linked(graph, path, socket):
                steps.append(dict(type="ACTIVE_RENDER_UV", path=list(path)))
                break
            path, socket = _peer(graph, path, socket, "LINK")
            continue
        step = dict(type=node.type, path=list(path), node=node.name, identifier=socket.identifier)
        steps.append(step)
        if node.type in ("UVMAP", "UV_MAP", "TEX_COORD") and socket.identifier == "UV":
            if node.from_instancer:
                raise QueryError("UNSUPPORTED_MAPPING", "不支持从实例化器取得 UV")
            if node.type != "TEX_COORD":
                source = node.uv_map
            break
        if node.type in ("GROUP_INPUT", "GROUP"):
            path, socket = _peer(graph, path, socket, "INTERFACE")
        elif node.type == "MAPPING" and socket.identifier == "Vector" and node.vector_type == "POINT":
            step.update(vector_type=node.vector_type, **_parameters(graph, path, node))
            socket = _input(node, "Vector")
        elif node.type == "REROUTE" and len(node.inputs) == 1:
            socket = node.inputs[0]
        else:
            raise QueryError("UNSUPPORTED_MAPPING", "仅支持 UV 来源、向量转接与静态 POINT 映射",
                             node=node.name, path=list(path), identifier=socket.identifier)
    if not source:
        active = [item.name for item in checked(layers) if item.active_render]
        if len(active) != 1:
            raise QueryError("UV_LAYER_MISMATCH", "无法确定唯一活动渲染 UV 层")
        source = active[0]
    if source != layer or not any(item.name == layer for item in checked(layers)):
        raise QueryError("UV_LAYER_MISMATCH", "贴图坐标来源与指定 UV 层不匹配", source=source, layer=layer)
    steps[-1]["layer"] = source
    return list(reversed(steps))


def trace_texture(evaluated_object, spec, layer, image_size):
    """显式图像节点的坐标来源与变换。输出结构连通性另列，不推断动态着色分支。"""
    if spec.slot >= len(evaluated_object.material_slots):
        raise QueryError("NOT_FOUND", "求值对象没有指定材质槽", slot=spec.slot)
    slot = evaluated_object.material_slots[spec.slot]
    material = slot.material
    if material is None or material.is_missing or material.node_tree is None:
        raise QueryError("NOT_FOUND", "材质槽没有可用的着色树", slot=spec.slot)
    _static(material)
    graph = Graph(material.node_tree, 32, "CYCLES")
    node = graph.nodes.get((spec.path, spec.node))
    if node is None:
        raise QueryError("NOT_FOUND", "未找到指定路径的图像节点", node=spec.node, path=list(spec.path))
    for i, name in enumerate(spec.path):
        parent = spec.path[:i]
        _static(graph.trees[parent])
        if graph.nodes[parent, name].mute:
            raise QueryError("UNSUPPORTED_MAPPING", "不能追踪静音节点组内部的图像", node=name)
    if (node.type != "TEX_IMAGE" or node.mute or node.projection != "FLAT"
            or node.extension not in ("REPEAT", "EXTEND", "MIRROR", "CLIP")):
        raise QueryError("UNSUPPORTED_MAPPING", "需要未静音的平面投影图像纹理节点")
    image = node.image
    if image is None or image.is_missing or image.source not in ("FILE", "GENERATED") or not image.has_data:
        raise QueryError("IMAGE_UNAVAILABLE", "要求已加载的单张文件或生成图像")
    _static(image)
    size = list(image.size)
    if size != list(image_size):
        raise QueryError("IMAGE_SIZE_MISMATCH", "节点图像与指定纹理尺寸不符", image_size=size)
    steps = _steps(graph, spec, node, evaluated_object.data.uv_layers, layer)
    return dict(slot=spec.slot, link=slot.link, material=_original_ref(material), path=list(spec.path),
                node=node.name, image=dict(_original_ref(image), source=image.source, size=size),
                layer=layer, projection=node.projection, extension=node.extension,
                interpolation=node.interpolation, steps=steps, matrix=_matrix(steps),
                cycles_connection=graph.status(spec.path, node.outputs))
