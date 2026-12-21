"""在独立 Mesh/Key 副本上平移相对叶键的指定点。保持其他键与基形不变。"""

from dataclasses import dataclass, replace
from struct import pack, unpack

from ._bindings import binding_info, target_status
from ._core import QueryError, checked
from ._data_edit import context_id, identity, owners
from ._deform_edit import _group_id, _measure, _rig_id, _unsupported, prepare_copy, transaction
from ._mesh_data import snapshot
from ._plans import _validate_uid, digest, resolve
from ._queries import _invalid
from ._repair import _blockers
from ._sculpt_state import owner_state
from ._shape_drivers import driver_dependencies
from ._shape_keys import relations
from ._weights import _members


_MAX_FLOAT = float.fromhex("0x1.fffffep127")


def _point(coords, delta):
    raw = [x + d for x, d in zip(coords, delta, strict=True)]
    if any(not -_MAX_FLOAT <= x <= _MAX_FLOAT for x in raw):
        raise QueryError("INVALID_GEOMETRY", "形态键变更后的坐标超出单精度范围")
    return list(unpack("!fff", pack("!fff", *raw)))


def _propose(spec, mesh, key, group, index):
    """写入的是形态键存储坐标。滑块和遮罩只参与求值，不预乘进坐标。"""
    if spec["indices"][-1] >= len(mesh.vertices):
        raise QueryError("INDEX_OUT_OF_RANGE", "形态键点号超出原始网格", total=len(mesh.vertices))
    changes = []
    for i in checked(spec["indices"]):
        before = list(key.data[i].co)
        after = _point(before, spec["delta"])
        if before != after:
            weight = (1.0 if group is None else
                      next((e.weight for e in checked(mesh.vertices[i].groups) if e.group == group), 0.0))
            changes.append(dict(vertex=i, key_index=index, before=before, after=after, mask_weight=weight))
    limit = spec["limit"]
    return dict(requested_count=len(spec["indices"]), changed_count=len(changes),
                zero_mask_count=sum(c["mask_weight"] == 0 for c in checked(changes)),
                changes=changes[:limit], changes_truncated=len(changes) > limit), changes


def _key_blockers(keys, block, graph, obj, dependencies):
    reasons = []
    if keys.user != obj.data or keys.library or keys.override_library or not keys.is_editable:
        reasons.append("KEY_OWNERSHIP")
    if not keys.use_relative:
        reasons.append("ABSOLUTE_KEYS")
    if block == keys.reference_key:
        reasons.append("BASIS")
    if block.lock_shape:
        reasons.append("LOCKED_SHAPE")
    if obj.show_only_shape_key:
        reasons.append("PINNED_SHAPE")
    if any(row["status"] != "OK" for row in checked(graph.values())):
        reasons.append("INVALID_RELATIONS")
    if graph[block.name]["dependents"]:
        reasons.append("DEPENDENT_KEYS")
    if block.vertex_group and obj.vertex_groups.get(block.vertex_group) is None:
        reasons.append("MISSING_MASK")
    if dependencies["incoming"]:
        reasons.append("DRIVEN_KEYS")
    if dependencies["outgoing"]:
        reasons.append("DRIVER_TARGET")
    return reasons


def _transaction(record):
    def check_data(bpy, mesh):
        keys = mesh.shape_keys
        if (keys is None or keys.user != mesh or keys.animation_data or mesh.animation_data
                or not keys.is_editable or keys.library or keys.override_library
                or [k.select for k in checked(keys.key_blocks)] != record["selection"]
                or bpy.data.user_map(subset=[keys])[keys] != {mesh}):
            raise QueryError("RESTORE_CONFLICT", "形态键归属、选择、动画或外部引用发生变化")

    return transaction(record, check_data=check_data)


def restore(record):
    return _transaction(record).restore(record)


