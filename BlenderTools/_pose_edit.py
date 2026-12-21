"""同一骨架对象内的局部姿势事务。恢复记录不持有 RNA，不切换模式或写关键帧。"""

from dataclasses import dataclass

from ._core import QueryError
from ._plans import digest
from ._pose_state import capture, measure
from ._pose_values import validate
from ._rig import pose_bone
from ._rig_edit import RigEdit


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


def _undo(p, change):
    _assign(p, change["property"], change["after"], change["before"])


def _transaction():
    return RigEdit(_locate, _verified, _write, _undo, ("rotation_mode",), "POSE_BLOCKED")


def restore(record):
    return _transaction().restore(record)


def execute(request, supplied, keep, pending):
    return _transaction().execute(request, supplied, keep, pending)
