"""基础网格雕刻属性的预检、单列变更与独立副本恢复。"""

from dataclasses import dataclass, replace
from struct import pack, unpack

from ._core import QueryError, check_time, checked, recovery_scope
from ._data_edit import DataEdit, context_id, identity, owners
from ._mesh_data import snapshot
from ._plans import _validate_uid, digest, measure, resolve
from ._queries import _context, _host, _invalid
from ._repair import _blockers
from ._sculpt import _ATTRIBUTES, read_attributes
from ._sculpt_state import inspect_state, owner_state


_TARGETS = {"MASK": (".sculpt_mask", ".hide_vert", 0.0),
            "FACE_SET": (".sculpt_face_set", ".hide_poly", 1)}


def _signature(mesh):
    # 挂接副本后原件可能只剩其他对象引用。两侧都须先排除新的雕刻依赖。
    bpy, _, _ = _host()
    blockers = owner_state(bpy, mesh, 1)["blockers"]
    if blockers:
        raise QueryError("RESTORE_CONFLICT", "网格使用者的雕刻状态发生变化", blockers=blockers)
    return snapshot(mesh).signature()


_TRANSACTION = DataEdit("meshes", resolve, measure, _signature)
restore = _TRANSACTION.restore


def propose(spec, attrs, size):
    """按同域隐藏标记检查全体索引。内部保留预期整列，预检只回传有限样本。"""
    name, hide, default = _TARGETS[spec["attribute"]]
    domain, _, _ = _ATTRIBUTES[name]
    indices, value, limit = spec["indices"], spec["value"], spec["limit"]
    if indices[-1] >= size:
        raise QueryError("INDEX_OUT_OF_RANGE", "索引超出目标域", domain=domain, total=size)
    column, flags = attrs[name], attrs[hide]
    hidden = [i for i in checked(indices) if flags is not None and flags[i]]
    create = column is None and spec["create"]
    blockers = []
    if column is None and not create:
        blockers.append("MISSING_ATTRIBUTE")
    if hidden and not spec["include_hidden"]:
        blockers.append("HIDDEN_ELEMENTS")
    mask = attrs[".sculpt_mask"]
    if mask is not None and any(not 0 <= x <= 1 for x in checked(mask)):
        blockers.append("INVALID_MASK")
    changed = [i for i in checked(indices) if (column[i] if column is not None else default) != value]
    details = dict(attribute=spec["attribute"], layer=name, domain=domain, total=size,
                   present=column is not None, create_layer=create, requested_count=len(indices),
                   hidden_count=len(hidden), hidden_indices=hidden[:limit],
                   hidden_truncated=len(hidden) > limit, changed_count=len(changed),
                   changed_indices=changed[:limit], changed_truncated=len(changed) > limit)
    if blockers:
        return details, blockers, None
    expected = list(column) if column is not None else [default] * size
    for i in checked(changed):
        expected[i] = value
    return details, blockers, tuple(expected)


@dataclass
class SculptPlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        bpy, scene, layer, obj, _ = resolve(spec)
        mesh, limit = obj.data, spec["limit"]
        state = inspect_state(bpy, obj, limit)
        plan = dict(_context(scene, obj, "ORIGINAL"), **state, target=obj.name, args=spec,
                    action=spec["action"], status="BLOCKED", ready=False)
        if state["blockers"]:
            return plan, None, None, None

        name = _TARGETS[spec["attribute"]][0]
        size = len(getattr(mesh, _ATTRIBUTES[name][2]))
        details, blockers, expected = propose(spec, read_attributes(mesh), size)
        data = snapshot(mesh)
        blockers.extend(_blockers(bpy, obj, data, False))
        record = dict(kind="sculpt", spec=spec, context=context_id(bpy, scene, layer, obj),
                      source=identity(mesh), source_id=data.signature(), owners=owners(bpy, mesh),
                      users=mesh.users)
        record["before"] = measure(bpy, layer, obj)
        _TRANSACTION._check(record, False)
        change = details["create_layer"] or details["changed_count"]
        status = "BLOCKED" if blockers else "READY" if change else "NO_CHANGE"
        plan.update(details, blockers=blockers, ready=status == "READY", status=status,
                    original=data.counts(), before=record["before"], guard=digest(record),
                    unsupported=data.unsupported[:limit], unsupported_total=len(data.unsupported))
        return plan, record, data, expected


