"""Blender 5.1 场景合成树。按实例分别追踪主结果和文件分支。"""

from collections import Counter
from itertools import chain

from ._core import checked
from ._exchange_materials import _image_info
from ._materials import describe, resolve
from ._plans import _validate_uid
from ._queries import _host, _invalid, _page, _ref, _uid
from ._shader_graph import Graph, enabled, pin
from ._shaders import _options, _text, socket_options, socket_page


def options(scene_uid, max_depth, offset, limit):
    if scene_uid is not None:
        _validate_uid("scene_uid", scene_uid)
    _options(offset, limit, max_depth)


def available(graph, path, node):
    return not node.mute and not any(graph.nodes[path[:i], name].mute for i, name in enumerate(path))


def linked(graph, path, socket):
    return any(kind == "LINK" and state == "CONNECTED"
               for kind, state, _, _ in checked(graph.peers.get(pin(path, socket), ())))


def inspect(scene_uid, depth):
    bpy, current, active = _host()
    scene = current if scene_uid is None else resolve(bpy.data.scenes, scene_uid, "SCENE")
    tree = scene.compositing_node_group
    graph = Graph(tree if tree and not tree.is_missing else None, depth, "COMPOSITOR")
    if tree is None or tree.is_missing:
        graph.warnings.add("NO_COMPOSITOR" if tree is None else "MISSING_COMPOSITOR")
    seeds = []
    for (path, _), node in checked(graph.nodes.items()):
        if node.type == "OUTPUT_FILE" and available(graph, path, node):
            for socket in checked(node.inputs):
                if enabled(socket) and linked(graph, path, socket):
                    seeds.append(pin(path, socket))
    graph.file_rank = graph.trace(seeds)
    risks = set()
    if graph.output:
        node = graph.nodes[(), graph.output]
        images = [s for s in checked(node.inputs) if enabled(s) and s.type == "RGBA"]
        if len(images) > 1:
            risks.add("MULTIPLE_IMAGE_OUTPUTS")
        if images and not linked(graph, (), images[0]):
            risks.add("UNLINKED_RESULT")
    render = scene.render
    if render.use_sequencer and scene.sequence_editor is not None and len(scene.sequence_editor.strips_all):
        risks.add("CHECK_SEQUENCER")
    context = dict(scene=_ref(scene), current=scene == current,
                   active_layer=active.name if current == scene else None,
                   frame=scene.frame_current, subframe=scene.frame_subframe, tree=describe(tree),
                   use_compositing=render.use_compositing, use_single_layer=render.use_single_layer,
                   use_sequencer=render.use_sequencer, has_editor=scene.sequence_editor is not None,
                   max_depth=depth, graph=graph.summary(), risks=sorted(risks))
    return bpy, scene, graph, context


def layer_source(node):
    scene = node.scene
    if scene is None or scene.is_missing:
        return dict(scene=_ref(scene), layer=None, status="MISSING_SCENE")
    name = node.layer
    layer = scene.view_layers.get(name)
    status = "MISSING_LAYER" if layer is None else "ENABLED" if layer.use else "DISABLED"
    return dict(scene=_ref(scene), layer=name, status=status)


def compositor(*, scene_uid=None, max_depth=8, offset=0, limit=20):
    """当前或指定场景的合成配置、根节点组及分页视图层。不切场景，不创建空树，不渲染。

    active_layer 仅对当前上下文有效。视图层开关及声明的通道不代表已经渲染。
    主结果只跟踪活动根组输出的首个图像入口，文件输出另计。路径见 compositor_outputs。
    """
    options(scene_uid, max_depth, offset, limit)

    def read():
        bpy, scene, graph, context = inspect(scene_uid, max_depth)
        render = scene.render
        tree = scene.compositing_node_group
        owners = sum(other.compositing_node_group == tree for other in checked(bpy.data.scenes)) if tree else 0
        counts = Counter(n.type for n in checked(graph.nodes.values()))

        def row(layer):
            passes = sorted(p.identifier for p in checked(layer.bl_rna.properties)
                            if p.identifier.startswith("use_pass_") and p.identifier != "use_pass_cryptomatte_accurate"
                            and getattr(layer, p.identifier))
            return dict(name=layer.name, enabled=layer.use, active=context["active_layer"] == layer.name,
                        material_override=_ref(layer.material_override), passes=passes, aovs=len(layer.aovs))

        return dict(context, **_page(list(scene.view_layers), offset, limit, row), scene_users=owners,
                    engine=render.engine, device=render.compositor_device, precision=render.compositor_precision,
                    resolution=[render.resolution_x, render.resolution_y], percentage=render.resolution_percentage,
                    view_transform=scene.view_settings.view_transform, group_instances=counts["GROUP"],
                    layer_nodes=counts["R_LAYERS"], file_nodes=counts["OUTPUT_FILE"], viewers=counts["VIEWER"])
    return read


