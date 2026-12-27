"""单个几何节点修改器输入的预检、局部写入和冲突保护。"""

from copy import deepcopy
from math import isfinite
from secrets import token_hex
from struct import error as StructError, pack, unpack

from ._core import QueryError, check_time, checked, recovery_scope
from ._geometry_input_state import effect, keys, locate, protected, selected
from ._materials import describe
from ._plans import _validate_uid, digest
from ._queries import _invalid


_TYPES = dict(NodeSocketFloat="FLOAT", NodeSocketInt="INT", NodeSocketBool="BOOLEAN",
              NodeSocketVector="FLOAT_VECTOR", NodeSocketColor="FLOAT_COLOR")
_WIDTH = dict(FLOAT_VECTOR=3, FLOAT_COLOR=4)
_FIELDS = ("value", "use_attribute", "attribute_name")


def _text(key, value):
    try:
        if type(value) is str and value.strip() and "\0" not in value and len(value.encode()) <= 255:
            return
    except UnicodeError:
        pass
    _invalid(key, "需要非空文本，UTF-8 最多 255 字节")


def _float(value):
    if type(value) in (float, int):
        try:
            x = unpack("f", pack("f", value))[0]
            if isfinite(x):
                return x
        except (OverflowError, ValueError, StructError):
            pass
    _invalid("value", "需要有限的单精度数值")


def _constant(socket, kind, value):
    if kind == "BOOLEAN":
        if type(value) is not bool:
            _invalid("value", "布尔输入只接受 true 或 false")
        return value
    if kind == "INT":
        if type(value) is not int:
            _invalid("value", "整数输入只接受整数")
        values = [value]
    elif kind in _WIDTH:
        if type(value) is not list or len(value) != _WIDTH[kind]:
            _invalid("value", "向量需要三个分量，颜色需要四个分量")
        values = [_float(x) for x in value]
    else:
        values = [_float(value)]
    low = getattr(socket, "min_value", -float("inf"))
    high = getattr(socket, "max_value", float("inf"))
    if any(not low <= x <= high for x in values):
        _invalid("value", "数值超出组接口范围")
    return values if kind in _WIDTH else values[0]


def _request(target, spec):
    _, _, _, obj, index, mod, socket = target
    kind = _TYPES.get(socket.socket_type)
    if not kind or socket.hide_in_modifier or socket.hide_value or socket.default_input != "VALUE":
        raise QueryError("UNSUPPORTED_INPUT", "只调整可见且具有普通默认值的数值、布尔、向量和颜色输入")
    name = spec["attribute"]
    current = selected(mod, socket.identifier)
    stored = current["value"]
    if (type(stored) is not {"INT": int, "FLOAT": float, "BOOLEAN": bool}.get(kind, list)
            or kind in _WIDTH and (len(stored) != _WIDTH[kind] or any(type(v) is not float for v in stored))):
        raise QueryError("UNBOUND_INPUT", "保存值类型与插口不匹配")
    if name is None:
        return current, dict(current, use_attribute=False, value=_constant(socket, kind, spec["value"])), None
    ports = [s for n in checked(mod.node_group.nodes) if n.type == "GROUP_INPUT"
             for s in n.outputs if s.identifier == socket.identifier and s.is_linked]
    if socket.force_non_field or not ports or any(s.display_shape not in ("DIAMOND", "DIAMOND_DOT") for s in ports):
        raise QueryError("NOT_FIELD", "未确认该输入已连接且支持字段")
    if any(m.show_viewport for m in list(obj.modifiers)[:index]):
        raise QueryError("ATTRIBUTE_SCOPE", "存在启用的前序修改器，无法从原网格核准属性")
    attr = obj.data.attributes.get(name)
    if attr is None:
        raise QueryError("ATTRIBUTE_NOT_FOUND", "原网格没有指定属性")
    if (attr.is_internal or name.startswith(".") or obj.vertex_groups.get(name) is not None
            or attr.data_type != kind or attr.domain != "POINT" or not len(attr.data)):
        raise QueryError("UNSAFE_ATTRIBUTE", "仅支持非空、同类型、无顶点组重名的公开点域属性")
    info = dict(name=name, domain=attr.domain, data_type=kind, count=len(attr.data))
    return current, dict(current, use_attribute=True, attribute_name=name), info


class GeometryInputPlan:
    def __init__(self, spec):
        self.spec = spec

    def __call__(self):
        spec = self.spec
        target = locate(spec)
        previous, requested, binding = _request(target, spec)
        guard, users = protected(spec, target)
        before = effect(spec["uid"])
        target = locate(spec)
        _, _, _, obj, index, mod, socket = target
        if (protected(spec, target)[0] != guard or selected(mod, spec["identifier"]) != previous):
            raise QueryError("CONTEXT_CHANGED", "求值期间输入或保护范围发生变化")
        ready = previous != requested
        return dict(args=spec, before=before, original=previous, requested=requested, binding=binding,
                    index=index, socket=socket.name, socket_type=socket.socket_type,
                    group=describe(mod.node_group), data_users=obj.data.users, modifier_users=len(users),
                    users=users[:16], guard=guard, ready=ready, status="READY" if ready else "NO_CHANGE",
                    change="ATTRIBUTE" if requested["use_attribute"] else "VALUE")


