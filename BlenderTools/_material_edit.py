"""单个对象槽、单条着色输入链接的预检和局部修改。"""

from copy import deepcopy
from secrets import token_hex

from ._core import QueryError, check_time, checked, recovery_scope
from ._material_state import defaults, graph, link_key, links, locate, snapshot
from ._materials import describe, material_users, resolve
from ._plans import _validate_uid, digest
from ._queries import _invalid, _uid
from ._shader_graph import enabled
from ._shaders import _text


def _socket(tree, ref, output):
    node = tree.nodes.get(ref["node"])
    if node is None:
        raise QueryError("NOT_FOUND", "指定实例中找不到节点")
    sockets = node.outputs if output else node.inputs
    items = [s for s in checked(sockets) if s.identifier == ref["identifier"]]
    if len(items) != 1:
        raise QueryError("NOT_FOUND", "插口标识符不能唯一定位")
    s = items[0]
    if (node.mute or not enabled(s) or s.is_multi_input or s.bl_idname == "NodeSocketVirtual"
            or node.type == "REROUTE"):
        raise QueryError("UNSAFE_SOCKET", "不支持静音、禁用、多输入、虚拟或转接插口")
    return s


def _cycle(tree, target, source):
    # 以节点为单位保守判断，下游任何一条路径回到新来源都拒绝。
    edges = {}
    for link in checked(tree.links):
        edges.setdefault(link.from_node.name, []).append(link.to_node.name)
    todo, seen = [target], set()
    while todo:
        check_time()
        name = todo.pop()
        if name == source:
            return True
        if name not in seen:
            seen.add(name)
            todo.extend(edges.get(name, ()))
    return False


def _inspect(tree, spec):
    target = _socket(tree, spec, False)
    incoming = list(target.links)
    if len(incoming) != 1:
        raise QueryError("NOT_LINKED", "需要恰有一个现有来源的输入")
    old = incoming[0]
    previous = dict(node=old.from_node.name, identifier=old.from_socket.identifier)
    replacement = spec["replacement"]
    if replacement is not None:
        source = _socket(tree, replacement, True)
        if source.type != target.type:
            raise QueryError("TYPE_MISMATCH", "仅支持相同插口类型，不隐式转换")
        if _cycle(tree, target.node.name, source.node.name):
            raise QueryError("LINK_CYCLE", "替换可能造成循环")
        if previous != replacement and len(source.links) >= source.link_limit:
            raise QueryError("LINK_LIMIT", "新来源已达到连线数量上限")
    return previous


class MaterialPlan:
    def __init__(self, spec):
        self.spec = spec

    def __call__(self):
        spec = self.spec
        _, _, _, obj, slot = locate(spec)
        mat = slot.material
        if _uid(mat) != spec["material_uid"]:
            raise QueryError("IDENTITY_MISMATCH", "对象槽有效材质不匹配")
        g = graph(mat)
        path = tuple(spec["path"])
        tree = g.trees.get(path)
        if tree is None:
            raise QueryError("NOT_FOUND", "找不到目标组实例路径")
        previous = _inspect(tree, spec)
        ready = previous != spec["replacement"]
        users = material_users(material_uid=mat.session_uid, limit=1)()
        groups = []
        for i in range(1, len(path)+1):
            child = g.trees[path[:i]]
            instance = g.nodes[path[:i-1], path[i-1]]
            groups.append(dict(describe(child), path=list(path[:i]), mute=instance.mute,
                               instances=sum(t == child for t in checked(g.trees.values()))))
        before = dict(link=slot.link, material=describe(mat), data_users=obj.data.users,
                      effective_objects=users["effective_objects"], overridden=users["overridden"],
                      groups=groups, source=previous)
        return dict(args=spec, before=before, ready=ready, status="READY" if ready else "NO_CHANGE",
                    change="DISCONNECT" if spec["replacement"] is None else "REPLACE",
                    copies=1+len(path) if ready else 0, hidden_slot_check=slot.link == "DATA",
                    guard=snapshot(spec))


