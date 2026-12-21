"""在原对象上调整普通条带。每步只接受已预检的状态，不缓存宿主引用。"""

from copy import deepcopy
from dataclasses import dataclass
from secrets import token_hex

from ._core import QueryError, check_time, recovery_scope
from ._nla_state import assess, influence_key, match, measure, target
from ._nla_values import validate
from ._plans import digest


@dataclass
class NlaPlan:
    spec: dict

    def __call__(self):
        return assess(self.spec)[0]


def plan_nla_edit(*, uid, track_index, strip_index, action_uid, slot_handle, scale=None, repeat=None,
                  use_reverse=None, mute=None, influence=None, limit=10):
    """预检当前视图层对象的单条顶层 CLIP。须同时指定对象、轨道与条带索引、动作 UID 和槽句柄。

    设置绝对 scale、repeat、use_reverse、mute、influence 中至少一项。影响值仅支持已有的
    单键恒定控制。缩放和重复先缩短再延长，任何一步可能推动邻条即拒绝。要求简单的变换通道、
    无活动动作、驱动、独奏、动画时间或过渡。limit 限制返回的通道、混合层和世界骨骼示例。
    核对 READY、proposed 和 before 后再把完整 data 交给 model。预检不切帧、不写入。
    """
    return NlaPlan(validate(uid, track_index, strip_index, action_uid, slot_handle, scale,
                            repeat, use_reverse, mute, influence, limit))


def _assign(strip, prop, value):
    if prop == "influence":
        # 单键恒定外推无需重算曲线。update() 可能移动原有的自动手柄。
        influence_key(strip).co.y = value
    else:
        setattr(strip, prop, value)


def _refresh(state):
    state[3].update_tag()
    state[2].update()


def _step(record, count, forward):
    state, _ = match(record, (count,))
    step = record["changes"][count if forward else count - 1]
    strip = target(state, record["spec"])[1]
    new = count + (1 if forward else -1)
    check_time()
    # 宿主属性写入抛错时，可能已生效。恢复只接受这次调用紧邻的两个状态。
    record["remaining"] = (count, new)
    _assign(strip, step["property"], step["after" if forward else "before"])
    match(record, (new,))
    record["remaining"] = (new,)


def restore(record):
    started = False
    try:
        _, count = match(record, record["remaining"])
        if "after" in record and not record.get("restore_interrupted"):
            if measure(record, count) != record["after"]:
                raise QueryError("RESTORE_CONFLICT", "条带求值已改变")
        check_time()
        with recovery_scope():
            started = True
            while count:
                _step(record, count, False)
                count -= 1
            _refresh(match(record, (0,))[0])
            baseline = measure(record, 0)
            if baseline != record["before"]:
                raise QueryError("RESTORE_FAILED", "求值未回到基线")
            return baseline
    except Exception as error:
        if started:
            record["restore_interrupted"] = True
        code = "RESTORE_FAILED" if started else "RESTORE_CONFLICT"
        if not started and isinstance(error, QueryError) and error.code == "TIMEOUT":
            code = error.code
        raise QueryError(code, "未能确认条带恢复，请先检查现场", restored=False,
                         recovery_started=started, cause=type(error).__name__) from error


def _save(record, pending):
    token = token_hex(16)
    pending[token] = deepcopy(record)
    return token


def _recover(record, pending, cause=None):
    try:
        with recovery_scope():
            restore(record)
    except QueryError as failure:
        details = dict(failure.details, recovery=_save(record, pending))
        if cause is not None:
            details["write_cause"] = cause
        raise QueryError(failure.code, "请核对现场后按凭据恢复，禁止重放写入", **details) from failure


def execute(request, supplied, keep, pending):
    plan, record = assess(request.spec)
    if supplied != plan:
        raise QueryError("STALE_PLAN", "条带、动作、上下文或参数已变化，请重新预检")
    if not plan["ready"]:
        raise QueryError("BLOCKED" if plan["blockers"] else "NO_CHANGE",
                         "没有可执行的条带调整", blockers=plan["blockers"])
    check_time()
    record["remaining"] = (0,)
    try:
        for count in range(len(record["changes"])):
            _step(record, count, True)
        count = len(record["changes"])
        _refresh(match(record, (count,))[0])
        after = record["after"] = measure(record, count)
        result = {k: plan[k] for k in ("uid", "action", "track_index", "strip_index", "slot_handle",
                                      "changes", "changed_count", "before")}
        result.update(after=after, pose_changed=after["pose_id"] != record["before"]["pose_id"],
                      source_action_uid=request.spec["action_uid"], protected_verified=True,
                      recovery=None, restored=False)
        digest(result)
        check_time()
        if keep:
            result["recovery"] = _save(record, pending)
            return result
    except Exception as error:
        cause = error.code if isinstance(error, QueryError) else type(error).__name__
        _recover(record, pending, cause)
        code = cause if isinstance(error, QueryError) else "CHANGE_FAILED"
        raise QueryError(code, "条带调整中断，已核准基线", cause=cause, restored=True) from error

    _recover(record, pending)
    result["restored"] = True
    return result
