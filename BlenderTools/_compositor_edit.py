"""场景级合成连接事务。临时组按实例路径持有，恢复记录只含普通数据。"""

from copy import deepcopy
import os
from secrets import token_hex

from . import _compositor_paths as paths
from ._compositor import available, inspect
from ._core import QueryError, check_time, checked, recovery_scope
from ._material_edit import _inspect, _socket
from ._material_state import _tree, defaults, link_key, links, local
from ._materials import resolve
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _uid
from ._shader_graph import pin
from ._shaders import _text


def _group(bpy, uid):
    return resolve(bpy.data.node_groups, uid, "TREE")


def _guard(originals, copies=(), *, session=True):
    bpy, scene, layer = _host()
    local(scene)
    r = scene.render
    owners = [(s.session_uid, _uid(s.compositing_node_group)) for s in checked(bpy.data.scenes)]
    layers = [(v.name, v.use, _uid(v.material_override)) for v in checked(scene.view_layers)]
    groups = []
    for uid in checked([*originals, *copies]):
        tree = _group(bpy, uid)
        groups.append((_tree(tree), [(l.is_muted, l.is_valid) for l in checked(tree.links)]))
    return digest((os.getpid() if session else None, bpy.data.filepath, _uid(scene), layer.name, owners, layers,
                   scene.frame_current, scene.frame_subframe, _uid(scene.camera), r.filepath,
                   r.image_settings.file_format, r.image_settings.color_mode, r.image_settings.color_depth,
                   r.use_file_extension, r.engine, r.use_compositing, r.use_multiview, r.use_sequencer,
                   scene.sequence_editor is not None, r.use_single_layer, r.compositor_device,
                   r.compositor_precision, r.resolution_x, r.resolution_y, r.resolution_percentage, groups))


def _safe(graph, context):
    if (graph.warnings or graph.muted or graph.disabled or graph.invalid or context["risks"]
            or not context["use_compositing"]):
        raise QueryError("UNSAFE_GRAPH", "需要完整有效的合成树、唯一主图且无序列编辑器干预",
                         graph=graph.summary(), risks=context["risks"])


def _branches(graph, target, layout):
    required = {target} | {tuple(row["path"]) for row in layout["branches"]}
    copies = sorted({p[:i] for p in required for i in range(len(p)+1)}, key=lambda p: (len(p), p))
    if len(copies) > 64:
        raise QueryError("GRAPH_LIMIT", "合成树副本超出 64 个")
    return [dict(path=list(p), uid=_uid(graph.trees[p]), users=graph.trees[p].users) for p in copies]


class CompositorPlan:
    def __init__(self, spec):
        self.spec = spec

    def inspect_target(self):
        spec = self.spec
        bpy, scene, graph, context = inspect(spec["scene_uid"], 8)
        if not context["current"] or _uid(scene.compositing_node_group) != spec["tree_uid"]:
            raise QueryError("IDENTITY_MISMATCH", "需要当前场景与匹配的合成根树 UID")
        _safe(graph, context)
        path = tuple(spec["path"])
        if path not in graph.trees:
            raise QueryError("NOT_FOUND", "没有对应的合成组实例")
        tree = graph.trees[path]
        old = _inspect(tree, spec)
        target = _socket(tree, spec, False)
        if not available(graph, path, target.node):
            raise QueryError("UNSAFE_SOCKET", "目标实例路径已静音")
        if spec["replacement"] is None and pin(path, target) in graph.seeds:
            raise QueryError("UNSAFE_SOCKET", "不能断开主图")
        layout = paths.layout(bpy, scene, graph, spec["output_dir"])
        originals = sorted({_uid(t) for t in graph.trees.values()})
        plan = dict(args=spec, ready=old != spec["replacement"], original=old,
                    change="DISCONNECT" if spec["replacement"] is None else "REPLACE",
                    connection=graph.status(path, [target]), file_connection=graph.status(path, [target], graph.file_rank),
                    scene_users=sum(s.compositing_node_group == graph.trees[()] for s in bpy.data.scenes),
                    copies=_branches(graph, path, layout), output=layout, originals=originals, guard=_guard(originals))
        return plan, bpy, scene, graph

    def __call__(self):
        return self.inspect_target()[0]


