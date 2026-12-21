"""在指定支撑区间内为目标动作副本补根位移键或局部铰链旋转键。"""

from dataclasses import dataclass
from math import pi

from . import _adaptive, _ik_support, _keyframe_edit, _keyframe_state as keys
from ._core import checked
from ._keyframe_values import _MAX_FLOAT, _frame
from ._queries import _invalid
from ._retarget import _rest
from ._rig import matrix, pose_bone
from ._support_fk import prepare
from ._support_values import solve
from ._transfer import finish_pair, ik_settings, inspect_pair, validate_pair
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
    if type(subdivisions) is not int or not 2 <= subdivisions <= 16:
        _invalid("subdivisions", "须为 2 到 16 的整数")
    spec.update(action="SUPPORT_EDIT", subdivisions=subdivisions)
    return _request(spec, mode, start, end, max_correction, tolerance)


def plan_adaptive_support(*, source_uid, target_uid, source_action_uid, source_slot_handle,
                          target_action_uid, target_slot_handle, root, supports, start, end,
                          max_correction, tolerance, mapping=None, scale_bone=None, mode="PLANT",
                          max_depth=8, max_keys=1024, offset=0, limit=10):
    """按键间误差加密目标根位置曲线，预检 1 至 8 个指定支撑点能否共用根位移。

    映射与简单线性动作要求同 plan_support_edit。PLANT 固定起点，MATCH_SOURCE 跟随源位移。
    tolerance 限制各点的世界距离误差，max_correction 限制根修正幅度。保护全部旧键。
    只细分超差段。max_depth 限制每段递归插键层数，max_keys 限制新增标量键总数。
    多点检验最小包围球半径。受阻时分页查看 conflicts，成功时 items 为新增时刻及修正量。
    仅 READY 可交给 model。不会切帧，预测须用独立子帧复测。根平移影响整个下级骨架。
    """
    spec = validate_pair(source_uid, target_uid, source_action_uid, source_slot_handle, target_action_uid,
                         target_slot_handle, root, mapping, supports, scale_bone, offset, limit)
    _budget(spec, max_depth, max_keys)
    spec.update(action="ADAPTIVE_SUPPORT")
    return _request(spec, mode, start, end, max_correction, tolerance)


def plan_support_ik(*, source_uid, target_uid, source_action_uid, source_slot_handle,
                    target_action_uid, target_slot_handle, root, supports, start, end,
                    max_angle, tolerance, mapping=None, scale_bone=None, mode="PLANT",
                    max_depth=8, max_keys=1024, offset=0, limit=10):
    """预检保留根运动的局部两骨 IK。在独立动作副本中只给两节已有的局部 Z 欧拉曲线插键。

    指定 1 至 8 个源骨 TAIL。每个对应的目标骨与其父骨组成独立的共面铰链，下段须连接。
    PLANT 固定各点的世界起点，MATCH_SOURCE 跟随换算后的源位移。tolerance 为世界距离。
    max_angle 为单关节相对原插值的最大改变量（弧度，0 到 π，须大于 0）。维持弯曲分支。
    严格保护两端原键与目标根运动，保留已有手柄。不创建约束。锁定、奇异、不可达、
    链重叠、角限或预算不足均整批阻止。只读，不切帧。仅 READY 可交给 model。
    max_depth 和 max_keys 限制每段插键深度及新增标量键总数。需独立复测子帧和恢复结果。
    """
    spec = validate_pair(source_uid, target_uid, source_action_uid, source_slot_handle, target_action_uid,
                         target_slot_handle, root, mapping, supports, scale_bone, offset, limit)
    _budget(spec, max_depth, max_keys)
    if any(p["point"] != "TAIL" for p in spec["supports"]):
        _invalid("supports", "局部两骨 IK 仅支持骨尾 TAIL")
    if type(max_angle) not in (float, int) or not 0 < max_angle <= pi:
        _invalid("max_angle", "须为大于 0 且不超过 π 的弧度")
    spec.update(action="SUPPORT_IK", max_angle=float(max_angle))
    return _request(spec, mode, start, end, None, tolerance)


def _budget(spec, max_depth, max_keys):
    if not 1 <= len(spec["supports"]) <= 8:
        _invalid("supports", "须指定 1 至 8 个支撑骨端")
    for name, value, upper in (("max_depth", max_depth, 12), ("max_keys", max_keys, 4096)):
        if type(value) is not int or not 1 <= value <= upper:
            _invalid(name, f"须为 1 至 {upper} 的整数")
    spec.update(max_depth=max_depth, max_keys=max_keys)


