"""指定支撑区间内只给目标动作副本的根位移曲线补键。"""

from dataclasses import dataclass

from . import _keyframe_edit, _keyframe_state as keys
from ._core import checked
from ._keyframe_values import _MAX_FLOAT, _frame
from ._queries import _invalid
from ._retarget import _rest
from ._rig import matrix, pose_bone
from ._support_fk import prepare
from ._support_values import solve
from ._transfer import finish_pair, inspect_pair, validate_pair
from ._transfer_channels import _channels


@dataclass
class SupportPlan:
    spec: dict

    def __call__(self):
        return assess(self.spec)[0]


def plan_support_edit(*, source_uid, target_uid, source_action_uid, source_slot_handle,
                      target_action_uid, target_slot_handle, root, supports, start, end,
                      max_correction, mapping=None, scale_bone=None, mode="PLANT", subdivisions=2,
                      tolerance=2e-5, offset=0, limit=10):
    """预检指定区间的单个支撑点修正，不切帧。身份和映射同 plan_retarget_transfer。

    supports 仅一个源骨 HEAD 或 TAIL。按区间起点比较世界位移。PLANT 固定目标点，
    MATCH_SOURCE 只消除换轴和缩放后的额外偏差。max_correction 是允许的最大世界修正距离。
    适用于简单 XYZ 骨架和线性曲线。两端映射通道均须在 start、end 有键，旧键时刻超差时阻止。
    区间内在每相邻保护时刻之间等分 subdivisions 段（2 至 16），最多 4096 个时刻。
    items 仅分页显示键间预测。仅 READY 可交给 model，在目标副本已有根位置通道中插键。
    影响整个根骨子树。执行只核对当前帧，需另测键与未参与修正的时刻。
    """
    spec = validate_pair(source_uid, target_uid, source_action_uid, source_slot_handle, target_action_uid,
                         target_slot_handle, root, mapping, supports, scale_bone, offset, limit)
    if len(supports) != 1:
        _invalid("supports", "仅支持一个明确的支撑骨端")
    if type(mode) is not str or mode not in ("PLANT", "MATCH_SOURCE"):
        _invalid("mode", "须为 PLANT 或 MATCH_SOURCE")
    if type(subdivisions) is not int or not 2 <= subdivisions <= 16:
        _invalid("subdivisions", "须为 2 到 16 的整数")
    for name, value in (("max_correction", max_correction), ("tolerance", tolerance)):
        if type(value) not in (int, float) or not 0 < value <= _MAX_FLOAT:
            _invalid(name, "须为正有限距离")
    a, b = _frame("start", start), _frame("end", end)
    if a >= b:
        _invalid("end", "支撑结束帧须晚于起始帧")
    spec.update(action="SUPPORT_EDIT", start=a, end=b, mode=mode, max_correction=float(max_correction),
                subdivisions=subdivisions, tolerance=float(tolerance))
    return SupportPlan(spec)


def _side(spec, pair, side, data, reasons):
    state, action, _, _ = data
    obj = state[3]
    mapping = keys.curves(action, dict(slot_handle=spec[side + "_slot_handle"]))
    names = {row[side] for row in pair["items"]}
    root = pair["root" if side == "source" else "target_root"]
    support = pair["supports"][0]
    bone = support["bone" if side == "source" else "target"]
    curves = _channels(obj, mapping, names, root, side == "target", reasons)
    chain = None if reasons else prepare(_rest(obj), matrix(obj.matrix_world), root, bone, support["point"])
    return curves, chain


def _channel(obj, key):
    name, prop, i = key
    return dict(data_path=pose_bone(obj, name).path_from_id(prop), array_index=i)


def assess(spec):
    plan, pair, source, target = inspect_pair(spec, "INSERT_SUPPORT_KEYS")
    plan.update(mode=spec["mode"], max_correction=spec["max_correction"], tolerance=spec["tolerance"],
                frame_range=[spec["start"], spec["end"]], subdivisions=spec["subdivisions"],
                offset=spec["offset"], next_offset=None, world_scale=pair["world_scale"],
                support=pair["supports"][0], items=[], channels=[], changed_count=0, replaced_keys=0,
                inserted_keys=0, written_keys=0, anchor_total=0, sample_total=0)
    reasons = plan["blockers"]
    if reasons:
        return plan, None, {}
    a, src = _side(spec, pair, "source", source, reasons)
    b, dst = _side(spec, pair, "target", target, reasons)
    if reasons:
        plan["blockers"] = list(dict.fromkeys(reasons))
        return plan, None, {}
    info, edits, check, issues = solve(spec, pair["scale"], pair["target_root"], (src, dst), (a, b), pair["frame"])
    plan.update(info, blockers=issues, protected_keys=sum(len(points) for points in b.values()),
                frame_total=info["anchor_total"] + info["sample_total"])
    if issues:
        return plan, None, {}
    inputs = [_channel(source[0][3], key) for key in checked(a)]
    changes, summaries = {}, []
    for key, original in checked(b.items()):
        row = _channel(target[0][3], key)
        planned = edits.get(key, original)
        row.update(original_count=len(original), planned_count=len(planned), inserted=len(planned)-len(original))
        summaries.append(row)
        if key in edits:
            changes[row["data_path"], row["array_index"]] = planned
    inserted = sum(c["inserted"] for c in summaries)
    channels = [r for r in summaries if r["inserted"]]
    plan.update(channels=channels, channel_total=len(channels), channels_truncated=False,
                inserted_keys=inserted, written_keys=inserted, changed_count=len(changes))
    return finish_pair(plan, pair, source, target, plan["frame_range"], inputs, summaries, changes, check)


def execute(request, supplied, keep, pending):
    return _keyframe_edit.execute_copy(*assess(request.spec), supplied, keep, pending)
