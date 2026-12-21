"""跨角色结构预检与当前时刻取样。仅读原始静止骨与已求值姿势，不切帧或写入动作。"""

from math import isfinite
import os

from ._animation import owner_info
from ._armature import _BONE_ATTRS
from ._core import QueryError, checked
from ._nla import iter_strips
from ._plans import digest
from ._queries import _invalid, _page, _uid
from ._retarget_map import analyze
from ._retarget_motion import compare
from ._retarget_values import axes, sample, validate, validate_reference
from ._rig import evaluated_armature, matrix, pose_bone, resolve_armature, rig_info, vector


def _rest(obj):
    result = {}
    for b in checked(obj.data.bones):
        result[b.name] = dict(parent=b.parent.name if b.parent else None,
                              head=vector(b.head_local), tail=vector(b.tail_local), matrix=matrix(b.matrix_local),
                              **{key: getattr(b, attr) for key, attr in _BONE_ATTRS.items()})
    return result


def _bindings(scene, obj):
    """动作归属不随当前采样帧变化。条带的动态权重、每帧姿势和对象变换不进入身份。"""
    info = owner_info(scene, obj, obj, "OBJECT")
    ad = obj.animation_data
    strips = [(i, path, s.type, _uid(s.action), s.action_slot_handle)
              for i, _, path, s in iter_strips(ad)]
    fields = ("action", "slot", "slot_status", "use_nla", "use_tweak_mode")
    result = {key: info[key] for key in fields}
    result.update(track_total=len(ad.nla_tracks) if ad else 0, strip_total=len(strips),
                  driver_total=len(ad.drivers) if ad else 0)
    return result, digest((result, strips))


def _inspect(bpy, scene, layer, obj, evaluated, rest, limit):
    info = rig_info(bpy, scene, obj, limit)
    animation, binding = _bindings(scene, obj)
    constraints = len(obj.constraints) + sum(len(p.constraints) for p in checked(obj.pose.bones))
    world = matrix(evaluated.matrix_world)
    scale, _, issue = axes(world)
    info.update(animation=animation, constraint_total=constraints, world=world,
                object_scale=scale, root_total=sum(b["parent"] is None for b in checked(rest.values())),
                visible=obj.visible_get(view_layer=layer), blockers=[], warnings=[])
    if issue:
        info["blockers"].append(issue)
    if obj.data.pose_position != "POSE":
        info["blockers"].append("REST_DISPLAY")
    if not info["visible"]:
        info["warnings"].append("NOT_VISIBLE")
    if info["shared"]:
        info["warnings"].append("SHARED_ARMATURE")
    if constraints:
        info["warnings"].append("CONSTRAINTS")
    if animation["driver_total"]:
        info["warnings"].append("DRIVERS")
    if animation["track_total"]:
        info["warnings"].append("NLA_TRACKS")
    if animation["slot_status"] == "UNASSIGNED":
        info["warnings"].append("UNBOUND_ACTION")
    if not animation["action"] and not animation["strip_total"]:
        info["warnings"].append("NO_ACTION_OR_STRIP")
    if not info["editable"] or not info["data_editable"]:
        info["warnings"].append("READ_ONLY")
    identity = (obj.session_uid, obj.as_pointer(), obj.data.session_uid, obj.data.as_pointer(),
                _uid(obj.parent), obj.parent_bone, rest, binding)
    return info, identity


def _point(owner, bone, point):
    channel = pose_bone(owner, bone)
    return vector(owner.matrix_world @ (channel.head if point == "HEAD" else channel.tail))


def _position(owner, root, supports, side, report):
    channel = pose_bone(owner, root)
    _, rotation, issue = axes(matrix(owner.matrix_world @ channel.matrix))
    if issue:
        report["blockers"].append("ROOT_" + issue)
        return None
    return dict(world=report["world"], rotation=rotation, root=_point(owner, root, "HEAD"),
                supports=[_point(owner, s[side], s["point"]) for s in checked(supports)])


