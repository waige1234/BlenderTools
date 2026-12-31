"""在独立网格的专用权重层上规划及恢复局部倒角。"""

from dataclasses import dataclass, replace
from math import dist

from . import _bevel_prefix
from ._core import QueryError, checked, recovery_scope
from ._data_edit import DataEdit, context_id, identity, owners
from ._mesh_data import snapshot
from ._plans import (_modifier_id, _restore_active, active, digest, inspect, measure, resolve,
                     stack, static_stack_blockers)
from ._queries import _invalid
from ._repair import _blockers


def indices(values):
    if type(values) not in (list, tuple) or not 1 <= len(values) <= 4096:
        _invalid("edge_indices", "须为 1 至 4096 个原始网格的边序号")
    if any(type(i) is not int or i < 0 for i in values) or len(set(values)) != len(values):
        _invalid("edge_indices", "边序号须为互不重复的非负整数")
    return sorted(values)


def _edge_stats(mesh, data, selected):
    if selected[-1] >= len(data.edges):
        raise QueryError("INDEX_OUT_OF_RANGE", "倒角边序号越界", total=len(data.edges))
    uses = dict.fromkeys(selected, 0)
    for loop in checked(mesh.loops):
        if loop.edge_index in uses:
            uses[loop.edge_index] += 1
    ends = {v for i in selected for v in data.edges[i]}
    lengths = (dist(data.points[u], data.points[v]) for u, v in checked(data.edges)
               if u in ends or v in ends)
    return [i for i in selected if uses[i] != 2], min(lengths)


def _attribute(mesh, reserved=()):
    # 从不写入用户原有的默认或命名权重。
    stem = "BT Bevel Edge"
    name = stem
    suffix = 0
    while name in mesh.attributes or name in reserved:
        suffix += 1
        name = f"{stem}.{suffix:03d}"
    return name


@dataclass
class EdgeBevelPlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        plan = inspect(spec)
        bpy, scene, layer, obj, _ = resolve(spec)
        mesh = obj.data
        data = snapshot(mesh)
        selected = spec["edge_indices"]
        bad, minimum = _edge_stats(mesh, data, selected)
        position = spec.get("stack_position")
        reasons = _blockers(bpy, obj, data, position is not None)
        if position is not None:
            warnings = plan["render_warnings"] = []
            for reason in static_stack_blockers(obj, require_render_match=True):
                if reason in {"MODIFIER_VISIBILITY_MISMATCH", "SUBDIVISION_LEVEL_MISMATCH"}:
                    warnings.append(reason)
                else:
                    reasons.append(reason)
            index = 0 if position == "FIRST" else position
            if type(position) is int:
                plan["prefix"], blocked = _bevel_prefix.assess(obj.modifiers, index, len(selected))
                reasons.extend(blocked)
            plan["change"].update(stack_position=position, to_index=index)
        elif obj.modifiers:
            reasons.append("EXISTING_MODIFIERS")
        if bad:
            reasons.append("EDGE_FACE_COUNT")
        if not minimum:
            reasons.append("ZERO_LENGTH_EDGE")
        # 后续修改器可能引用尚未创建的命名权重。添加时同样需要避开。
        reserved = {mod.edge_weight for mod in checked(obj.modifiers) if mod.type == "BEVEL"}
        name = _attribute(mesh, reserved)
        record = dict(kind="edge_bevel", spec=spec, before=plan["before"],
                      context=context_id(bpy, scene, layer, obj), source=identity(mesh),
                      source_id=data.signature(), owners=owners(bpy, mesh), users=mesh.users)
        if position is not None:
            record.update(original=stack(obj), active=active(obj))
        plan["change"].update(limit_method="WEIGHT", edge_weight=name, edge_count=len(selected))
        plan.update(scope="EDGES", index_basis="MESH", source="ORIGINAL", ready=not reasons,
                    status="BLOCKED" if reasons else "READY", blockers=reasons,
                    invalid_edges=bad[:10], invalid_edge_count=len(bad), min_incident_length=minimum,
                    guard=digest((plan["guard"], record)))
        return plan, record, data


def _created_index(record, obj):
    """新项可能还在栈尾。只允许移除本次创建项，其他修改器必须按原有顺序完整保留。"""
    rows = stack(obj)
    index = next((i for i, row in enumerate(rows) if row[:4] == record["created"]), None)
    if index is None or rows[:index] + rows[index+1:] != record.get("original", []):
        raise QueryError("RESTORE_CONFLICT", "已有修改器、设置或顺序已改变")
    return index