def plan_compositor_edit(*, scene_uid, tree_uid, node, identifier, replacement, output_dir, path=()):
    """只读预检当前场景合成树一条已有输入。tree_uid 为根树，path 为至多八层组实例名。

    replacement 为同树输出的 node 与 identifier，或 None 断链。主图不能断开。
    output_dir 为现有父目录下全新的绝对目录。仅普通单视图 PNG 静帧。预检不创建目录。
    model 复制根树、目标及所有文件输出所在路径，独占目录，不渲染。restore_model 保留已有文件。
    """
    _validate_uid("scene_uid", scene_uid)
    _validate_uid("tree_uid", tree_uid)
    _text("node", node)
    _text("identifier", identifier)
    _text("output_dir", output_dir)
    if type(path) not in (list, tuple) or len(path) > 8:
        _invalid("path", "需要至多八层的组节点名列表")
    for part in path:
        _text("path", part)
    if replacement is not None:
        if type(replacement) is not dict or set(replacement) != {"node", "identifier"}:
            _invalid("replacement", "须为 None 或同树输出的 node 和 identifier")
        for k, v in replacement.items():
            _text(k, v)
        replacement = replacement.copy()
    return CompositorPlan(dict(action="COMPOSITOR_EDIT", scene_uid=scene_uid, tree_uid=tree_uid,
                               path=list(path), node=node, identifier=identifier, replacement=replacement,
                               output_dir=output_dir))


def _match(ok):
    if not ok:
        raise QueryError("CHANGE_MISMATCH", "合成树副本、非目标连接或输出路径与计划不符")


def _copy_outputs(graph, plan, record):
    layout = record["layout"]
    copies = {}
    for item in checked(plan["copies"]):
        path = tuple(item["path"])
        tree = graph.trees[path].copy()
        record["copies"].append(_uid(tree))
        copies[path] = tree
        if tree.use_fake_user:
            tree.use_fake_user = False
        if path:
            copies[path[:-1]].nodes[path[-1]].node_tree = tree
    for row in checked(layout["branches"]):
        node = copies[tuple(row["path"])].nodes[row["node"]]
        node.directory = layout["directory"]
        node.file_name = row["prefix"]

    return copies


def _verify_copies(graph, copies, target=None, expected=None):
    for path, copy in checked(copies.items()):
        original = graph.trees[path]
        _match(defaults(copy) == defaults(original))
        _match(links(copy) == (sorted(expected) if path == target else links(original)))
        for node in checked(original.nodes):
            if node.type == "GROUP":
                _match(copy.nodes[node.name].node_tree == copies.get((*path, node.name), node.node_tree))
    return copies[()]


def _stage(graph, plan, record):
    spec = plan["args"]
    copies = _copy_outputs(graph, plan, record)
    target = tuple(spec["path"])
    tree = copies[target]
    sock = _socket(tree, spec, False)
    expected = links(graph.trees[target])
    old = sock.links[0]
    expected.remove(link_key(old))
    tree.links.remove(old)
    if spec["replacement"]:
        source = _socket(tree, spec["replacement"], True)
        expected.append((source.node.name, source.identifier, sock.node.name, sock.identifier))
        tree.links.new(source, sock)
    return _verify_copies(graph, copies, target, expected)


def _readback(graph, spec, layout):
    path = tuple(spec["path"])
    sock = _socket(graph.trees[path], spec, False)
    incoming = list(sock.links)
    _match(len(incoming) == int(spec["replacement"] is not None))
    applied = None
    if incoming:
        link = incoming[0]
        applied = dict(node=link.from_node.name, identifier=link.from_socket.identifier)
    _match(applied == spec["replacement"])
    for item in checked(layout["branches"]):
        node = graph.nodes[tuple(item["path"]), item["node"]]
        _match(node.directory == layout["directory"] and node.file_name == item["prefix"])
    return applied