def _read(spec, limit):
    bpy, scene, layer, source = resolve_armature(None, spec["source_uid"])
    _, _, _, target = resolve_armature(None, spec["target_uid"])
    a, b = evaluated_armature(bpy, layer, source), evaluated_armature(bpy, layer, target)
    left, right = _rest(source), _rest(target)
    if not left or not right:
        raise QueryError("EMPTY_ARMATURE", "两端都需要静止骨骼")
    pairs = spec["mapping"]
    if pairs is None:
        pairs = [dict(source=name, target=name) for name in checked(left)]
    plan = analyze(left, right, pairs, spec["root"], spec["supports"], spec["scale_bone"])
    src, source_id = _inspect(bpy, scene, layer, source, a, left, limit)
    dst, target_id = _inspect(bpy, scene, layer, target, b, right, limit)
    if source.data == target.data:
        plan["warnings"].append("SAME_ARMATURE_DATA")
    if src["animation"]["action"] and src["animation"]["action"] == dst["animation"]["action"]:
        plan["warnings"].append("SHARED_ACTION")
    for row in checked(plan["items"]):
        if row["blockers"]:
            continue
        s, t = left[row["source"]], right[row["target"]]
        if any(s[k] != t[k] for k in ("inherit_scale", "inherit_rotation", "local_location")):
            row["warnings"].append("INHERITANCE_MISMATCH")
            plan["warnings"].append("INHERITANCE_MISMATCH")
    points = None
    if not plan["blockers"] and not src["blockers"] and not dst["blockers"]:
        points = (_position(a, spec["root"], plan["supports"], "bone", src),
                  _position(b, plan["target_root"], plan["supports"], "target", dst))
    for key in ("blockers", "warnings"):
        plan[key] = list(dict.fromkeys(plan[key] + src[key] + dst[key]))
    render = scene.render
    frame = scene.frame_current + scene.frame_subframe
    settings = (render.fps, render.fps_base, render.frame_map_old, render.frame_map_new,
                scene.unit_settings.system, scene.unit_settings.scale_length)
    # 限同一进程、文件、视图层、骨架、静止结构、映射和动作绑定。指针只参与计算，不公开。
    binding_id = digest((os.getpid(), bpy.data.filepath, scene.session_uid, scene.as_pointer(),
                         layer.as_pointer(), settings, source_id, target_id, pairs, spec["root"],
                         spec["supports"], spec["scale_bone"]))
    ready = not plan["blockers"]
    world_scale = plan["scale"] * dst["object_scale"] / src["object_scale"] if ready else None
    plan.update(source=src, target=dst, mapping_mode="EXACT" if spec["mapping"] is None else "EXPLICIT",
                ready=ready, status="READY" if ready else "BLOCKED", frame=frame, binding_id=binding_id,
                world_scale=world_scale, fps=render.fps, fps_base=render.fps_base,
                rest_space="ARMATURE", motion_space="WORLD")
    return plan, points


def plan_retarget(*, source_uid, target_uid, root, mapping=None, supports=(), scale_bone=None,
                  offset=0, limit=10):
    """只读预检两套骨架的层级、参考姿势及比例。READY 仅表示可做运动对照，不生成 model 写入计划。

    root 为源根骨名。mapping 为 source、target 精确骨名的列表，省略时检查每根源骨的同名目标。
    supports 可指定至多 32 个源骨 bone 及 point（HEAD 或 TAIL）。scale_bone 指定比例依据的源骨，
    默认取结构有效对应的目标长度与源长度比的中位数。比例与参考姿势按骨架空间计算。
    rest_angle_deg 含相对父骨的滚转差，direction_angle_deg 为头尾方向夹角。limit 和 offset
    对映射行及未映射名单分页，整体覆盖率、比例、警告与阻止原因始终检查全表。
    """
    spec = validate(source_uid, target_uid, mapping, root, supports, scale_bone)
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "须为 1 至 100 的整数")
    if type(offset) is not int or offset < 0:
        _invalid("offset", "须为非负整数")

    def read():
        result, _ = _read(spec, limit)
        result.update(_page(result["items"], offset, limit, lambda x: x))
        for key in ("unmapped_source", "unmapped_target"):
            result[key] = _page(result[key], offset, limit, lambda x: x)
        return result

    return read


def retarget_motion(*, source_uid, target_uid, root, mapping=None, supports=(), scale_bone=None,
                    reference=None, tolerance=0.0001):
    """取两套骨架当前场景帧含子帧的实际世界姿势。参数同 plan_retarget，不切帧、不写入。

    首次取 data.sample。到另一个时刻传回完整 reference，比较相对同一参考时刻的根位移和转角。
    按参考对象世界轴及比例对齐，分别列对象带动、姿势贡献、支撑点 XY 水平漂移和有符号 Z 位移。
    tolerance 为世界单位的距离容差，旋转另报度数。SOURCE_MOVED 表示源支撑点本身有移动。
    两个端点不能证明期间持续接触。需逐帧取样，保持同一绑定及动作内容，不跨文件重开。
    """
    spec = validate(source_uid, target_uid, mapping, root, supports, scale_bone)
    count = len(spec["supports"])
    previous = validate_reference(reference, count)
    if type(tolerance) not in (int, float) or not 0 <= tolerance <= 1e100 or not isfinite(tolerance):
        _invalid("tolerance", "须为非负有限距离")

    def read():
        plan, points = _read(spec, 10)
        if not plan["ready"]:
            raise QueryError("BLOCKED", "骨架结构或坐标系未通过预检", blockers=plan["blockers"])
        if previous and (previous["binding_id"] != plan["binding_id"] or previous["scale"] != plan["scale"]):
            raise QueryError("REFERENCE_MISMATCH", "参考样本的场景、骨架、映射或动作绑定已变化")
        current = sample(plan["binding_id"], plan["frame"], plan["scale"], *points, count)
        comparison = compare(previous, current, tolerance) if previous else None
        if comparison:
            for row, point in zip(comparison["supports"], plan["supports"], strict=True):
                row.update(bone=point["bone"], target=point["target"], point=point["point"])
        return dict(sample=current, comparison=comparison, warnings=plan["warnings"],
                    root=plan["root"], target_root=plan["target_root"], supports=plan["supports"],
                    frame=plan["frame"], fps=plan["fps"], fps_base=plan["fps_base"], space="WORLD")

    return read
