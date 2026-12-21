"""将一组动作通道作为一次操作写入隔离副本。凭据不持有 Blender 对象。"""

from copy import deepcopy
from dataclasses import dataclass
from secrets import token_hex

from ._animation import require_slot, resolve_action, validate_handle
from ._core import QueryError, check_time, checked, recovery_scope
from ._keyframe_data import insert_points, patch_curve, points, snapshot
from ._keyframe_state import action_id, assess, check, curves, isolated, locate, verify
from ._keyframe_values import validate_interval
from ._plans import _validate_uid, digest
from ._queries import _invalid


def _channels(channels):
    if type(channels) not in (list, tuple) or not 1 <= len(channels) <= 100:
        _invalid("channels", "须为 1 到 100 个通道组成的列表")
    result = []
    for row in channels:
        if type(row) is not dict or set(row) != {"data_path", "array_index"}:
            _invalid("channels", "每个通道须指定 data_path 和 array_index")
        path, index = row["data_path"], row["array_index"]
        if type(path) is not str or not path.strip() or "\0" in path:
            _invalid("channels", "属性路径须为非空字符串")
        try:
            path.encode("utf-8")
        except UnicodeEncodeError:
            _invalid("channels", "属性路径无法编码为 UTF-8")
        if type(index) is not int or not 0 <= index < 2 ** 31 or row in result:
            _invalid("channels", "分量须为非负整数，不能重复指定同一通道")
        result.append(dict(data_path=path, array_index=index))
    return result


@dataclass
class KeyframePlan:
    spec: dict

    def __call__(self):
        return assess(self.spec)[0]


def plan_keyframe_edit(*, uid, action_uid, slot_handle, channels, start, end, destination,
                       operation="COPY", include_start=True, include_end=True, limit=10):
    """预检当前对象活动动作槽内的关键帧复制 COPY 或移动 MOVE。只读，不切帧。

    channels 给 1 至 100 个 {data_path, array_index}，支持对象或姿势骨的位置、欧拉旋转和缩放。
    动作时间 start 到 end 平移到 destination 起始，默认闭区间。include_start、include_end
    同时用于源和目标。仅处理已有键。MOVE 先取完整快照，COPY 拒绝区间内部重叠。
    目标内已有保留键或新键相距不超过 0.0001 帧时阻止整批。limit 限制各项样例。
    要求本地单层单片段动作，无 NLA 映射、目标驱动、曲线修改器、采样点或循环。
    仅 ready=True 可传完整 data 给 model。目标对象切换到动作副本，其他使用者保留原动作。
    约束仍可传递姿势变化。核对 channels、before、after 及 pose_changed，恢复前返回原帧。
    """
    _validate_uid("uid", uid)
    _validate_uid("action_uid", action_uid)
    validate_handle(slot_handle)
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    time = validate_interval(start, end, destination, operation, include_start, include_end)
    return KeyframePlan(dict(action="KEYFRAME_EDIT", uid=uid, action_uid=action_uid, slot_handle=slot_handle,
                             channels=_channels(channels), limit=limit, **time))


def _attach(obj, action, handle):
    slot = require_slot(action, handle)
    ad = obj.animation_data
    history = ad.last_slot_identifier
    ad.action = action
    if ad.action != action:
        raise QueryError("CHANGE_MISMATCH", "未能绑定指定动作")
    if ad.action_slot != slot:
        ad.action_slot = slot
    if ad.action_slot != slot:
        raise QueryError("CHANGE_MISMATCH", "未能绑定指定槽")
    if ad.last_slot_identifier != history:
        ad.last_slot_identifier = history


def _refresh(state, action):
    _, _, layer, obj = state
    action.update_tag()
    obj.update_tag()
    layer.update()


def _dispose(bpy, action, expected):
    if action_id(action) != expected:
        raise QueryError("RESTORE_CONFLICT", "副本身份已改变")
    isolated(bpy, action)
    bpy.data.actions.remove(action, do_unlink=False)
    if any(a.session_uid == expected[0][0] for a in bpy.data.actions):
        raise QueryError("RESTORE_FAILED", "未能移除独立动作副本")