def _insert_at(record, obj, position):
    index = _created_index(record, obj)
    if index != position:
        obj.modifiers.move(index, position)
    if _created_index(record, obj) != position:
        raise QueryError("CHANGE_MISMATCH", "无法把局部倒角放在指定位置")
    if record["original"]:
        _restore_active(obj, record["active"])


def _insert_first(record, obj):
    _insert_at(record, obj, 0)


class _EdgeEdit(DataEdit):
    def _detach(self, record, obj, source):
        # 先核准并移除本次创建的修改器。失败后仅在调用方再次核对通过时继续恢复。
        if "created" in record:
            index = _created_index(record, obj)
            obj.modifiers.remove(obj.modifiers[index])
            if record.get("original"):
                _restore_active(obj, record["active"])
            del record["created"]
            del record["post_context"]
        super()._detach(record, obj, source)


_EDIT = _EdgeEdit("meshes", resolve, measure, lambda mesh: snapshot(mesh).signature())
restore = _EDIT.restore


def _prepare(copy, data, name, values):
    if snapshot(copy).signature() != data.signature() or name in copy.attributes:
        raise QueryError("ATTRIBUTE_MISMATCH", "网格副本内容与预检不符")
    layers = {**data.layers, name: ("EDGE", "FLOAT", values)}
    expected = replace(data, layers=layers).signature()
    with recovery_scope():
        attr = copy.attributes.new(name=name, type="FLOAT", domain="EDGE")
        attr.data.foreach_set("value", values)
        if data.meta["active"] is not None:
            copy.attributes.active_index = copy.attributes.find(data.meta["active"])
        copy.update()
        if snapshot(copy).signature() != expected:
            raise QueryError("ATTRIBUTE_MISMATCH", "新增边权重或受保护属性与预期不符")
    return expected


def execute(request, supplied, keep, pending, configure):
    plan, record, data = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "倒角计划已变化，请重新预检")
    if not plan["ready"]:
        raise QueryError("BEVEL_BLOCKED", "局部倒角存在阻止项", blockers=plan["blockers"])
    spec = record["spec"]
    name = plan["change"]["edge_weight"]
    selected = set(spec["edge_indices"])
    index = plan["change"]["to_index"]
    details = dict(scope="EDGES", edge_count=len(selected), edge_weight=name)

    def prepare(copy):
        values = tuple(float(i in selected) for i in checked(range(len(data.edges))))
        signature = _prepare(copy, data, name, values)
        if "original" in record:
            details.update(stack_position=spec["stack_position"], downstream_count=len(record["original"])-index)
        return signature, details

    def attach(obj, copy):
        if "prefix" in plan:
            if index:
                bpy, scene, layer, _, _ = resolve(spec)
                details["prefix"] = _bevel_prefix.verify(bpy, scene, layer, obj, copy, data, selected,
                                                         name, plan["prefix"])
                _EDIT._check(record, False)
            else:
                details["prefix"] = dict(plan["prefix"], verified=True, weighted_edges=len(selected),
                                         edges=len(data.edges))
        with recovery_scope():
            obj.data = copy
            bpy, scene, layer, current, _ = resolve(spec)
            if current != obj or current.data != copy or context_id(bpy, scene, layer, current) != record["context"]:
                raise QueryError("RESTORE_CONFLICT", "挂接网格时目标或修改器栈发生变化")
            mod = obj.modifiers.new(spec["name"], "BEVEL")
            record["created"] = _modifier_id(mod)
            try:
                configure(mod, spec, None)
                mod.limit_method = "WEIGHT"
                mod.edge_weight = name
                if mod.name != spec["name"] or mod.limit_method != "WEIGHT" or mod.edge_weight != name:
                    raise QueryError("CHANGE_MISMATCH", "局部倒角的权重引用或名称错误")
                if index:
                    _insert_at(record, obj, index)
                elif "original" in record:
                    _insert_first(record, obj)
            finally:
                bpy, scene, layer, current, _ = resolve(spec)
                record["post_context"] = context_id(bpy, scene, layer, current)

    return _EDIT.execute(plan, record, keep, pending, prepare, attach)
