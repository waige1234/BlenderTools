"""可恢复的跨骨架单项约束调整。不创建约束，不改目标或姿势通道。"""

from dataclasses import dataclass
from struct import pack, unpack

from ._constraint_dependencies import TARGET_SPACES
from ._constraint_state import capture, effects
from ._core import QueryError
from ._plans import _validate_uid, digest
from ._queries import _invalid
from ._rig_edit import RigEdit


def _expected(record, count):
    values = record["original"].copy()
    for change in record["changes"][:count]:
        if change["property"] == "index":
            order = values["order"] = values["order"].copy()
            order.insert(change["after"], order.pop(change["before"]))
        else:
            values[change["property"]] = change["after"]
    return values


def _locate(record, *counts):
    try:
        _, guard, values, state = capture(record["spec"])
    except QueryError as exc:
        if exc.code == "TIMEOUT":
            raise
        raise QueryError("RESTORE_CONFLICT", "无法核准约束或骨架", cause=exc.code) from exc
    if guard == record["context"]:
        for count in counts:
            if values == _expected(record, count):
                return state, count
    raise QueryError("RESTORE_CONFLICT", "约束栈、骨架、依赖、帧或蒙皮发生变化，未继续覆盖")


def _verified(record, count, state=None):
    if state is None:
        state, _ = _locate(record, count)
    result = effects(record["spec"], state)
    _locate(record, count)
    if "before" in record:
        for key in ("channels", "target_pose_id"):
            if result[key] != record["before"][key]:
                raise QueryError("EVALUATION_MISMATCH", "输入通道或目标骨的求值发生变化", field=key)
    return result


@dataclass
class ConstraintPlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        plan, guard, values, state = capture(self.spec)
        if plan["blockers"]:
            return plan, None
        record = dict(kind="constraint", spec=self.spec, context=guard, original=values,
                      changes=plan["changes"])
        record["before"] = _verified(record, 0, state)
        ready = bool(record["changes"])
        plan.update(status="READY" if ready else "NO_CHANGE", ready=ready, guard=digest(record),
                    before=record["before"])
        return plan, record


def plan_constraint_edit(*, uid, bone, constraint, influence=None, target_space=None, to_index=None, limit=10):
    """预检指定姿势骨上一项已有的复制位置、旋转或缩放约束。按骨架对象 UID 和精确名称定位。

    influence 为 0 到 1 的绝对影响值，target_space 为 WORLD、POSE、LOCAL 或 LOCAL_WITH_PARENT。
    to_index 为本骨栈内从 0 起的最终位置。至少指定一项。先调整参数再移动，不改目标或所有者空间。
    要求整栈受支持、目标为另一独立骨架的骨骼、无动画及外部冲突。limit 只限制返回样本。
    仅 ready=True 可将完整 data 交给 model。核对 before、after 的 selected、stack、target_gap、
    spaces 和 skins。target_gap 比较最终结果与本项完整复制目标，复杂选项下为空。
    """
    _validate_uid("uid", uid)
    for key, value in (("bone", bone), ("constraint", constraint)):
        if type(value) is not str or not value.strip() or "\0" in value:
            _invalid(key, "须提供非空的精确名称")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            _invalid(key, "名称须能编码为 UTF-8")
    if influence is target_space is to_index is None:
        _invalid("influence", "influence、target_space、to_index 至少指定一项")
    if influence is not None:
        if type(influence) not in (int, float) or not 0 <= influence <= 1:
            _invalid("influence", "须为 0 到 1 的有限数")
        stored, = unpack("!f", pack("!f", influence))
        if influence and not stored:
            _invalid("influence", "非零影响值不能在单精度下变为零")
        influence = stored or 0.0
    if target_space is not None and (type(target_space) is not str or target_space not in TARGET_SPACES):
        _invalid("target_space", "空间须为 " + "、".join(TARGET_SPACES))
    if to_index is not None and (type(to_index) is not int or not 0 <= to_index < 2**31):
        _invalid("to_index", "目标序号须为非负 32 位有符号整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 到 100 的整数")
    return ConstraintPlan(dict(action="CONSTRAINT_EDIT", uid=uid, bone=bone, constraint=constraint,
                               influence=influence, target_space=target_space, to_index=to_index, limit=limit))


def _assign(p, change, source, target):
    name, prop = change["constraint"], change["property"]
    stack = p.constraints
    c = stack.get(name)
    if c is None:
        raise QueryError("RESTORE_CONFLICT", "约束已不存在")
    if prop == "index":
        if stack.find(name) != source:
            raise QueryError("RESTORE_CONFLICT", "约束顺序已改变")
        stack.move(source, target)
        actual = stack.find(name)
    else:
        if c.is_property_readonly(prop) or getattr(c, prop) != source:
            raise QueryError("RESTORE_CONFLICT", "约束属性已改变或只读", property=prop)
        setattr(c, prop, target)
        actual = getattr(c, prop)
    if actual != target:
        raise QueryError("CHANGE_MISMATCH", "约束写入与读回不符", property=prop)


def _write(p, change):
    _assign(p, change, change["before"], change["after"])


def _undo(p, change):
    _assign(p, change, change["after"], change["before"])


def _transaction():
    return RigEdit(_locate, _verified, _write, _undo,
                   ("constraint", "constraint_type", "from_index", "to_index"), "CONSTRAINT_BLOCKED")


def execute(request, supplied, keep, pending):
    return _transaction().execute(request, supplied, keep, pending)


def restore(record):
    return _transaction().restore(record)
