"""在独立 Mesh/Key 上精确修改已有的蒙皮记录。只保留经核准的副本指纹。"""

from dataclasses import dataclass, replace

from ._core import QueryError, checked
from ._data_edit import context_id, identity, owners
from ._deform_edit import (_group_id, _measure, _rig_id, _unsupported, prepare_copy,
                           transaction as _transaction)
from ._mesh_data import snapshot
from ._plans import digest, resolve
from ._repair import _blockers
from ._sculpt_state import owner_state
from ._weight_values import propose, validate
from ._weights import _inspect


def _dependencies(mesh, mod, changes, limit):
    """对照整批实际变化。零值、静音或未激活的形态键也保留依赖。"""
    names = {c["name"] for c in checked(changes)}
    masks = []
    if mesh.shape_keys:
        masks = [dict(key=k.name, group=k.vertex_group) for k in checked(mesh.shape_keys.key_blocks)
                 if k.vertex_group]
    hits = [m for m in checked(masks) if m["group"] in names]
    reasons = []
    if mod.vertex_group in names:
        reasons.append("MODIFIER_MASK")
    if hits:
        reasons.append("SHAPE_KEY_MASK")
    return dict(modifier_mask=mod.vertex_group, shape_masks=masks[:limit],
                shape_mask_total=len(masks), shape_mask_hits=hits[:limit],
                shape_mask_hit_total=len(hits)), reasons


def restore(record):
    return _transaction(record).restore(record)


@dataclass
class WeightPlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        bpy, scene, layer, obj, _ = resolve(spec)
        limit, mesh = spec["limit"], obj.data
        info, groups, vertices = _inspect(None, spec["uid"], spec["modifier"], spec["armature_uid"], limit)
        mod = obj.modifiers[info["modifier_index"]]
        blockers = owner_state(bpy, mesh, limit)["blockers"]
        blockers.extend(_unsupported(obj, mod, layer))
        plan = dict(info, action=spec["action"], target=obj.name, args=spec, operation=spec["operation"],
                    status="BLOCKED", ready=False, blockers=blockers)
        if blockers:
            return plan, None, None, None

        details, reasons, changes = propose(spec, groups, vertices)
        masks, conflicts = _dependencies(mesh, mod, changes, limit)
        data = snapshot(mesh)
        blockers.extend(reasons + conflicts + _blockers(bpy, obj, data, False))
        plan.update(details, **masks, original=data.counts(),
                    unsupported=data.unsupported[:limit], unsupported_total=len(data.unsupported))
        if blockers:
            return plan, None, None, None

        record = dict(kind="weight", spec=spec, context=context_id(bpy, scene, layer, obj),
                      source=identity(mesh), source_id=data.signature(), users=mesh.users,
                      owners=owners(bpy, mesh), modifier=mod.name, armature_uid=mod.object.session_uid,
                      rig_id=_rig_id(mod.object), group_id=_group_id(obj),
                      changed=sorted({c["vertex"] for c in checked(changes)}))
        record["before"] = _measure(bpy, layer, obj, record)
        _transaction(record)._check(record, False)
        plan.update(ready=bool(changes), status="READY" if changes else "NO_CHANGE",
                    before=record["before"], guard=digest(record))
        return plan, record, data, changes


def plan_weight_edit(*, uid, modifier, armature_uid, indices, operation, values=None,
                     max_influences=4, tolerance=1e-5, limit=10):
    """预检指定原始点号的权重编辑。需精确指定网格对象 UID、修改器名和骨架对象 UID。

    仅限对象模式和单一线性骨架修改器。SET 用 values={组名: 绝对权重} 给每个指定点
    赋相同的值，只改已有变形组记录，可保留显式零值，不自动补足权重和。NORMALIZE
    不传 values，按原比例调整已有未锁定正权重。max_influences 限制正影响数，
    tolerance 为归一化绝对容差。禁止修改锁定组、修改器遮罩和形态键遮罩。
    indices 为 1 到 10000 个互异原始点号，limit 仅限制样例。任一点冲突阻止整批。
    仅 ready=True 可传完整 data 给 model。目标改用独立网格及形态键，其他对象保留原件。
    """
    return WeightPlan(validate(uid, modifier, armature_uid, indices, operation, values,
                               max_influences, tolerance, limit))


def _expected(data, changes):
    rows = list(data.weights)
    replacements = {}
    for c in checked(changes):
        replacements.setdefault(c["vertex"], {})[c["index"]] = c["after"]
    for i, patch in checked(replacements.items()):
        rows[i] = tuple((g, patch.get(g, w)) for g, w in rows[i])
    return replace(data, weights=rows).signature()


def _write(copy, change):
    vertex = copy.vertices[change["vertex"]]
    member = next((g for g in checked(vertex.groups) if g.group == change["index"]), None)
    if member is None or member.weight != change["before"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "副本的分组记录与预检不符")
    member.weight = change["after"]
    if member.weight != change["after"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "未写入预期的单精度权重")


def _prepare(copy, data, record, changes):
    return prepare_copy(copy, data, record, changes, read=snapshot, expected=_expected, write=_write)


def _attach(obj, copy):
    obj.data = copy


def execute(request, supplied, keep, pending):
    plan, record, data, changes = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "权重或绑定预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "WEIGHT_BLOCKED",
                         "没有可执行的权重变更", status=plan["status"], blockers=plan["blockers"])

    def prepare(copy):
        wanted = _prepare(copy, data, record, changes)
        return wanted, {k: plan[k] for k in ("operation", "changed_count", "change_total",
                                              "changes", "changes_truncated")}

    return _transaction(record).execute(plan, record, keep, pending, prepare, _attach)
