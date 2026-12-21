"""把源骨架动作中的局部变换传到目标的独立动作副本，保留两端原动作和绑定。"""

from dataclasses import dataclass
from math import dist

from . import _keyframe_edit, _keyframe_state as keys
from ._animation import require_slot, validate_handle
from ._core import QueryError, checked
from ._keyframe_data import snapshot
from ._keyframe_values import _MAX_FLOAT, _single
from ._plans import _validate_uid, digest
from ._queries import _invalid, _ref
from ._retarget import _point, _read, _rest
from ._retarget_values import validate
from ._rig import evaluated_armature, matrix
from ._transfer_channels import arrange


@dataclass
class TransferPlan:
    spec: dict

    def __call__(self):
        return assess(self.spec)[0]


def validate_pair(source_uid, target_uid, source_action_uid, source_slot_handle, target_action_uid,
                  target_slot_handle, root, mapping, supports, scale_bone, offset, limit):
    spec = validate(source_uid, target_uid, mapping, root, supports, scale_bone)
    _validate_uid("source_action_uid", source_action_uid)
    _validate_uid("target_action_uid", target_action_uid)
    for handle in (source_slot_handle, target_slot_handle):
        validate_handle(handle)
    if type(offset) is not int or offset < 0:
        _invalid("offset", "须为非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 至 100 的整数")
    return dict(spec, source_action_uid=source_action_uid, source_slot_handle=source_slot_handle,
                target_action_uid=target_action_uid, target_slot_handle=target_slot_handle,
                offset=offset, limit=limit)


def plan_retarget_transfer(*, source_uid, target_uid, source_action_uid, source_slot_handle,
                           target_action_uid, target_slot_handle, root, mapping=None, supports=(),
                           scale_bone=None, root_scale=None, compensate_rest=True, offset=0, limit=10):
    """只读预检跨角色动作传递。须指定双方当前动作和实际绑定槽，映射参数同 plan_retarget。

    仅支持简单骨架、已有目标曲线、同一组线性源键、根位置和 XYZ 欧拉。映射向量按整组处理，
    在独立目标动作副本上替换所列完整曲线，含源时间范围外的旧键。源动作、其他槽不写入。
    root_scale 为根位移的正比例，默认使用骨长比。compensate_rest 默认按父骨局部静止基补偿。
    offset 和 limit 仅分页显示通道，写入始终覆盖完整计划。核对范围和 READY 后交给 model。
    只核对当前帧求值。不会切帧或修正接触，另用 retarget_motion 复测支撑区间。
    """
    spec = validate_pair(source_uid, target_uid, source_action_uid, source_slot_handle, target_action_uid,
                         target_slot_handle, root, mapping, supports, scale_bone, offset, limit)
    if root_scale is not None:
        if type(root_scale) not in (int, float) or not 0 < root_scale <= _MAX_FLOAT or not _single(root_scale):
            _invalid("root_scale", "须为单精度范围内的正有限数")
        root_scale = float(root_scale)
    if type(compensate_rest) is not bool:
        _invalid("compensate_rest", "须为布尔值")
    spec.update(action="RETARGET_TRANSFER", root_scale=root_scale, compensate_rest=compensate_rest)
    return TransferPlan(spec)


def _bound(spec, side):
    state = keys.locate(dict(uid=spec[side + "_uid"]))
    obj = state[3]
    ad = obj.animation_data
    if not ad or not ad.action:
        raise QueryError("NO_ACTION", "两端均须有当前动作", side=side)
    action = ad.action
    if action.session_uid != spec[side + "_action_uid"]:
        raise QueryError("IDENTITY_MISMATCH", "当前动作与指定 UID 不符", side=side)
    slot = require_slot(action, spec[side + "_slot_handle"])
    if ad.action_slot != slot or slot.target_id_type != "OBJECT":
        raise QueryError("SLOT_MISMATCH", "须指定实际绑定的对象槽", side=side)
    return state, action


def _inspect(state, action):
    bpy, _, _, obj = state
    users, issues = keys._ownership(bpy, action)
    issues.extend(keys._scope(state, action))
    signature, invalid = snapshot(action)
    issues.extend(invalid)
    if obj.parent or obj.constraints or any(p.constraints for p in checked(obj.pose.bones)):
        issues.append("PARENT_OR_CONSTRAINT")
    if obj.data.animation_data:
        issues.append("ARMATURE_DATA_ANIMATION")
    if obj.animation_data.action_extrapolation != "HOLD":
        issues.append("ACTION_EXTRAPOLATION")
    return users, signature, issues