def compositor_nodes(*, scene_uid=None, node_type=None, group_uid=None, check_files=False,
                     max_depth=8, offset=0, limit=20):
    """分页列出合成节点与组实例路径。node_type 按 RNA type 过滤，group_uid 仅匹配引用该组的节点。

    path 为所在树的组节点名数组。组节点的 instance_path 可用于下钻。R_LAYERS 核对实际来源场景和视图层。
    connection 和 file_connection 分别为到主结果、文件输入的结构关系，与场景合成开关分开。
    IMAGE 节点列出输入文件名和缓存状态。check_files 可检查文件元数据，不加载图片。
    """
    options(scene_uid, max_depth, offset, limit)
    if type(check_files) is not bool:
        _invalid("check_files", "需要布尔值")
    if node_type is not None:
        _text("node_type", node_type)
    if group_uid is not None:
        _validate_uid("group_uid", group_uid)

    def read():
        bpy, _, graph, context = inspect(scene_uid, max_depth)
        rows, groups, images = [], Counter(), {}
        for (path, _), node in checked(graph.nodes.items()):
            group = node.node_tree if node.type == "GROUP" else None
            if group is not None:
                groups[group.session_uid] += 1
            if ((node_type is None or node.type == node_type)
                    and (group_uid is None or _uid(group) == group_uid)):
                rows.append((path, node, group))

        def row(item):
            path, node, group = item
            sockets = list(chain(node.inputs, node.outputs))
            image = node.image if node.type == "IMAGE" else None
            if image and image.session_uid not in images:
                info = _image_info(bpy, image, check_files, 0, 5)
                images[image.session_uid] = dict(info, has_data=image.has_data)
            return dict(name=node.name, label=node.label, type=node.type, path=list(path),
                        image=images.get(_uid(image)),
                        tree=_ref(graph.trees[path]), mute=node.mute, inputs=len(node.inputs),
                        outputs=len(node.outputs), bypass=len(node.internal_links),
                        active_output=getattr(node, "is_active_output", None),
                        connection=graph.status(path, sockets),
                        file_connection=graph.status(path, sockets, graph.file_rank),
                        group=describe(group), instances=groups[_uid(group)] if group else None,
                        instance_path=[*path, node.name] if group else None,
                        source=layer_source(node) if node.type == "R_LAYERS" else None)

        return dict(context, **_page(rows, offset, limit, row), groups=len(groups),
                    group_instances=sum(groups.values()), check_files=check_files)
    return read


def compositor_sockets(*, node, scene_uid=None, path=(), direction="BOTH", identifier=None,
                       max_depth=8, offset=0, limit=20):
    """按组实例路径、节点名和可选插口标识符分页检查合成链接。根路径为空数组。

    direction 支持 INPUT、OUTPUT、BOTH。LINK 为树内连线，INTERFACE 为组边界，BYPASS 为静音旁路。
    connection 指向主结果，file_connection 指向文件分支。二者均只描述结构可达性。
    default 仅列数值、向量和颜色等保存值，不代表上游连接后的运行值。
    """
    if scene_uid is not None:
        _validate_uid("scene_uid", scene_uid)
    path = socket_options(path, node, direction, identifier, max_depth, offset, limit)

    def read():
        _, _, graph, context = inspect(scene_uid, max_depth)
        page = socket_page(graph, path, node, direction, identifier, offset, limit, graph.file_rank)
        context["root"] = context["tree"]
        return {**context, **page}
    return read