def plan_material_edit(*, uid, slot, material_uid, node, identifier, replacement, path=()):
    """预检单一网格对象槽的材质输入链接。path 是根至目标的组节点名列表，最多 8 层。

    node 和 identifier 指已连线的输入，replacement 明确传 None 表示断链，或传同树输出
    {"node": 名称, "identifier": 标识符}。只复制材质及指定路径上的组，其他组、图像仍共享。
    DATA 槽需在写入时检查隐藏的 OBJECT 引用。将完整 data 交给 model，默认预演后恢复。
    """
    _validate_uid("uid", uid)
    _validate_uid("material_uid", material_uid)
    if type(slot) is not int or not 0 <= slot < 32767:
        _invalid("slot", "需要零基材质槽号")
    if type(path) not in (list, tuple) or len(path) > 8:
        _invalid("path", "需要至多八层的组节点名列表")
    for part in path:
        _text("path", part)
    _text("node", node)
    _text("identifier", identifier)
    if replacement is not None:
        if type(replacement) is not dict or set(replacement) != {"node", "identifier"}:
            _invalid("replacement", "须为 None 或同树输出的 node 和 identifier")
        for k, v in replacement.items():
            _text(k, v)
        replacement = replacement.copy()
    return MaterialPlan(dict(action="MATERIAL_EDIT", uid=uid, slot=slot, material_uid=material_uid,
                             path=list(path), node=node, identifier=identifier, replacement=replacement))


def _match(value):
    if not value:
        raise QueryError("CHANGE_MISMATCH", "材质副本与预期不符")


def _prepare(mat, spec, copies):
    duplicate = mat.copy()
    copies.append(duplicate.session_uid)
    tree = duplicate.node_tree
    original = mat.node_tree
    _match(tree != original)
    for name in spec["path"]:
        instance = tree.nodes[name]
        original = original.nodes[name].node_tree
        _match(instance.node_tree == original)
        child = original.copy()
        copies.append(child.session_uid)
        instance.node_tree = child
        _match(instance.node_tree == child and child != original)
        tree = child
    target = _socket(tree, spec, False)
    old, = target.links
    expected = links(tree)
    expected.remove(link_key(old))
    tree.links.remove(old)
    ref = spec["replacement"]
    if ref:
        source = _socket(tree, ref, True)
        tree.links.new(source, target, verify_limits=False)
        expected.append((ref["node"], ref["identifier"], spec["node"], spec["identifier"]))
    _match(links(tree) == sorted(expected))
    return duplicate


def _verify(mat, duplicate, spec, copies, before):
    original, edited = graph(mat), graph(duplicate)
    path = tuple(spec["path"])
    _match(original.trees.keys() == edited.trees.keys() and original.nodes.keys() == edited.nodes.keys())
    for p, tree in checked(original.trees.items()):
        other = edited.trees[p]
        if p != path[:len(p)]:
            _match(tree == other)
            continue
        _match(other != tree and (not p or other.session_uid == copies[len(p)]))
        expected = links(tree)
        if p == path:
            tail = spec["node"], spec["identifier"]
            old = before["source"]
            expected.remove((old["node"], old["identifier"], *tail))
            ref = spec["replacement"]
            if ref:
                expected.append((ref["node"], ref["identifier"], *tail))
        _match(links(other) == sorted(expected) and defaults(tree) == defaults(other))


def _remove(bpy, copies):
    for i, uid in enumerate(copies):
        blocks = bpy.data.node_groups if i else bpy.data.materials
        item = resolve(blocks, uid, "COPY")
        _match(not item.users and not item.use_fake_user)
        blocks.remove(item, do_unlink=False)