def _request(spec, mode, start, end, max_correction, tolerance):
    if type(mode) is not str or mode not in ("PLANT", "MATCH_SOURCE"):
        _invalid("mode", "须为 PLANT 或 MATCH_SOURCE")
    for name, value in (("max_correction", max_correction), ("tolerance", tolerance)):
        if name == "max_correction" and spec["action"] == "SUPPORT_IK":
            continue
        if type(value) not in (int, float) or not 0 < value <= _MAX_FLOAT:
            _invalid(name, "须为正有限距离")
        spec[name] = float(value)
    a, b = _frame("start", start), _frame("end", end)
    if a >= b:
        _invalid("end", "支撑结束帧须晚于起始帧")
    spec.update(start=a, end=b, mode=mode)
    return SupportPlan(spec)


def _side(spec, pair, side, data, reasons):
    state, action, _, _ = data
    obj = state[3]
    mapping = keys.curves(action, dict(slot_handle=spec[side + "_slot_handle"]))
    names = {row[side] for row in pair["items"]}
    root = pair["root" if side == "source" else "target_root"]
    writable = None
    if side == "target" and spec["action"] == "SUPPORT_IK":
        writable = set()
        for support in pair["supports"]:
            lower = obj.data.bones[support["target"]]
            if not lower.use_connect or not lower.parent or lower.parent.name == root:
                reasons.append("IK_CHAIN")
                continue
            writable.update((b.name, "rotation_euler", 2) for b in (lower, lower.parent))
    curves = _channels(obj, mapping, names, root, side == "target", reasons, writable=writable)
    if reasons:
        return curves, []
    rest, world = _rest(obj), matrix(obj.matrix_world)
    key = "bone" if side == "source" else "target"
    return curves, [prepare(rest, world, root, s[key], s["point"]) for s in checked(pair["supports"])]


def _channel(obj, key):
    name, prop, i = key
    return dict(data_path=pose_bone(obj, name).path_from_id(prop), array_index=i)


def assess(spec):
    ik = spec["action"] == "SUPPORT_IK"
    plan, pair, source, target = inspect_pair(spec, "INSERT_IK_KEYS" if ik else "INSERT_SUPPORT_KEYS")
    adaptive = ik or spec["action"] == "ADAPTIVE_SUPPORT"
    plan.update(mode=spec["mode"], tolerance=spec["tolerance"],
                frame_range=[spec["start"], spec["end"]],
                offset=spec["offset"], next_offset=None, world_scale=pair["world_scale"],
                items=[], channels=[], changed_count=0, replaced_keys=0,
                inserted_keys=0, written_keys=0, anchor_total=0, sample_total=0)
    if ik:
        plan.update(max_angle=spec["max_angle"], chains=[], root_preserved=True)
    else:
        plan.update(max_correction=spec["max_correction"])
    if adaptive:
        plan.update(supports=pair["supports"], max_keys=spec["max_keys"], max_depth=spec["max_depth"],
                    conflicts=[], conflict_total=0, refinement_total=0)
    else:
        plan.update(support=pair["supports"][0], subdivisions=spec["subdivisions"])
    reasons = plan["blockers"]
    if reasons:
        return plan, None, {}
    a, src = _side(spec, pair, "source", source, reasons)
    b, dst = _side(spec, pair, "target", target, reasons)
    if reasons:
        plan["blockers"] = list(dict.fromkeys(reasons))
        return plan, None, {}
    solver, chains = (_adaptive.solve, (src, dst)) if adaptive else (solve, (src[0], dst[0]))
    options = {}
    if ik:
        solver = _ik_support.solve
        obj = target[0][3]
        plan["chains"] = [dict(upper=c.links[1][0], lower=c.links[0][0]) for c in dst]
        names = [name for row in plan["chains"] for name in row.values()]
        plan["ik_settings"] = ik_settings(obj, names)
        options["settings"] = plan["ik_settings"]
        # 上段的其他子链或骨尾以下的未指定骨也会被转动，拒绝隐式扩大范围。
        if any(len(obj.data.bones[name].children) != count
               for row in plan["chains"] for name, count in ((row["upper"], 1), (row["lower"], 0))):
            reasons.append("IK_BRANCH")
            if any(name in (link[0] for link in chain.links)
                   for i, row in enumerate(plan["chains"]) for name in row.values()
                   for j, chain in enumerate(dst) if i != j):
                reasons.append("IK_OVERLAP")
            return plan, None, {}
    info, edits, check, issues = solver(spec, pair["scale"], pair["target_root"], chains, (a, b),
                                       pair["frame"], **options)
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
