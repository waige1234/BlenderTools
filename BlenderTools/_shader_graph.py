"""按实例展开原始着色树，反向追踪结构连接。指针只在当前调用内使用。"""

from collections import defaultdict, deque

from ._core import QueryError, checked, check_time
from ._exchange_materials import _key


def walk(tree, max_depth, warnings):
    """只拦截当前祖先环。相同树可经不同组节点重复出现。"""
    if tree is None:
        return
    queue = deque([((), tree, frozenset())])
    while queue:
        check_time()
        path, current, parents = queue.popleft()
        parents = parents | {_key(current)}
        for node in checked(current.nodes):
            yield path, current, node
            if node.type != "GROUP":
                continue
            child = node.node_tree
            if child is None or child.is_missing:
                warnings.add("MISSING_NODE_GROUP")
            elif _key(child) in parents:
                warnings.add("GROUP_CYCLE")
            elif len(path) >= max_depth:
                warnings.add("DEPTH_LIMIT")
            else:
                queue.append((path+(node.name,), child, parents))


def enabled(socket):
    return socket.enabled and not socket.is_unavailable


def pin(path, socket):
    return path, _key(socket)


def endpoint(path, socket):
    return dict(path=list(path), node=socket.node.name, name=socket.name,
                direction="OUTPUT" if socket.is_output else "INPUT", identifier=socket.identifier)


def _index(sockets):
    result = {}
    for s in checked(sockets):
        if s.bl_idname != "NodeSocketVirtual":
            result.setdefault(s.identifier, []).append(s)
    return result


class Graph:
    """每个插口都有独立可达状态。组边界只连接相同标识符，静音节点只走内部旁路。"""

    def __init__(self, tree, depth, target, *, shader_output="OUTPUT_MATERIAL"):
        self.nodes = {}
        self.trees = {}
        self.warnings = set()
        self.peers = defaultdict(list)
        self.parents = defaultdict(list)
        self.links = self.invalid = self.muted = self.disabled = 0
        self.sockets = 0
        outputs, expanded, active_groups = [], set(), defaultdict(int)
        root_type = "GROUP_OUTPUT" if target == "COMPOSITOR" else shader_output
        for path, current, node in walk(tree, depth, self.warnings):
            self.nodes[path, node.name] = node
            self.trees[path] = current
            self.sockets += len(node.inputs) + len(node.outputs)
            if len(self.nodes) > 20000 or self.sockets > 100000:
                raise QueryError("GRAPH_LIMIT", "节点或插口展开量过大，请减小 max_depth")
            if node.type == "GROUP" and not node.mute and node.outputs:
                expanded.add(path+(node.name,))
            if path and node.type == "GROUP_OUTPUT" and node.is_active_output:
                active_groups[path] += 1
            if not path and node.type == root_type and node.is_active_output:
                outputs.append(node)
        for path in checked(expanded):
            if path in self.trees and active_groups[path] != 1:
                self.warnings.add("GROUP_OUTPUT_UNRESOLVED")
            elif path not in self.trees and len(path) <= depth:
                self.warnings.add("GROUP_NOT_EXPANDED")
        for path, current in checked(self.trees.items()):
            for link in checked(current.links):
                self.links += 1
                if self.links > 100000:
                    raise QueryError("GRAPH_LIMIT", "链接展开量过大，请减小 max_depth")
                a, b = link.from_socket, link.to_socket
                state = "CONNECTED"
                if not link.is_valid:
                    self.invalid += 1
                    state = "INVALID"
                elif link.is_muted:
                    self.muted += 1
                    state = "MUTED"
                elif not enabled(a) or not enabled(b):
                    self.disabled += 1
                    state = "DISABLED"
                self.connect(path, a, path, b, "LINK", state)
        for (path, _), node in checked(self.nodes.items()):
            self.expand(path, node)

        if target == "COMPOSITOR":
            chosen = outputs
        else:
            # 专用输出优先于通用输出。
            chosen = [n for n in outputs if n.target == target] or [n for n in outputs if n.target == "ALL"]
        if len(chosen) != 1:
            self.warnings.add("AMBIGUOUS_OUTPUT" if chosen else "NO_OUTPUT")
        self.output = chosen[0].name if len(chosen) == 1 else None
        seeds = []
        for node in chosen:
            sockets = [s for s in checked(node.inputs) if enabled(s)]
            if target == "COMPOSITOR":
                sockets = [s for s in sockets if s.type == "RGBA"][:1]
                if not sockets:
                    self.warnings.add("NO_IMAGE_OUTPUT")
            seeds.extend(pin((), s) for s in sockets)
        self.seeds = set(seeds)
        self.rank = self.trace(seeds, 2 if self.output else 1)

    def trace(self, seeds, strength=2):
        """按一组输出反向遍历。合成主结果和文件分支分别求可达性。"""
        rank = {}
        queue = deque((key, strength) for key in seeds)
        while queue:
            check_time()
            key, value = queue.popleft()
            if rank.get(key, 0) >= value:
                continue
            rank[key] = value
            for source, strength in checked(self.parents.get(key, ())):
                queue.append((source, min(value, strength)))
        return rank

    def connect(self, path, a, other, b, kind, state="CONNECTED"):
        x, y = pin(path, a), pin(other, b)
        if state == "CONNECTED":
            if enabled(a) and enabled(b):
                self.parents[y].append((x, 2))
            else:
                state = "DISABLED"
        self.peers[x].append((kind, state, other, b))
        self.peers[y].append((kind, state, path, a))

    def boundary(self, path, outputs, other, inputs):
        left, right = _index(outputs), _index(inputs)
        for name in checked(sorted(left.keys() | right.keys())):
            a, b = left.get(name, []), right.get(name, [])
            if not name or len(a) != 1 or len(b) != 1:
                self.warnings.add("INTERFACE_MISMATCH")
                continue
            self.connect(path, a[0], other, b[0], "INTERFACE")

    def expand(self, path, node):
        if node.mute:
            for link in checked(node.internal_links):
                self.connect(path, link.from_socket, path, link.to_socket, "BYPASS")
            return
        if node.type == "GROUP":
            return
        if path and node.type in ("GROUP_OUTPUT", "GROUP_INPUT"):
            parent = self.nodes[path[:-1], path[-1]]
            if parent.mute:
                return
            if node.type == "GROUP_INPUT":
                self.boundary(path[:-1], parent.inputs, path, node.outputs)
            elif node.is_active_output:
                self.boundary(path, node.inputs, path[:-1], parent.outputs)
            return
        # 普通多输出节点或动态混合只报告可能相关。通过中间结点避免输入×输出展开。
        hub = (path, node.name)
        strength = 1 if len(node.outputs) > 1 or node.type in {"MIX", "MIX_SHADER", "MIX_RGB"} else 2
        for socket in checked(node.outputs):
            if enabled(socket):
                self.parents[pin(path, socket)].append((hub, strength))
        for socket in checked(node.inputs):
            if enabled(socket):
                self.parents[hub].append((pin(path, socket), 2))

    def status(self, path, sockets, rank=None):
        rank = self.rank if rank is None else rank
        value = max((rank.get(pin(path, s), 0) for s in checked(sockets)), default=0)
        return ("UNKNOWN" if self.warnings else "UNUSED", "POSSIBLE", "OUTPUT")[value]

    def summary(self):
        return dict(nodes=len(self.nodes), sockets=self.sockets, links=self.links,
                    invalid_links=self.invalid, muted_links=self.muted, disabled_links=self.disabled,
                    output=self.output, warnings=sorted(self.warnings), complete=not self.warnings)