def _rollback(record):
    spec, copies = record["spec"], record["copies"]
    bpy, _, layer, _, slot = locate(spec)
    bound = record["binding"] and slot.link == "OBJECT" and _uid(slot.material) == copies[0]
    if "expected" in record:
        _match(bound)
    if bound:
        if record["before"]["link"] == "DATA":
            slot.material = None
            slot.link = "DATA"
        else:
            slot.material = resolve(bpy.data.materials, spec["material_uid"], "MATERIAL")
    elif record["binding"] and record["before"]["link"] == "DATA":
        # 切换归属后尚未完成赋值就被中断。保留显露的隐藏引用。
        slot.link = "DATA"
    _remove(bpy, copies)
    layer.update()
    if snapshot(spec) != record["baseline"]:
        raise QueryError("RESTORE_FAILED", "材质槽、引用或节点树未恢复")
    return record["before"]


def _check(record):
    try:
        if snapshot(record["spec"], record["copies"]) == record["expected"]:
            return
    except Exception as exc:
        if isinstance(exc, QueryError) and exc.code == "TIMEOUT":
            raise
    raise QueryError("RESTORE_CONFLICT", "材质、槽位、节点树或使用者已变化，未执行恢复",
                     restored=False, recovery_started=False)


def restore(record):
    _check(record)
    check_time()
    with recovery_scope():
        try:
            return _rollback(record)
        except Exception as exc:
            raise QueryError("RESTORE_FAILED", "恢复已开始，请检查材质槽和副本", restored=False,
                             recovery_started=True, copies=record["copies"]) from exc


def execute(run, supplied, keep, pending):
    plan = run()
    if digest(plan) != digest(supplied):
        raise QueryError("STALE_PLAN", "材质预检已变化")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE", "输入已连接到指定输出")
    spec, before = plan["args"], plan["before"]
    bpy, _, layer, _, slot = locate(spec)
    copies = []
    record = dict(kind="material", spec=spec, before=before, copies=copies, binding=False, baseline=plan["guard"])
    check_time()
    try:
        with recovery_scope():
            original = slot.material
            duplicate = _prepare(original, spec, copies)
            _verify(original, duplicate, spec, copies, before)
            record["binding"] = True
            if slot.link == "DATA":
                slot.link = "OBJECT"
                if slot.material is not None:
                    slot.link = "DATA"
                    raise QueryError("HIDDEN_SLOT", "原数据槽下已有对象级引用，拒绝覆盖")
            slot.material = duplicate
            _match(slot.link == "OBJECT" and slot.material == duplicate)
            _match(duplicate.users == 1)
            for uid in copies[1:]:
                _match(resolve(bpy.data.node_groups, uid, "COPY").users == 1)
            record["expected"] = snapshot(spec, copies)
        layer.update()
        _check(record)
        after = dict(link="OBJECT", material_uid=copies[0], group_uids=copies[1:], source=spec["replacement"])
        result = dict(action=spec["action"], uid=spec["uid"], before=before, after=after,
                      restored=False, recovery=None)
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except (Exception, KeyboardInterrupt) as exc:
        reason = exc.code if isinstance(exc, QueryError) else (
            "CANCELLED" if isinstance(exc, KeyboardInterrupt) else "CHANGE_FAILED")
        with recovery_scope():
            try:
                if "expected" in record:
                    _check(record)
                _rollback(record)
            except Exception as err:
                code = err.code if isinstance(err, QueryError) else "RESTORE_FAILED"
                if code == "RESTORE_CONFLICT" and "expected" in record:
                    token = token_hex(16)
                    pending[token] = deepcopy(record)
                    raise QueryError(code, "求值后现场改变，保留恢复凭据，请先核对冲突", cause=reason,
                                     copies=copies, restored=False, recovery_started=False, recovery=token) from err
                raise QueryError("RESTORE_FAILED", "写入后无法确认恢复，请核对现场", cause=reason,
                                 copies=copies, restored=False) from err
        raise QueryError(reason, "材质调整未完成，已核实恢复", restored=True) from exc
    with recovery_scope():
        restore(record)
    result["restored"] = True
    return result
