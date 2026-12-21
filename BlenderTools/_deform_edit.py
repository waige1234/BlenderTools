"""权重与形态键共用的逐点求值、绑定保护与副本中断检查。"""

from hashlib import sha256
from struct import pack

from ._core import QueryError, checked, recovery_scope
from ._data_edit import DataEdit
from ._geometry import mesh_view
from ._mesh_data import snapshot
from ._plans import _identity, digest, measure_view, resolve
from ._queries import _host
from ._rig import matrix
from ._sculpt_state import owner_state
from ._weights import _binding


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


def _unsupported(obj, mod, layer, *, allow_pose=False):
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
    if (rig.mode != "OBJECT" and not (allow_pose and rig.mode == "POSE")) or rig.data.pose_position != "POSE":
        reasons.append("ARMATURE_STATE")
    if any(b.bbone_segments != 1 for b in checked(rig.data.bones) if b.use_deform):
        reasons.append("SEGMENTED_BONE")
    keys = obj.data.shape_keys
    if keys and (not keys.use_relative or keys.library or keys.override_library or not keys.is_editable):
        reasons.append("UNSUPPORTED_SHAPE_KEYS")
    return reasons


def _measure(bpy, layer, obj, record):
    """只支持保持点序的网格，所有未改点均纳入求值对照。"""
    with mesh_view(bpy, layer, obj, "EVALUATED") as view:
        value = measure_view(view)
        if value["vertices"] != len(obj.data.vertices):
            raise QueryError("EVALUATION_MISMATCH", "形变求值前后点数不符")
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
            raise QueryError("CHANGE_MISMATCH", "未编辑的顶点求值发生变化")
        return value


def transaction(record, *, check_data=None):
    """动态重建检查器。共享原件挂回前也要核准组名、锁及使用者状态。"""
    def locate(spec):
        bpy, scene, layer, obj, other = resolve(spec)
        if record["rig_id"] is None:
            if obj.modifiers:
                raise QueryError("RESTORE_CONFLICT", "网格新增修改器")
            return bpy, scene, layer, obj, other
        try:
            _, mod = _binding(obj, record["modifier"], record["armature_uid"])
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
        if check_data:
            check_data(bpy, mesh)
        return snapshot(mesh).signature()

    def measure(bpy, layer, obj):
        return _measure(bpy, layer, obj, record)

    return DataEdit("meshes", locate, measure, signature)


def prepare_copy(copy, data, record, changes, *, read, expected, write):
    if read(copy).signature() != record["source_id"]:
        raise QueryError("ATTRIBUTE_MISMATCH", "写入前副本与原始网格不一致")
    wanted = expected(data, changes)
    attempted = 0
    try:
        for change in checked(changes):
            attempted += 1
            write(copy, change)
        copy.update()
        if read(copy).signature() != wanted:
            raise QueryError("ATTRIBUTE_MISMATCH", "写后数据或其余受保护属性与预期不符")
    except Exception:
        # 宿主可能在赋值已生效后抛错。仅承认已尝试的精确前缀，不接管无关外改。
        with recovery_scope():
            actual = read(copy).signature()
            if attempted and (actual == expected(data, changes[:attempted])
                              or actual == expected(data, changes[:attempted - 1])):
                record["copy_id"] = actual
        raise
    return wanted