@dataclass
class ShapePlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        bpy, scene, layer, obj, _ = resolve(spec)
        mesh, limit = obj.data, spec["limit"]
        keys = mesh.shape_keys
        if not keys:
            raise QueryError("NO_SHAPE_KEYS", "目标原始网格没有形态键")
        index = keys.key_blocks.find(spec["key"])
        if index < 0:
            raise QueryError("SHAPE_KEY_NOT_FOUND", "目标网格没有该名称的形态键")
        block = keys.key_blocks[index]
        graph = relations(keys)
        row = graph[block.name]
        users = bpy.data.user_map(subset=[keys])[keys]
        deps = driver_dependencies(bpy, keys, users=users)
        blockers = owner_state(bpy, mesh, limit)["blockers"]
        blockers.extend(_key_blockers(keys, block, graph, obj, deps))
        if users != {mesh}:
            blockers.append("EXTERNAL_KEY_USER")
        mod, rig = None, None
        if obj.modifiers:
            if len(obj.modifiers) != 1 or obj.modifiers[0].type != "ARMATURE":
                blockers.append("MODIFIER_STACK")
            else:
                mod = obj.modifiers[0]
                rig = mod.object
                if target_status(rig) != "OK":
                    blockers.append("BINDING_UNAVAILABLE")
                else:
                    blockers.extend(_unsupported(obj, mod, layer))
        plan = dict(binding_info(bpy, scene, obj, limit), target=obj.name, args=spec,
                    action=spec["action"], status="BLOCKED", ready=False, blockers=blockers,
                    key_uid=keys.session_uid, key=block.name, key_index=index, value=block.value,
                    relative_key=row["relative_key"], dependent_total=len(row["dependents"]),
                    dependents=row["dependents"][:limit], mute=block.mute, vertex_group=block.vertex_group,
                    modifier=mod.name if mod else None, armature_uid=rig.session_uid if rig else None,
                    drivers=deps)
        if "DYNTOPO" in blockers or "OWNER_MODE" in blockers:
            return plan, None, None, None

        data = snapshot(mesh)
        blockers.extend(_blockers(bpy, obj, data, False))
        plan.update(original=data.counts(), unsupported=data.unsupported[:limit],
                    unsupported_total=len(data.unsupported))
        if blockers:
            return plan, None, None, None

        groups = {g.index: g.name for g in checked(obj.vertex_groups)}
        for vertex in checked(mesh.vertices):
            for _ in _members(vertex, groups):
                pass
        group = obj.vertex_groups[block.vertex_group].index if block.vertex_group else None
        details, changes = _propose(spec, mesh, block, group, index)
        record = dict(kind="shape", spec=spec, context=context_id(bpy, scene, layer, obj),
                      source=identity(mesh), source_id=data.signature(), users=mesh.users,
                      owners=owners(bpy, mesh), group_id=_group_id(obj), modifier=plan["modifier"],
                      armature_uid=plan["armature_uid"], rig_id=_rig_id(rig) if rig else None,
                      selection=[k.select for k in checked(keys.key_blocks)],
                      changed=[c["vertex"] for c in checked(changes)])
        record["before"] = _measure(bpy, layer, obj, record)
        _transaction(record)._check(record, False)
        plan.update(details, ready=bool(changes), status="READY" if changes else "NO_CHANGE",
                    before=record["before"], guard=digest(record))
        return plan, record, data, changes


def plan_shape_edit(*, uid, key, indices, delta, limit=10):
    """预检指定相对形态键的局部点平移。uid 为网格对象 UID，key 为精确键名。

    indices 为 1 至 10000 个互异原始点号。delta 为局部 XYZ 增量，写入单精度存储坐标。
    仅支持对象模式、无修改器或单一线性骨架修改器。不写基形、绝对键、被其他键引用的键、
    锁定键及有动画或外部引用的 Key。滑块、静音及遮罩不改变写入范围，零遮罩也可写。
    limit 仅限制证据样本。仅 ready=True 可将完整 data 交给 model，在独立副本上执行。
    """
    _validate_uid("uid", uid)
    if type(key) is not str or not key.strip() or "\0" in key:
        _invalid("key", "须为非空的精确形态键名")
    try:
        key.encode("utf-8")
    except UnicodeEncodeError:
        _invalid("key", "名称须可编码为 UTF-8")
    if (type(indices) not in (list, tuple) or not 1 <= len(indices) <= 10000
            or any(type(i) is not int or not 0 <= i < 2**31 for i in checked(indices))
            or len(set(indices)) != len(indices)):
        _invalid("indices", "需要 1 到 10000 个互异的非负 32 位有符号整数")
    if (type(delta) not in (tuple, list) or len(delta) != 3
            or any(type(d) not in (int, float) or not -_MAX_FLOAT <= d <= _MAX_FLOAT for d in delta)):
        _invalid("delta", "需要三个单精度范围内的有限数，依次为局部 X、Y、Z 增量")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 到 100 的整数")
    return ShapePlan(dict(action="SHAPE_EDIT", uid=uid, key=key, indices=sorted(indices),
                          delta=[float(d) or 0.0 for d in delta], limit=limit))


def _expected(data, changes):
    if not changes:
        return data.signature()
    keys = list(data.keys)
    index = changes[0]["key_index"]
    points = list(keys[index])
    for change in checked(changes):
        points[change["vertex"]] = tuple(change["after"])
    keys[index] = tuple(points)
    return replace(data, keys=tuple(keys)).signature()


def _write(copy, change):
    block = copy.shape_keys.key_blocks[change["key_index"]]
    point = block.data[change["vertex"]]
    if block.lock_shape or list(point.co) != change["before"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "形态键锁或原始坐标已变化")
    point.co = change["after"]
    if list(point.co) != change["after"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "未写入预期的形态键坐标")


def _attach(obj, copy):
    obj.data = copy


def execute(request, supplied, keep, pending):
    plan, record, data, changes = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "形态键预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "SHAPE_BLOCKED",
                         "没有可执行的形态键变更", status=plan["status"], blockers=plan["blockers"])

    def prepare(copy):
        wanted = prepare_copy(copy, data, record, changes, read=snapshot, expected=_expected, write=_write)
        details = {k: plan[k] for k in ("key", "key_uid", "vertex_group", "changed_count",
                                         "changes", "changes_truncated", "zero_mask_count")}
        return wanted, dict(details, copy_key_uid=copy.shape_keys.session_uid)

    return _transaction(record).execute(plan, record, keep, pending, prepare, _attach)