def _structure(obj):
    return digest((_rest(obj), matrix(obj.matrix_world), obj.data.pose_position))


def _donor(state, action, users, signature):
    ad = state[3].animation_data
    return digest((keys.context(state), _structure(state[3]), keys.action_id(action), users,
                   signature, ad.action_slot_handle, ad.last_slot_identifier))


def ik_settings(obj, names):
    limits = {}
    for name in checked(names):
        p = obj.pose.bones.get(name)
        if p is None:
            raise QueryError("RESTORE_CONFLICT", "骨链成员已改变")
        limits[name] = dict(locked=p.lock_ik_z, limits=[p.ik_min_z, p.ik_max_z] if p.use_ik_limit_z else None)
    return limits


def check_pair(transfer, target_state):
    """原目标及副本由通用动作事务核验。额外保护源动作全部槽、使用者和双端骨架。"""
    state, action = _bound(transfer["ids"], "source")
    users, signature, issues = _inspect(state, action)
    settings = transfer.get("ik_settings")
    if (issues or _donor(state, action, users, signature) != transfer["donor"]
            or (settings and ik_settings(target_state[3], settings) != settings)
            or _structure(target_state[3]) != transfer["target_structure"]):
        raise QueryError("RESTORE_CONFLICT", "源动作、使用者、骨架或静止姿势已改变")


def _end(state, root, supports, side):
    bpy, _, layer, obj = state
    owner = evaluated_armature(bpy, layer, obj)
    return dict(root=_point(owner, root, "HEAD"),
                supports=[dict(bone=s[side], point=s["point"], world=_point(owner, s[side], s["point"]))
                          for s in checked(supports)])


def measure_pair(transfer, target_state, result, linked):
    """只读当前帧，两端重新取求值姿势和指定骨端。实际曲线与通道的核对不受 limit 影响。"""
    state, action = _bound(transfer["ids"], "source")
    reading = keys._measure(state, action, transfer["measure"])
    if digest(reading) != transfer["source_reading"]:
        raise QueryError("EVALUATION_MISMATCH", "源角色的曲线或当前求值发生变化")
    result["source_pose_id"] = reading["pose_id"]
    result["source_world"] = _end(state, transfer["root"], transfer["supports"], "bone")
    result["target_world"] = _end(target_state, transfer["target_root"], transfer["supports"], "target")
    if "support_check" in transfer:
        predicted = transfer["support_check"]
        errors = [dist(actual["world"], expected)
                  for side, key in (("source", "source"), ("target", "after" if linked else "before"))
                  for actual, expected in zip(result[side + "_world"]["supports"], predicted[key], strict=True)]
        if max(errors) > predicted["tolerance"]:
            raise QueryError("EVALUATION_MISMATCH", "支撑点预测与当前帧实际求值不符", errors=errors)
        result["support_error"] = max(errors)
        if "ik_settings" in transfer:
            root_error = dist(result["target_world"]["root"], predicted["root"])
            if root_error > predicted["tolerance"]:
                raise QueryError("EVALUATION_MISMATCH", "局部修正时根位置与预期不符", error=root_error)
            result["root_error"] = root_error
    rows = result["curves"]
    if linked:
        for row, expected in checked(zip(rows, transfer["expected_counts"], strict=True)):
            if row["key_total"] != expected:
                raise QueryError("CHANGE_MISMATCH", "目标曲线键数未符合预检")
    offset, limit = transfer["measure"]["offset"], transfer["measure"]["limit"]
    page = rows[offset:offset+limit]
    result.update(curve_id=digest(rows), curve_total=len(rows), curves=page,
                  curves_truncated=len(rows) > len(page))


def _measure_spec(spec, side, channels, frames):
    return dict(uid=spec[side + "_uid"], action_uid=spec[side + "_action_uid"],
                slot_handle=spec[side + "_slot_handle"], channels=channels, start=frames[0],
                end=frames[-1], destination=frames[0], limit=spec["limit"], offset=spec["offset"])


