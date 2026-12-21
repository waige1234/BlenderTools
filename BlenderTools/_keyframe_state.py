"""动作副本的作用域。将原始键、ID 引用、上下文与当前帧的最终变换分开核对。"""

import os
from math import isclose

from ._animation import _links, require_slot, resolve_action, resolve_owner
from ._constraints import _row as constraint_row
from ._core import QueryError, checked
from ._fcurves import _curves
from ._keyframe_data import points, snapshot
from ._keyframe_values import arrange, destination_end
from ._plans import _identity, digest
from ._queries import _ref, _uid
from ._rig import matrix


def _require(ok, message="动作、绑定、使用者或现场已变化"):
    if not ok:
        raise QueryError("RESTORE_CONFLICT", message)


def locate(spec):
    bpy, scene, layer, obj, _ = resolve_owner(None, spec["uid"], "OBJECT")
    if bpy.context.mode not in ("OBJECT", "POSE") or obj.mode not in ("OBJECT", "POSE"):
        raise QueryError("WRONG_MODE", "关键帧编辑要求对象或姿势模式")
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "当前视图层不含目标对象")
    return bpy, scene, layer, obj


def _stack(stack):
    fields = ("name", "type", "mute", "enabled", "influence", "owner_space", "target_space",
              "target", "subtarget", "space_object", "space_subtarget", "settings")
    return [(c.as_pointer(), constraint_row(i, c, None, fields, 100))
            for i, c in enumerate(checked(stack))]


def _structure(obj):
    return (obj.rotation_mode, tuple(obj.lock_location), tuple(obj.lock_rotation), tuple(obj.lock_scale),
            _stack(obj.constraints))


def context(state):
    bpy, scene, layer, obj = state
    ad = obj.animation_data
    bones = []
    if obj.type == "ARMATURE":
        for p in checked(obj.pose.bones):
            b = p.bone
            bones.append((p.name, p.as_pointer(), _structure(p), b.parent.name if b.parent else None,
                          b.use_connect, matrix(b.matrix_local), list(b.tail_local)))
    return digest((os.getpid(), bpy.data.filepath, _identity(scene), layer.as_pointer(), layer.name,
                   scene.frame_current, scene.frame_subframe, scene.render.fps, scene.render.fps_base,
                   scene.render.frame_map_old, scene.render.frame_map_new, bpy.context.mode,
                   _uid(layer.objects.active), sorted(o.session_uid for o in checked(bpy.context.selected_objects)),
                   _identity(obj), obj.mode, _uid(obj.data), _uid(obj.parent), _structure(obj), bones,
                   getattr(obj.data, "pose_position", None), obj.visible_get(view_layer=layer),
                   ad.as_pointer(), ad.action_blend_type, ad.action_influence, ad.action_extrapolation,
                   ad.use_nla, ad.use_tweak_mode, len(ad.nla_tracks), len(ad.drivers)))


def action_id(action):
    return (_identity(action), action.use_fake_user, action.use_extra_user, action.is_editable,
            _uid(action.library), bool(action.override_library), bool(action.asset_data))


def _ownership(bpy, action):
    users = bpy.data.user_map(subset=[action])[action]
    rows, reasons = [], []
    for owner, _, link, _, track, _ in _links(action, users):
        if track is not None:
            reasons.append("NLA_REFERENCE")
        rows.append((_identity(owner), link.action_slot_handle))
    if len(users) != len(rows) or action.users != len(rows) + int(action.use_fake_user):
        reasons.append("OTHER_ACTION_USER")
    return rows, reasons


def _scope(state, source):
    _, scene, layer, obj = state
    ad = obj.animation_data
    reasons = []
    if any(x.library or x.override_library or not x.is_editable or x.is_evaluated for x in (obj, source)):
        reasons.append("READ_ONLY")
    if source.asset_data or source.use_extra_user:
        reasons.append("ACTION_ASSET")
    if not obj.visible_get(view_layer=layer):
        reasons.append("NOT_VISIBLE")
    if obj.type == "ARMATURE" and obj.data.pose_position != "POSE":
        reasons.append("REST_DISPLAY")
    if ad.nla_tracks or ad.use_tweak_mode or ad.action_tweak_storage:
        reasons.append("NLA")
    if ad.drivers:
        reasons.append("DRIVER")
    if ad.action_blend_type != "REPLACE" or ad.action_influence != 1:
        reasons.append("ACTION_BLEND")
    if scene.render.frame_map_old != scene.render.frame_map_new:
        reasons.append("TIME_REMAP")
    if source.use_cyclic:
        reasons.append("CYCLIC_ACTION")
    if source.use_frame_range:
        reasons.append("MANUAL_RANGE")
    return reasons