def _prepare(record, changes):
    state, source, _ = check(record, False)
    bpy = state[0]
    exclude = {(record["spec"]["slot_handle"], *key) for key in changes}
    protected = snapshot(source, exclude=exclude)
    check_time()
    copy = source.copy()
    if copy == source or copy.session_uid == source.session_uid:
        raise QueryError("CHANGE_MISMATCH", "未获得独立动作")
    if (copy.use_fake_user and source.use_fake_user and copy.users == 1 and not copy.use_extra_user
            and not copy.library and not copy.override_library and copy.is_editable
            and not bpy.data.user_map(subset=[copy])[copy]):
        # 原件的假用户必须保留。只对本次无任何实际引用的副本去掉继承标记。
        copy.use_fake_user = False
    record["copy"] = action_id(copy)
    # 此处到首次挂接之间不切帧、不调用依赖图，只编辑刚创建且无使用者的副本。
    isolated(bpy, copy)
    if snapshot(copy) != (record["source_id"], []):
        raise QueryError("CHANGE_MISMATCH", "独立动作的初始内容与源动作不符")
    mapping = curves(copy, record["spec"])
    written = {}
    writer = insert_points if "support_check" in record.get("transfer", {}) else patch_curve
    for key, planned in checked(changes.items()):
        written[key] = digest(writer(mapping[key], planned))
    mapping = curves(copy, record["spec"])
    if any(digest(points(mapping[key])) != value for key, value in checked(written.items())):
        raise QueryError("CHANGE_MISMATCH", "后续写入改变了已核实的目标曲线")
    if snapshot(copy, exclude=exclude) != protected:
        raise QueryError("CHANGE_MISMATCH", "非目标槽、其他通道或动作设置发生变化")
    signature, issues = snapshot(copy)
    if issues or signature == record["source_id"]:
        raise QueryError("CHANGE_MISMATCH", "副本关键帧未通过校验")
    record["copy_id"] = signature
    return check(record, False)


def _reverse(record):
    # 上次若在挂回原动作之后中断，可再次核准已脱离的副本和基线。
    linked = not record.get("detached")
    partial = "incomplete_slot" in record
    state, source, _ = check(record, linked, partial=partial)
    if linked or partial:
        ad = state[3].animation_data
        try:
            if partial:
                # 上次写回了原动作但槽赋值未完成。只有完整现场与中断位置都一致才继续。
                ad.action_slot = require_slot(source, record["spec"]["slot_handle"])
                if ad.last_slot_identifier != record["last_slot"]:
                    ad.last_slot_identifier = record["last_slot"]
            else:
                _attach(state[3], source, record["spec"]["slot_handle"])
        finally:
            if ad.action == source:
                record["detached"] = True
                if ad.action_slot_handle != record["spec"]["slot_handle"] or ad.last_slot_identifier != record["last_slot"]:
                    record["incomplete_slot"] = (ad.action_slot_handle, ad.last_slot_identifier)
                else:
                    record.pop("incomplete_slot", None)
    _refresh(state, source)
    baseline = verify(record, False)
    if baseline != record["before"]:
        raise QueryError("RESTORE_FAILED", "原动作重新挂接后，曲线或姿势未回到基线")
    state, _, copy = check(record, False)
    _dispose(state[0], copy, record["copy"])
    return baseline


def restore(record):
    started = False
    try:
        linked = not record.get("detached")
        if "incomplete_slot" in record:
            check(record, False, partial=True)
        elif verify(record, linked) != record["after" if linked else "before"]:
            raise QueryError("RESTORE_CONFLICT", "当前动作求值发生变化")
        check_time()
        with recovery_scope():
            started = True
            return _reverse(record)
    except Exception as exc:
        code = exc.code if isinstance(exc, QueryError) else type(exc).__name__
        status = "RESTORE_FAILED" if started else ("TIMEOUT" if code == "TIMEOUT" else "RESTORE_CONFLICT")
        raise QueryError(status, "请检查原动作和副本，保留凭据", cause=code, restored=False,
                         recovery_started=started, source_reattached=bool(record.get("detached")),
                         copy_action_uid=record["copy"][0][0]) from exc