def plan_geometry_input_edit(*, uid, modifier_uid, group_uid, identifier, value=None, attribute=None):
    """只读预检单个几何节点修改器输入。对象、修改器、节点组和输入标识须同时匹配。

    value 和 attribute 二选一。常量支持浮点、整数、布尔、三维向量和 RGBA。命名属性
    限无启用前序修改器、可接字段的同类型公开点域输入。仅写修改器已有字段，保留共享组。
    限对象模式本地网格及可完整统计的网格和内部实例。READY 交给 model，restore_model 恢复。
    """
    for key, v in (("uid", uid), ("modifier_uid", modifier_uid), ("group_uid", group_uid)):
        _validate_uid(key, v)
    _text("identifier", identifier)
    if (value is None) == (attribute is None):
        _invalid("value", "常量和命名属性必须且只能指定一项")
    if attribute is not None:
        _text("attribute", attribute)
    elif type(value) in (tuple, list):
        if len(value) not in (3, 4):
            _invalid("value", "仅支持三维向量和 RGBA")
        value = [_float(v) for v in value]
    elif type(value) is not bool:
        _float(value)
    return GeometryInputPlan(dict(action="GEOMETRY_INPUT_EDIT", uid=uid, modifier_uid=modifier_uid,
                                  group_uid=group_uid, identifier=identifier, value=value, attribute=attribute))


def _conflict():
    raise QueryError("RESTORE_CONFLICT", "输入、共享使用者、节点树、时间或几何已变化，未覆盖外部修改",
                     restored=False, recovery_started=False)


def _checked_target(record):
    spec = record["spec"]
    try:
        target = locate(spec)
        if (protected(spec, target)[0] == record["guard"] and
                digest(selected(target[5], spec["identifier"])) == digest(record["expected"])):
            return target
    except Exception as error:
        if isinstance(error, QueryError) and error.code == "TIMEOUT":
            raise
    _conflict()


def _write(record, target, desired):
    _, _, layer, obj, _, mod, socket = target
    # 仅触碰改变项。先准备常量或属性名，再切换模式。每步登记实际写回值，供中途失败补偿。
    names = dict(zip(_FIELDS, keys(socket.identifier)))
    for field in ("value", "attribute_name", "use_attribute"):
        if record["expected"][field] != desired[field]:
            mod[names[field]] = desired[field]
            record["expected"][field] = selected(mod, socket.identifier)[field]
            if record["expected"][field] != desired[field]:
                raise QueryError("WRITE_MISMATCH", "宿主输入读回与计划不符")
    obj.update_tag()
    layer.update()


def restore(record):
    spec = record["spec"]
    target = _checked_target(record)
    if "after" in record:
        try:
            actual = effect(spec["uid"])
        except Exception as error:
            if isinstance(error, QueryError) and error.code == "TIMEOUT":
                raise
            _conflict()
        if actual != record["after"]:
            _conflict()
        target = _checked_target(record)
    check_time()
    with recovery_scope():
        try:
            _write(record, target, record["original"])
            baseline = effect(spec["uid"])
            _checked_target(record)
            if baseline != record["before"] or record["expected"] != record["original"]:
                raise QueryError("RESTORE_FAILED", "恢复后读数不同")
            return baseline
        except (Exception, KeyboardInterrupt) as error:
            raise QueryError("RESTORE_FAILED", "恢复已开始，无法确认输入或求值结果，请核对现场",
                             restored=False, recovery_started=True) from error


def _compensate(record, pending, reason):
    with recovery_scope():
        try:
            restore(record)
        except QueryError as failed:
            if failed.code != "RESTORE_CONFLICT":
                raise
            token = token_hex(16)
            pending[token] = deepcopy(record)
            raise QueryError(failed.code, "调整后有外部变化，保留恢复凭据", cause=reason,
                             recovery=token, restored=False, recovery_started=False) from failed


def execute(run, supplied, keep, pending):
    plan = run()
    if digest(plan) != digest(supplied):
        raise QueryError("STALE_PLAN", "预检内容或现场已变，请重新预检")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE", "输入已满足指定设置")
    spec = plan["args"]
    record = dict(kind="geometry_input", spec=spec, guard=plan["guard"], original=plan["original"],
                  before=plan["before"], expected=deepcopy(plan["original"]))
    target = _checked_target(record)
    check_time()
    try:
        with recovery_scope():
            _write(record, target, plan["requested"])
        _checked_target(record)
        before, after = plan["before"], effect(spec["uid"])
        _checked_target(record)
        record["after"] = after
        result = dict(action=spec["action"], uid=spec["uid"], before=before, after=after,
                      original=plan["original"], applied=deepcopy(record["expected"]), protected_verified=True,
                      geometry_changed=before["geometry_id"] != after["geometry_id"],
                      attributes_changed=before["attribute_id"] != after["attribute_id"],
                      restored=False, recovery=None)
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except (Exception, KeyboardInterrupt) as error:
        reason = error.code if isinstance(error, QueryError) else (
            "CANCELLED" if isinstance(error, KeyboardInterrupt) else "CHANGE_FAILED")
        _compensate(record, pending, reason)
        raise QueryError(reason, "调整未完成，已核实恢复", restored=True) from error
    _compensate(record, pending, "PREVIEW")
    result["restored"] = True
    return result