def inspect_pair(spec, operation):
    """本次预检专用的双端现场。返回的宿主对象不得写入计划或恢复记录。"""
    pair, _ = _read(spec, spec["limit"])
    src, donor = _bound(spec, "source")
    dst, original = _bound(spec, "target")
    owners, donor_id, left = _inspect(src, donor)
    users, signature, right = _inspect(dst, original)
    reasons = pair["blockers"] + left + right
    if donor == original:
        reasons.append("SAME_ACTION")
    ids = {k: v for k, v in spec.items() if k.endswith(("_uid", "_handle"))}
    plan = dict(ids, args=spec, action=spec["action"], uid=spec["target_uid"], operation=operation,
                source_action=_ref(donor), target_action=_ref(original), slot_handle=spec["target_slot_handle"],
                source_owner_total=len(owners), target_owner_total=len(users), target_slot_total=len(original.slots),
                binding_id=pair["binding_id"], mapping_total=len(pair["items"]), warnings=pair["warnings"],
                bone_scale=pair["scale"], ready=False, status="BLOCKED", blockers=list(dict.fromkeys(reasons)))
    return plan, pair, (src, donor, owners, donor_id), (dst, original, users, signature)


def assess(spec):
    offset, limit = spec["offset"], spec["limit"]
    plan, pair, source, target = inspect_pair(spec, "REPLACE_CURVES")
    src, donor, _, _ = source
    dst, original, _, _ = target
    reasons = plan["blockers"]
    scale = pair["scale"] if spec["root_scale"] is None else spec["root_scale"]
    frames, inputs, summaries, changes = [], [], [], {}
    if pair["ready"] and not reasons:
        frames, inputs, summaries, changes, issues = arrange(
            pair, src[3], dst[3], keys.curves(donor, dict(slot_handle=spec["source_slot_handle"])),
            keys.curves(original, dict(slot_handle=spec["target_slot_handle"])), scale, spec["compensate_rest"])
        reasons.extend(issues)
    page = summaries[offset:offset+limit]
    plan.update(root_scale=scale, compensate_rest=spec["compensate_rest"],
                frame_total=len(frames), frame_range=[frames[0], frames[-1]] if frames else None,
                channel_total=len(summaries), channels=page, channels_truncated=len(summaries) > len(page),
                offset=offset, next_offset=offset+limit if offset+limit < len(summaries) else None,
                changed_count=len(changes), replaced_keys=sum(s["original_count"] for s in summaries if s["changed"]),
                written_keys=sum(len(v) for v in changes.values()),
                blockers=list(dict.fromkeys(reasons)))
    if reasons:
        return plan, None, {}
    return finish_pair(plan, pair, source, target, frames, inputs, summaries, changes)


def finish_pair(plan, pair, source, target, frames, inputs, summaries, changes, support_check=None):
    spec = plan["args"]
    ids = {k: v for k, v in spec.items() if k.endswith(("_uid", "_handle"))}
    src, donor, owners, donor_id = source
    dst, original, users, signature = target
    channels = [dict(data_path=c["data_path"], array_index=c["array_index"]) for c in summaries]
    measure = _measure_spec(spec, "source", inputs, frames)
    destination = _measure_spec(spec, "target", channels, frames)
    if support_check is not None:
        # 支撑修正分页的是键间样本，回执中的曲线从第一条开始。
        measure["offset"] = destination["offset"] = 0
    transfer = dict(ids=ids, donor=_donor(src, donor, owners, donor_id), target_structure=_structure(dst[3]),
                    measure=measure, source_reading=digest(keys._measure(src, donor, measure)),
                    root=pair["root"], target_root=pair["target_root"], supports=pair["supports"],
                    expected_counts=[c["planned_count"] for c in summaries])
    record = dict(kind="keyframe", spec=destination,
                  source=keys.action_id(original), source_id=signature, users=users,
                  context=keys.context(dst), last_slot=dst[3].animation_data.last_slot_identifier,
                  transfer=transfer)
    if support_check is not None:
        transfer["support_check"] = support_check
        if "ik_settings" in plan:
            transfer["ik_settings"] = plan["ik_settings"]
    record["before"] = keys.verify(record, False)
    # 各页共用相同的改动指纹，避免把先后两组不同的键误作同一范围。
    change_id = digest((pair["binding_id"], donor_id, signature, list(changes.items())))
    plan.update(ready=bool(changes), status="READY" if changes else "NO_CHANGE", before=record["before"],
                change_id=change_id, guard=digest((record, change_id)))
    return plan, record, changes


def execute(request, supplied, keep, pending):
    return _keyframe_edit.execute_copy(*assess(request.spec), supplied, keep, pending)