def _cancel(record, phase):
    if "copy" not in record:
        return verify(record, False) == record["before"]
    state = locate(record["spec"])
    copy = resolve_action(record["copy"][0][0])
    if phase == "PREPARE":
        # 未触发宿主刷新。允许清理本次创建且未挂接、部分写入即中断的专属副本。
        _dispose(state[0], copy, record["copy"])
        del record["copy"]
        return verify(record, False) == record["before"]
    if phase == "ATTACH":
        ad = state[3].animation_data
        if ad.action == copy and (not ad.action_slot or ad.action_slot.handle != record["spec"]["slot_handle"]
                                  or ad.last_slot_identifier != record["last_slot"]):
            # 两次属性赋值之间中断。未刷新过依赖图，先核对副本与原件再撤销本次切换。
            source = resolve_action(record["spec"]["action_uid"])
            if (action_id(source) != record["source"] or snapshot(source) != (record["source_id"], [])
                    or action_id(copy) != record["copy"] or snapshot(copy) != (record["copy_id"], [])):
                return False
            isolated(state[0], copy, state[3])
            _attach(state[3], source, record["spec"]["slot_handle"])
            if ad.last_slot_identifier != record["last_slot"]:
                ad.last_slot_identifier = record["last_slot"]
        record["detached"] = ad.action != copy
    return _reverse(record) == record["before"]


def execute(request, supplied, keep, pending):
    plan, record, changes = assess(request.spec)
    return execute_copy(plan, record, changes, supplied, keep, pending)


def execute_copy(plan, record, changes, supplied, keep, pending):
    """复用副本、绑定和逆操作。changes 必须由本次重新预检生成。"""
    if supplied != plan:
        raise QueryError("STALE_PLAN", "动作、绑定、现场或参数已变化，请重新预检")
    if not plan["ready"]:
        raise QueryError("BLOCKED" if plan["blockers"] else "NO_CHANGE", "没有可执行的关键帧变更",
                         blockers=plan["blockers"])
    phase = "PREPARE"
    try:
        state, _, copy = _prepare(record, changes)
        check_time()
        phase = "ATTACH"
        _attach(state[3], copy, plan["slot_handle"])
        phase = "EVALUATE"
        _refresh(state, copy)
        after = record["after"] = verify(record, True)
        result = {k: plan[k] for k in ("uid", "action", "operation", "slot_handle", "channels",
                                      "changed_count", "before")}
        result.update(after=after, pose_changed=after["pose_id"] != record["before"]["pose_id"],
                      source_action_uid=record["spec"]["action_uid"], copy_action_uid=record["copy"][0][0],
                      protected_verified=True, recovery=None, restored=False)
        if "transfer" in record:
            extra = (("mode", "inserted_keys", "protected_keys", "predicted", "sample_total")
                     if "support_check" in record["transfer"] else ("root_scale", "compensate_rest"))
            if plan["action"] in ("ADAPTIVE_SUPPORT", "SUPPORT_IK"):
                extra += ("supports", "refinement_total", "tolerance", "depth_used", "before_peak")
            if plan["action"] == "SUPPORT_IK":
                extra += ("chains", "root_preserved", "max_angle", "angle_peak", "root_conflicts")
            result.update({k: plan[k] for k in ("source_uid", "target_uid", "source_action_uid",
                           "target_action_uid", "source_slot_handle", "target_slot_handle", "frame_total",
                           "channel_total", "channels_truncated", "offset", "next_offset",
                           "replaced_keys", "written_keys", *extra)})
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except Exception as error:
        cause = error.code if isinstance(error, QueryError) else type(error).__name__
        try:
            with recovery_scope():
                restored = _cancel(record, phase)
        except Exception:
            restored = False
        if not restored:
            raise QueryError("RESTORE_FAILED", "无法核准动作恢复，请检查绑定和副本", cause=cause,
                             restored=False, copy_action_uid=record.get("copy", [[None]])[0][0]) from error
        code = cause if isinstance(error, QueryError) else "CHANGE_FAILED"
        raise QueryError(code, "写入中断，已核准原动作与求值", cause=cause, restored=True) from error

    try:
        with recovery_scope():
            restore(record)
    except QueryError as error:
        # 预演完成写入后也可能遇到恢复冲突。交付可继续核准的凭据，禁止盲目重放编辑。
        token = token_hex(16)
        pending[token] = deepcopy(record)
        raise QueryError(error.code, "预演恢复未完成，请先核对现场再用凭据恢复",
                         recovery=token, **error.details) from error
    result["restored"] = True
    return result
