"""在独立 Mesh/Key 上精确修改已有的蒙皮记录。只保留经核准的副本指纹。"""

from dataclasses import dataclass, replace
from hashlib import sha256
from struct import pack

from ._core import QueryError, checked, recovery_scope
from ._data_edit import DataEdit, context_id, identity, owners
from ._geometry import mesh_view
from ._mesh_data import snapshot
from ._plans import _identity, digest, measure_view, resolve
from ._queries import _host
from ._repair import _blockers
from ._rig import matrix
from ._sculpt_state import owner_state
from ._weight_values import propose, validate
from ._weights import _binding, _inspect


def _group_id(obj):
    return digest([(g.index, g.name, g.lock_weight) for g in checked(obj.vertex_groups)])


def _rig_id(rig):
    # 未起效的骨也参与检查。单凭变形读数不能识别被移除的影响或变形开关。
    bones = [(b.name, b.parent.name if b.parent else None, b.use_deform,
              b.bbone_segments, matrix(b.matrix_local), list(b.tail_local))
             for b in checked(rig.data.bones)]
    pose = [(p.name, matrix(p.matrix_basis), matrix(p.matrix)) for p in checked(rig.pose.bones)]
    return digest((_identity(rig), _identity(rig.data), rig.mode, rig.data.pose_position,
                   matrix(rig.matrix_world), bones, pose))


def _unsupported(obj, mod, layer):
    reasons = []
    if len(obj.modifiers) != 1:
        reasons.append("MODIFIER_STACK")
    if (not mod.show_viewport or not mod.use_vertex_groups or mod.use_bone_envelopes
            or mod.use_multi_modifier or mod.use_deform_preserve_volume):
        reasons.append("UNSUPPORTED_BINDING")
    if mod.vertex_group and obj.vertex_groups.get(mod.vertex_group) is None:
        reasons.append("MISSING_MASK")
    rig = mod.object
    if not any(o == rig for o in checked(layer.objects)):
        reasons.append("ARMATURE_OUTSIDE_LAYER")
    if rig.mode != "OBJECT" or rig.data.pose_position != "POSE":
        reasons.append("ARMATURE_STATE")
    if any(b.bbone_segments != 1 for b in checked(rig.data.bones) if b.use_deform):
        reasons.append("SEGMENTED_BONE")
    keys = obj.data.shape_keys
    if keys and (not keys.use_relative or keys.library or keys.override_library or not keys.is_editable):
        reasons.append("UNSUPPORTED_SHAPE_KEYS")
    return reasons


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


def _measure(bpy, layer, obj, record):
    """只支持保持点序的单一骨架修改器，所有未改点均纳入求值对照。"""
    with mesh_view(bpy, layer, obj, "EVALUATED") as view:
        value = measure_view(view)
        if value["vertices"] != len(obj.data.vertices):
            raise QueryError("EVALUATION_MISMATCH", "骨架求值前后点数不符")
        work = set(record["changed"])
        limit = record["spec"]["limit"]
        control = sha256()
        samples = []
        for v in checked(view.data.vertices):
            if v.index not in work:
                control.update(pack("!fff", *v.co))
            elif len(samples) < limit:
                samples.append(dict(vertex=v.index, world=list(view.owner.matrix_world @ v.co)))
        value.update(world_samples=samples, samples_truncated=len(work) > limit,
                     control_count=value["vertices"] - len(work), control_id=control.hexdigest())
        if "before" in record and value["control_id"] != record["before"]["control_id"]:
            raise QueryError("CHANGE_MISMATCH", "未改权重的顶点求值发生变化")
        return value


def _transaction(record):
    """动态重建检查器。共享原件挂回前也要核准组名、锁及使用者状态。"""
    def locate(spec):
        bpy, scene, layer, obj, other = resolve(spec)
        try:
            _, mod = _binding(obj, spec["modifier"], spec["armature_uid"])
        except QueryError as exc:
            if exc.code == "TIMEOUT":
                raise
            raise QueryError("RESTORE_CONFLICT", "目标骨架绑定发生变化") from exc
        if _unsupported(obj, mod, layer) or _rig_id(mod.object) != record["rig_id"]:
            raise QueryError("RESTORE_CONFLICT", "骨架或绑定配置发生变化")
        return bpy, scene, layer, obj, other

    def signature(mesh):
        bpy, _, _ = _host()
        if owner_state(bpy, mesh, 1)["blockers"]:
            raise QueryError("RESTORE_CONFLICT", "网格使用者模式或雕刻状态发生变化")
        for obj in checked(bpy.data.objects):
            if obj.data == mesh and _group_id(obj) != record["group_id"]:
                raise QueryError("RESTORE_CONFLICT", "网格使用者的顶点组或权重锁发生变化")
        return snapshot(mesh).signature()

    def measure(bpy, layer, obj):
        return _measure(bpy, layer, obj, record)

    return DataEdit("meshes", locate, measure, signature)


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
                      owners=owners(bpy, mesh), rig_id=_rig_id(mod.object), group_id=_group_id(obj),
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
    if snapshot(copy).signature() != record["source_id"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "写入前副本与原始网格不一致")
    wanted = _expected(data, changes)
    attempted = 0
    try:
        for change in checked(changes):
            attempted += 1
            _write(copy, change)
        copy.update()
        if snapshot(copy).signature() != wanted:
            raise QueryError("ATTRIBUTE_MISMATCH", "写后权重或其余受保护属性与预期不符")
    except Exception:
        # 宿主可能在赋值已生效后抛错。仅承认已尝试的精确前缀，不接管无关外改。
        with recovery_scope():
            actual = snapshot(copy).signature()
            if attempted and (actual == _expected(data, changes[:attempted])
                              or actual == _expected(data, changes[:attempted - 1])):
                record["copy_id"] = actual
        raise
    return wanted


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
