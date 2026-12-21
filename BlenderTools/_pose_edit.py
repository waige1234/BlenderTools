"""同一骨架对象内的局部姿势事务。恢复记录不持有 RNA，不切换模式或写关键帧。"""

from copy import deepcopy
from dataclasses import dataclass
from secrets import token_hex

from ._core import QueryError, check_time, recovery_scope
from ._plans import digest
from ._pose_state import capture, measure
from ._pose_values import validate
from ._rig import pose_bone


def _channels(record, count):
    values = record["original"].copy()
    for change in record["changes"][:count]:
        prop = change["property"]
        values[prop if prop in ("location", "scale") else "rotation"] = change["after"]
    return values


def _locate(record, *counts):
    try:
        plan, guard, state = capture(record["spec"])
    except QueryError as exc:
        if exc.code == "TIMEOUT":
            raise
        raise QueryError("RESTORE_CONFLICT", "无法核对原姿势目标", cause=exc.code) from exc
    if guard == record["context"]:
        for count in counts:
            if plan["channels"] == _channels(record, count):
                return state, count
    raise QueryError("RESTORE_CONFLICT", "骨架、通道、依赖、帧或蒙皮发生变化，未继续覆盖")


def _verified(record, count, state=None):
    if state is None:
        state, _ = _locate(record, count)
    result = measure(record["spec"], state)
    # 求值可运行宿主回调，之后重新定位并检查原始数据。
    _locate(record, count)
    if result["channels"] != _channels(record, count):
        raise QueryError("EVALUATION_MISMATCH", "求值通道与原始通道不符")
    return result


@dataclass
class PosePlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        plan, guard, state = capture(self.spec)
        if plan["blockers"]:
            return plan, None
        record = dict(kind="pose", spec=self.spec, context=guard, original=plan["channels"],
                      changes=plan["changes"])
        record["before"] = _verified(record, 0, state)
        ready = bool(record["changes"])
        plan.update(ready=ready, status="READY" if ready else "NO_CHANGE",
                    guard=digest(record), before=record["before"])
        return plan, record


def plan_pose_edit(*, uid, bone, location=None, rotation=None, scale=None, limit=10):
    """按骨架对象 UID 和精确骨名预检局部通道绝对值。至少给出一个完整向量。

    location 为 XYZ，scale 为正 XYZ。rotation 按现有模式输入 XYZ 欧拉弧度、单位四元数
    WXYZ 或 [弧度, 单位轴 X, Y, Z]。不改变模式、锁、静止骨或关键帧。连接骨禁止改位置。
    约束、驱动、动作、NLA 和不支持的绑定均阻止写入。蒙皮仅支持可见的单一线性骨架栈。
    limit 限制依赖、对象和每个网格世界坐标样本。before.spaces 给出五种空间的求值读数。
    仅 ready=True 可把完整 data 交给 model。写入目标对象，可能影响所有使用该对象的场景。
    """
    return PosePlan(validate(uid, bone, location, rotation, scale, limit))


def _assign(p, prop, source, target):
    if list(getattr(p, prop)) != source or p.is_property_readonly(prop):
        raise QueryError("RESTORE_CONFLICT", "姿势通道已变化或只读", property=prop)
    setattr(p, prop, target)
    if list(getattr(p, prop)) != target:
        raise QueryError("CHANGE_MISMATCH", "通道读回与写入不符", property=prop)


def _write(p, change):
    _assign(p, change["property"], change["before"], change["after"])


def _reinstate(record, index):
    """显式恢复的赋值中断时，先检查实际完成的前缀，再补回已撤销的通道。"""
    (_, layer, obj, _), count = _locate(record, index, index + 1)
    p = pose_bone(obj, record["spec"]["bone"])
    for change in record["changes"][count:]:
        _write(p, change)
    layer.update()
    return _verified(record, len(record["changes"])) == record["after"]


def _reverse(record, *counts, kept=False):
    # 异常可能出现在赋值前或赋值后。只撤回本次已核准的顺序前缀。
    (_, layer, obj, _), count = _locate(record, *counts)
    p = pose_bone(obj, record["spec"]["bone"])
    for index in range(count - 1, -1, -1):
        change = record["changes"][index]
        try:
            _assign(p, change["property"], change["after"], change["before"])
        except Exception as exc:
            if not kept:
                raise
            preserved = _reinstate(record, index)
            raise QueryError("RESTORE_FAILED", "恢复赋值中断，请核对保留状态", preserved=preserved) from exc
    layer.update()
    baseline = _verified(record, 0)
    if baseline != record["before"]:
        raise QueryError("RESTORE_FAILED", "恢复后的骨骼或蒙皮与原始读数不符")
    return baseline


def restore(record, *, kept=True):
    count = len(record["changes"])
    started = False
    try:
        if _verified(record, count) != record["after"]:
            raise QueryError("RESTORE_CONFLICT", "姿势或蒙皮求值已变化")
        check_time()
        with recovery_scope():
            started = True
            return _reverse(record, count, kept=kept)
    except Exception as exc:
        code = exc.code if isinstance(exc, QueryError) else type(exc).__name__
        status = "RESTORE_FAILED" if started else ("TIMEOUT" if code == "TIMEOUT" else "RESTORE_CONFLICT")
        preserved = isinstance(exc, QueryError) and exc.details.get("preserved", False)
        raise QueryError(status, "无法确认姿势恢复，请检查现场", cause=code, restored=False,
                         recovery_started=started, preserved=preserved) from exc


def execute(request, supplied, keep, pending):
    plan, record = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "姿势预检已变化，请重新预检")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "POSE_BLOCKED",
                         "没有可执行的姿势变更", status=plan["status"], blockers=plan["blockers"])
    (_, layer, obj, _), _ = _locate(record, 0)
    p = pose_bone(obj, plan["bone"])
    check_time()
    allowed = (0,)
    try:
        for index, change in enumerate(record["changes"]):
            check_time()
            allowed = (index, index + 1)
            _write(p, change)
            allowed = (index + 1,)
        layer.update()
        before = record["before"]
        after = record["after"] = _verified(record, plan["changed_count"])
        result = {key: plan[key] for key in ("uid", "action", "bone", "rotation_mode", "changes", "changed_count")}
        result.update(before=before, after=after, restored=False, recovery=None,
                      pose_changed=after["pose_id"] != before["pose_id"],
                      geometry_changed=after["geometry_id"] != before["geometry_id"])
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except Exception as error:
        reason = error.code if isinstance(error, QueryError) else type(error).__name__
        try:
            with recovery_scope():
                _reverse(record, *allowed)
        except Exception as failure:
            code = failure.code if isinstance(failure, QueryError) else "RESTORE_FAILED"
            raise QueryError(code, "写入中断且未能核实恢复，请检查现场",
                             restored=False, cause=reason) from failure
        code = error.code if isinstance(error, QueryError) else "CHANGE_FAILED"
        raise QueryError(code, "写入中断，已核实恢复", restored=True, cause=reason) from error
    with recovery_scope():
        restore(record, kept=False)
    result["restored"] = True
    return result