def _refresh():
    _host()[2].update()


def _check(record):
    try:
        paths.verify(record["layout"], record["stamp"])
        if _guard(record["originals"], record["copies"]) == record["expected"]:
            return
    except Exception as error:
        if isinstance(error, QueryError) and error.code == "TIMEOUT":
            raise
    raise QueryError("RESTORE_CONFLICT", "源树、副本、场景或隔离目录已变化，未覆盖外部修改",
                     restored=False, recovery_started=False)


def _restore_tree(record):
    bpy, scene, layer = _host()
    if record["bound"]:
        if record["copies"]:
            scene.compositing_node_group = _group(bpy, record["spec"]["tree_uid"])
        scene.render.filepath = record["filepath"]
    for uid in record["copies"]:
        tree = _group(bpy, uid)
        _match(tree.users == 0)
        bpy.data.node_groups.remove(tree, do_unlink=False)
    layer.update()
    _match(_guard(record["originals"]) == record["before"])


def _rollback(record):
    _restore_tree(record)
    paths.release(record["layout"], record["stamp"])
    return dict(tree_uid=record["spec"]["tree_uid"], guard=record["before"])


def restore(record):
    _check(record)
    check_time()
    with recovery_scope():
        try:
            return _rollback(record)
        except (Exception, KeyboardInterrupt) as error:
            raise QueryError("RESTORE_FAILED", "恢复中断，请核对合成树和独立目录",
                             restored=False, recovery_started=True) from error


def execute(run, supplied, keep, pending):
    plan, bpy, scene, graph = run.inspect_target()
    if digest(plan) != digest(supplied):
        raise QueryError("STALE_PLAN", "计划或合成现场已变化，请重新预检")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE", "输入已采用该来源")
    spec, layout = plan["args"], plan["output"]
    record = dict(kind="compositor", spec=dict(spec, uid=spec["scene_uid"]), before=plan["guard"],
                  filepath=scene.render.filepath, originals=plan["originals"], copies=[], bound=False, layout=layout)
    token = token_hex(16)
    check_time()
    record["stamp"] = paths.reserve(layout)
    try:
        root = _stage(graph, plan, record)
        check_time()
        with recovery_scope():
            record["bound"] = True
            scene.compositing_node_group = root
            scene.render.filepath = layout["main"]
            record["expected"] = _guard(record["originals"], record["copies"])
        _refresh()
        _check(record)
        _, current, edited, context = inspect(spec["scene_uid"], 8)
        _safe(edited, context)
        _match(current.compositing_node_group == root and current.render.filepath == layout["main"])
        _match(all(_group(bpy, uid).users == 1 for uid in record["copies"]))
        result = dict(uid=spec["scene_uid"], action=spec["action"], original=plan["original"],
                      applied=_readback(edited, spec, layout), copies=record["copies"], output=layout,
                      protected_verified=True, restored=False, recovery=None)
        check_time()
        if keep:
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except (Exception, KeyboardInterrupt) as error:
        reason = error.code if isinstance(error, QueryError) else (
            "CANCELLED" if isinstance(error, KeyboardInterrupt) else "CHANGE_FAILED")
        with recovery_scope():
            if "expected" in record:
                try:
                    _check(record)
                except QueryError as conflict:
                    pending[token] = deepcopy(record)
                    raise QueryError("RESTORE_CONFLICT", "有外部变化，已保留恢复凭据", recovery=token,
                                     cause=reason, restored=False, recovery_started=False) from conflict
            try:
                _rollback(record)
            except (Exception, KeyboardInterrupt) as failed:
                raise QueryError("RESTORE_FAILED", "调整中断，恢复未能确认", restored=False,
                                 recovery_started=True, cause=reason) from failed
        raise QueryError(reason, "合成调整中断，已核实恢复", restored=True) from error
    with recovery_scope():
        try:
            restore(record)
        except QueryError as conflict:
            if conflict.code == "RESTORE_CONFLICT":
                pending[token] = deepcopy(record)
                conflict.details["recovery"] = token
            raise
    result["restored"] = True
    return result