def _targets(obj):
    # 由宿主生成完整路径，骨名可以含引号。只允许能独立核对的变换分量。
    targets = {}
    def add(owner, name):
        for prop in ("location", "rotation_euler", "scale"):
            path = owner.path_from_id(prop) if name is not None else prop
            targets[path] = (owner, name, prop)
    add(obj, None)
    if obj.type == "ARMATURE":
        for p in checked(obj.pose.bones):
            add(p, p.name)
    return targets


def _channel_guard(target, curve, index):
    reasons = []
    if curve.lock or (curve.group and curve.group.lock):
        reasons.append("LOCKED_CURVE")
    if curve.mute or (curve.group and curve.group.mute):
        reasons.append("MUTED_CURVE")
    if not curve.is_valid:
        reasons.append("INVALID_CURVE")
    if target is None or index >= 3:
        return reasons + ["UNSUPPORTED_CHANNEL"]
    owner, name, prop = target
    if prop == "rotation_euler" and owner.rotation_mode in ("QUATERNION", "AXIS_ANGLE"):
        reasons.append("INACTIVE_ROTATION")
    if prop == "location" and name is not None and owner.bone.use_connect:
        reasons.append("CONNECTED_LOCATION")
    locks = owner.lock_rotation if prop == "rotation_euler" else getattr(owner, "lock_" + prop)
    if locks[index]:
        reasons.append("LOCKED_CHANNEL")
    return reasons


def curves(action, spec):
    handle = spec["slot_handle"]
    return {(c.data_path, c.array_index): c for _, c in _curves(action, handle, None, None)}


def assess(spec):
    state = locate(spec)
    bpy, scene, _, obj = state
    ad = obj.animation_data
    if not ad or not ad.action:
        raise QueryError("NO_ACTION", "目标对象没有当前动作")
    if ad.action.session_uid != spec["action_uid"]:
        raise QueryError("IDENTITY_MISMATCH", "对象的当前动作与 action_uid 不符")
    source = ad.action
    handle = spec["slot_handle"]
    slot = require_slot(source, handle)
    if not ad.action_slot or ad.action_slot != slot or slot.target_id_type != "OBJECT":
        raise QueryError("SLOT_MISMATCH", "指定槽不是该对象实际绑定的 OBJECT 槽")
    users, reasons = _ownership(bpy, source)
    reasons += _scope(state, source)
    signature, issues = snapshot(source)
    reasons.extend(issues)
    targets = _targets(obj)
    mapping = curves(source, spec)
    limit = spec["limit"]
    changes, summaries = {}, []
    count = conflicts = 0
    for channel in checked(spec["channels"]):
        path, index = channel["data_path"], channel["array_index"]
        curve = mapping.get((path, index))
        if curve is None:
            raise QueryError("FCURVE_NOT_FOUND", "当前绑定槽没有指定曲线", **channel)
        summary, planned = arrange(points(curve), spec, limit)
        summary["blockers"].extend(_channel_guard(targets.get(path), curve, index))
        reasons.extend(summary["blockers"])
        conflicts += summary["conflict_total"]
        count += summary["changed_count"]
        if summary["changed_count"]:
            changes[path, index] = planned
        summaries.append(dict(channel, **summary))
    plan = dict(args=spec, uid=obj.session_uid, action=spec["action"], operation=spec["operation"],
                source=_ref(source), slot_handle=handle, slot_identifier=slot.identifier,
                frame=scene.frame_current, subframe=scene.frame_subframe, time_basis="ACTION",
                owner_total=len(users), owner_uids=[x[0][0] for x in users[:limit]],
                owners_truncated=len(users) > limit, slot_total=len(source.slots),
                channels=summaries, conflict_total=conflicts, changed_count=count,
                ready=False, status="BLOCKED", blockers=list(dict.fromkeys(reasons)))
    if reasons:
        return plan, None, {}
    record = dict(kind="keyframe", spec=spec, source=action_id(source), source_id=signature,
                  users=users, context=context(state), last_slot=ad.last_slot_identifier)
    before = verify(record, linked=False)
    record["before"] = before
    plan.update(ready=bool(count), status="READY" if count else "NO_CHANGE", before=before,
                guard=digest(record))
    return plan, record, changes