def plan_sculpt_edit(*, uid, attribute, indices, value, include_hidden=False, create=False, limit=10):
    """预检对象模式基础网格的单列赋值。MASK 按点写 0 到 1，FACE_SET 按面写正整数。

    indices 为 1 到 10000 个互异的零基索引。默认拒绝涉及同域隐藏元素的整批操作。
    include_hidden=True 可包含隐藏元素。缺层须 create=True，未选点默认 0，未选面默认 1。
    任一使用者处于非对象模式、动态拓扑或有多级细分时禁止写入。limit 限制证据样本。
    仅 ready=True 可交给 model，目标将使用独立副本，其他共享对象保留原件。
    """
    _validate_uid("uid", uid)
    if type(attribute) is not str or attribute not in _TARGETS:
        _invalid("attribute", "仅支持 MASK 或 FACE_SET")
    if (type(indices) not in (list, tuple) or not 1 <= len(indices) <= 10000
            or any(type(i) is not int or not 0 <= i < 2**31 for i in indices)
            or len(set(indices)) != len(indices)):
        _invalid("indices", "需要 1 到 10000 个互异的非负 32 位有符号整数")
    if attribute == "MASK":
        if type(value) not in (int, float) or not 0 <= value <= 1:
            _invalid("value", "MASK 需要 0 到 1 之间的有限数值")
        value = unpack("!f", pack("!f", value))[0]
    elif type(value) is not int or not 1 <= value < 2**31:
        _invalid("value", "FACE_SET 需要正的 32 位有符号整数")
    for name, flag in (("include_hidden", include_hidden), ("create", create)):
        if type(flag) is not bool:
            _invalid(name, "须为布尔值")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    return SculptPlan(dict(action="SCULPT_EDIT", uid=uid, attribute=attribute, indices=sorted(indices),
                           value=value, create=create, include_hidden=include_hidden, limit=limit))


def _attach(obj, mesh):
    obj.data = mesh


def execute(request, supplied, keep, pending):
    plan, record, data, expected = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "雕刻属性预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "SCULPT_BLOCKED",
                         "没有可执行的雕刻属性变更，请核对预检结果", status=plan["status"])

    def prepare(copy):
        if snapshot(copy).signature() != record["source_id"]:
            raise QueryError("ATTRIBUTE_MISMATCH", "写入前副本与原始网格不一致")
        name = plan["layer"]
        domain, kind, _ = _ATTRIBUTES[name]
        layers = {**data.layers, name: (domain, kind, expected)}
        wanted = replace(data, layers=layers).signature()
        check_time()
        # 写入至验证之间不中断。超时由事务在挂接前检查，按已核实的指纹回收副本。
        with recovery_scope():
            if plan["create_layer"]:
                column = copy.attributes.new(name=name, type=kind, domain=domain)
                if column.name != name or column.domain != domain or column.data_type != kind:
                    raise QueryError("ATTRIBUTE_MISMATCH", "新属性名称、域或类型不符")
                column.data.foreach_set("value", expected)
                if data.meta["active"] is not None:
                    copy.attributes.active_index = copy.attributes.find(data.meta["active"])
            else:
                column = copy.attributes[name]
                for i in record["spec"]["indices"]:
                    if column.data[i].value != expected[i]:
                        column.data[i].value = expected[i]
            copy.update()
            if snapshot(copy).signature() != wanted:
                raise QueryError("ATTRIBUTE_MISMATCH", "雕刻属性写回或其余受保护数据与预期不符")
        return wanted, {k: plan[k] for k in ("attribute", "layer", "domain", "create_layer",
                                              "changed_count", "changed_indices", "changed_truncated")}

    return _TRANSACTION.execute(plan, record, keep, pending, prepare, _attach, preserve_geometry=True)
