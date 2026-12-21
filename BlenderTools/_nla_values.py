"""普通 NLA 条带的绝对设置与可逆长度预检。所有输入均为值。"""

from struct import Struct

from ._animation import validate_handle
from ._plans import _validate_uid
from ._queries import _invalid


_FLOAT = Struct("!f")


def single(number):
    return _FLOAT.unpack(_FLOAT.pack(number))[0]


def validate(uid, track_index, strip_index, action_uid, slot_handle, scale, repeat,
             use_reverse, mute, influence, limit):
    _validate_uid("uid", uid)
    _validate_uid("action_uid", action_uid)
    validate_handle(slot_handle)
    for name, value in (("track_index", track_index), ("strip_index", strip_index)):
        if type(value) is not int or not 0 <= value < 2**31:
            _invalid(name, "须为从零开始的非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 到 100 的整数")
    if scale is repeat is use_reverse is mute is influence is None:
        _invalid("scale", "请指定至少一项条带调整")
    spec = dict(action="NLA_EDIT", uid=uid, track_index=track_index, strip_index=strip_index,
                action_uid=action_uid, slot_handle=slot_handle, limit=limit)
    for name, value in (("mute", mute), ("use_reverse", use_reverse)):
        if value is not None and type(value) is not bool:
            _invalid(name, "须为布尔值")
        spec[name] = value
    for name, value, low, high in (("scale", scale, 0.0001, 1000), ("repeat", repeat, 0.1, 1000),
                                   ("influence", influence, 0, 1)):
        if value is not None:
            if type(value) not in (int, float) or not min(single(low), low) <= value <= high:
                _invalid(name, f"须为 {low} 至 {high} 的有限数")
            if value and not single(value):
                _invalid(name, "非零数不能舍入为零")
            value = single(value)
        spec[name] = value
    return spec


def _end(values):
    span = single(values["action_frame_end"] - values["action_frame_start"])
    duration = single(single(span * values["scale"]) * values["repeat"])
    return single(values["frame_start"] + duration)


def propose(spec, original, next_start):
    """先缩短再延长。检查每个中间结果，避免宿主为条带让位而自动移动相邻项。"""
    reasons, changes = [], []
    current = original.copy()
    if current["action_frame_end"] <= current["action_frame_start"] or current["frame_end"] <= current["frame_start"]:
        reasons.append("INVALID_RANGE")
    if spec["influence"] is not None and current["influence"] is None:
        reasons.append("INFLUENCE_CONTROL_REQUIRED")
    order = [p for p in ("scale", "repeat") if spec[p] is not None and spec[p] != original[p]]
    order.sort(key=lambda p: spec[p] > original[p])
    if order and _end(original) != original["frame_end"]:
        reasons.append("LENGTH_MISMATCH")
    for prop in (*order, "use_reverse", "mute", "influence"):
        new, old = spec[prop], current[prop]
        if new is None or old is None or new == old:
            continue
        current[prop] = new
        if prop in ("scale", "repeat"):
            end = _end(current)
            if not current["frame_start"] < end <= 1048574:
                reasons.append("INVALID_RANGE")
            if next_start is not None and end > next_start:
                reasons.append("STRIP_OVERLAP")
            current["frame_end"] = end
        changes.append(dict(property=prop, before=old, after=new, frame_end=current["frame_end"]))
    return changes, current, list(dict.fromkeys(reasons))


def expected(record, count):
    result = record["original"].copy()
    for step in record["changes"][:count]:
        result[step["property"]] = step["after"]
        result["frame_end"] = step["frame_end"]
    return result