def isolated(bpy, action, owner=None):
    _require(not action.library and not action.override_library and not action.use_extra_user
             and not action.use_fake_user and not action.asset_data and action.is_editable
             and action.users == int(owner is not None)
             and bpy.data.user_map(subset=[action])[action] == (set() if owner is None else {owner}),
             "动作副本存在额外引用或所有权已改变")


def check(record, linked, *, partial=False):
    spec = record["spec"]
    state = locate(spec)
    bpy, _, _, obj = state
    source = resolve_action(spec["action_uid"])
    _require(action_id(source) == record["source"] and snapshot(source) == (record["source_id"], []))
    expected = [row for row in record["users"] if not (linked and row[0][0] == spec["uid"])]
    if partial:
        # 其余使用者必须原样保留。仅本次目标按中断时实际绑定的槽复核。
        expected = [(owner, record["incomplete_slot"][0] if owner[0] == spec["uid"] else handle)
                    for owner, handle in expected]
    _require(_ownership(bpy, source) == (expected, []))
    copy = None
    if "copy" in record:
        copy = resolve_action(record["copy"][0][0])
        _require(action_id(copy) == record["copy"] and copy != source)
        isolated(bpy, copy, obj if linked else None)
        _require(snapshot(copy) == (record["copy_id"], []))
    ad = obj.animation_data
    _require(ad and ad.action == (copy if linked else source) and context(state) == record["context"]
             and not _scope(state, source))
    if partial:
        _require(not linked and (ad.action_slot_handle, ad.last_slot_identifier) == record["incomplete_slot"])
    else:
        _require(ad.action_slot and ad.action_slot.handle == spec["slot_handle"]
                 and ad.last_slot_identifier == record["last_slot"])
    if "transfer" in record:
        from ._transfer import check_pair
        check_pair(record["transfer"], state)
    return state, source, copy


def _measure(state, action, spec):
    bpy, scene, _, obj = state
    frame = scene.frame_current + scene.frame_subframe
    times = list(dict.fromkeys((frame, spec["start"], spec["end"], spec["destination"], destination_end(spec))))
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if not evaluated.is_evaluated or evaluated.original != obj:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准动作目标的求值身份")
    targets = _targets(evaluated)
    mapping = curves(action, spec)
    rows = []
    for item in checked(spec["channels"]):
        path, index = item["data_path"], item["array_index"]
        curve = mapping[path, index]
        owner, name, prop = targets[path]
        # 欧拉求值重挂后可能把 +0.0 表为 -0.0。只规范读数的零，原始键和动作指纹保持精确。
        values = [curve.evaluate(t) or 0.0 for t in times]
        actual = getattr(owner, prop)[index] or 0.0
        if not isclose(actual, values[0], abs_tol=2e-5, rel_tol=2e-6):
            raise QueryError("EVALUATION_MISMATCH", "求值通道与当前动作帧不符", **item,
                             expected=values[0], actual=actual)
        rows.append(dict(item, bone=name, key_total=len(curve.keyframe_points), values=values, channel=actual))
    world = evaluated.matrix_world
    bones = []
    if evaluated.type == "ARMATURE":
        for p in checked(evaluated.pose.bones):
            bones.append(dict(name=p.name, head=list(world @ p.head), tail=list(world @ p.tail),
                              matrix=matrix(world @ p.matrix)))
    limit = spec["limit"]
    return dict(action_uid=action.session_uid, frame=frame, times=times, curves=rows,
                pose_id=digest((matrix(world), bones)), matrix_world=matrix(world),
                bone_total=len(bones), bones=bones[:limit], bones_truncated=len(bones) > limit)


def verify(record, linked):
    state, source, copy = check(record, linked)
    result = _measure(state, copy if linked else source, record["spec"])
    if "transfer" in record:
        from ._transfer import measure_pair
        measure_pair(record["transfer"], state, result, linked)
    check(record, linked)
    return result
