"""条带调整的全栈身份、动作及求值对照。在同一帧核对全部目标通道与世界姿势。"""

from math import isclose

from ._animation import _links
from ._core import QueryError, checked
from ._fcurves import _curves
from ._keyframe_data import _CURVE, _settings, points, snapshot
from ._keyframe_state import _channel_guard, _targets, action_id, context, locate
from ._nla_mix import contributions
from ._nla_time import map_time
from ._nla_values import expected, propose
from ._plans import _identity, digest
from ._queries import _ref
from ._rig import matrix


def target(state, spec):
    ad = state[3].animation_data
    if ad is None or spec["track_index"] >= len(ad.nla_tracks):
        raise QueryError("TRACK_NOT_FOUND", "指定对象不存在该 NLA 轨道")
    track = ad.nla_tracks[spec["track_index"]]
    if spec["strip_index"] >= len(track.strips):
        raise QueryError("STRIP_NOT_FOUND", "指定轨道不存在该条带")
    strip = track.strips[spec["strip_index"]]
    if strip.type != "CLIP" or strip.action is None:
        raise QueryError("UNSUPPORTED_STRIP", "需要绑定动作的顶层 CLIP")
    if strip.action.session_uid != spec["action_uid"]:
        raise QueryError("IDENTITY_MISMATCH", "条带动作与指定 UID 不符")
    if not strip.action_slot or strip.action_slot.handle != spec["slot_handle"]:
        raise QueryError("SLOT_MISMATCH", "条带绑定槽与指定句柄不符")
    return track, strip


def influence_key(strip):
    if not strip.use_animated_influence:
        return None
    curve = strip.fcurves.find("influence")
    if (curve is None or curve.lock or curve.mute or not curve.is_valid or curve.driver
            or curve.modifiers or curve.sampled_points or len(curve.keyframe_points) != 1
            or curve.extrapolation != "CONSTANT"):
        return None
    return curve.keyframe_points[0]


def values(strip):
    key = influence_key(strip)
    return dict(frame_start=strip.frame_start, frame_end=strip.frame_end,
                action_frame_start=strip.action_frame_start, action_frame_end=strip.action_frame_end,
                scale=strip.scale, repeat=strip.repeat, use_reverse=strip.use_reverse, mute=strip.mute,
                influence=key.co.y if key is not None else None)


def _controls(strip, selected, reasons):
    if strip.use_animated_time:
        reasons.append("ANIMATED_TIME")
    if strip.use_animated_influence and influence_key(strip) is None:
        reasons.append("COMPLEX_INFLUENCE")
    controls = []
    for c in checked(strip.fcurves):
        if c.modifiers or c.sampled_points or c.driver or c.data_path != "influence" or c.array_index:
            reasons.append("CONTROL_CURVE")
        keys = points(c)
        if selected and c.data_path == "influence" and influence_key(strip) is not None:
            # 只可改这个单键的纵坐标，时间、手柄、插值与选择均受保护。
            del keys[0]["value"]
        controls.append((c.as_pointer(), _settings(c, _CURVE), keys))
    return controls


def _source(bpy, action, reasons):
    signature, issues = snapshot(action)
    reasons.extend(issues)
    users = bpy.data.user_map(subset=[action])[action]
    links = [(_identity(owner), link.as_pointer(), link.action_slot_handle, index, path)
             for owner, _, link, index, _, path in _links(action, users)]
    return (action_id(action), signature, action.users, sorted(_identity(o) for o in checked(users)), links)


def _stack(bpy, ad, chosen, reasons):
    tracks, actions = [], {}
    for track in checked(ad.nla_tracks):
        if track.is_solo:
            reasons.append("SOLO_TRACK")
        items = []
        for strip in checked(track.strips):
            if strip.type != "CLIP" or not strip.action or not strip.action_slot:
                reasons.append("UNSUPPORTED_STRIP")
                continue
            if strip.blend_type not in ("REPLACE", "ADD", "SUBTRACT", "MULTIPLY"):
                reasons.append("UNSUPPORTED_BLEND")
            if strip.use_auto_blend or strip.blend_in or strip.blend_out:
                reasons.append("BLEND_RAMP")
            if strip.modifiers:
                reasons.append("STRIP_MODIFIERS")
            action = strip.action
            if action.session_uid not in actions:
                actions[action.session_uid] = _source(bpy, action, reasons)
            selected = strip == chosen
            items.append((strip.as_pointer(), strip.name, strip.active, strip.select, strip.type,
                          action.session_uid, strip.action_slot_handle, strip.last_slot_identifier,
                          strip.extrapolation, strip.blend_type, strip.use_sync_length,
                          strip.use_animated_time_cyclic, strip.use_animated_influence,
                          _controls(strip, selected, reasons), None if selected else values(strip)))
        tracks.append((track.as_pointer(), track.name, track.mute, track.lock, track.active, track.select, items))
    return tracks, actions


def capture(spec):
    state = locate(spec)
    bpy, scene, layer, obj = state
    track, strip = target(state, spec)
    ad = obj.animation_data
    reasons = []
    if obj.library or obj.override_library or not obj.is_editable or obj.is_evaluated:
        reasons.append("READ_ONLY")
    if not obj.visible_get(view_layer=layer):
        reasons.append("NOT_VISIBLE")
    if obj.type == "ARMATURE" and obj.data.pose_position != "POSE":
        reasons.append("REST_DISPLAY")
    if ad.action or ad.action_tweak_storage or ad.use_tweak_mode:
        reasons.append("ACTIVE_ACTION")
    if ad.drivers:
        reasons.append("DRIVER")
    if not ad.use_nla:
        reasons.append("NLA_DISABLED")
    if scene.render.frame_map_old != scene.render.frame_map_new:
        reasons.append("TIME_REMAP")
    if track.lock or track.is_override_data:
        reasons.append("LOCKED_TRACK")
    if track.mute:
        reasons.append("MUTED_TRACK")
    tracks, actions = _stack(bpy, ad, strip, reasons)
    paths = _targets(obj)
    channels = []
    for _, c in _curves(strip.action, spec["slot_handle"], None, None):
        reasons.extend(_channel_guard(paths.get(c.data_path), c, c.array_index))
        channels.append((c.data_path, c.array_index))
    if not channels:
        reasons.append("NO_CHANNEL")
    next_index = spec["strip_index"] + 1
    next_start = track.strips[next_index].frame_start if next_index < len(track.strips) else None
    original = values(strip)
    guard = digest((context(state), tracks, actions, channels))
    return state, original, guard, reasons, channels, next_start


def match(record, counts):
    state, actual, guard, reasons, _, _ = capture(record["spec"])
    if guard == record["context"] and not reasons:
        for count in counts:
            if expected(record, count) == actual:
                return state, count
    raise QueryError("RESTORE_CONFLICT", "上下文、条带栈、动作内容或使用者发生变化")


def measure(record, count):
    spec = record["spec"]
    limit = spec["limit"]
    state, _ = match(record, (count,))
    bpy, scene, _, obj = state
    frame = scene.frame_current + scene.frame_subframe
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    if not evaluated.is_evaluated or evaluated.original != obj:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准 NLA 求值对象")
    _, strip = target(state, spec)
    paths = _targets(evaluated)
    rows = []
    for path, index in checked(record["channels"]):
        owner, bone, prop = paths[path]
        actual = getattr(owner, prop)[index]
        mix, = contributions(scene, obj, path, index, [frame], limit=limit)
        if not mix["supported"] or not isclose(mix["predicted"], actual, abs_tol=2e-5, rel_tol=2e-6):
            raise QueryError("EVALUATION_MISMATCH", "NLA 模型与当前求值通道不符",
                             path=path, index=index, actual=actual, predicted=mix["predicted"],
                             reasons=mix["reasons"])
        rows.append(dict(data_path=path, array_index=index, bone=bone, actual=actual, mix=mix))
    world, bones = evaluated.matrix_world, []
    if evaluated.type == "ARMATURE":
        for p in checked(evaluated.pose.bones):
            bones.append(dict(name=p.name, head=list(world @ p.head), tail=list(world @ p.tail),
                              matrix=matrix(world @ p.matrix)))
    result = dict(selected=values(strip), frame=frame, mapping=map_time(strip, frame),
                  channel_total=len(rows), channels=rows[:limit], channels_truncated=len(rows) > limit,
                  channel_id=digest(rows), matrix_world=matrix(world), pose_id=digest((matrix(world), bones)),
                  bone_total=len(bones), bones=bones[:limit], bones_truncated=len(bones) > limit)
    match(record, (count,))
    return result


def assess(spec):
    state, original, guard, reasons, channels, next_start = capture(spec)
    track, strip = target(state, spec)
    changes, proposed, issues = propose(spec, original, next_start)
    reasons.extend(issues)
    plan = dict(args=spec, uid=spec["uid"], action=spec["action"], track=track.name, strip=strip.name,
                track_index=spec["track_index"], strip_index=spec["strip_index"], source=_ref(strip.action),
                slot_handle=spec["slot_handle"], original=original, proposed=proposed, next_start=next_start,
                channel_total=len(channels), changes=changes, changed_count=len(changes), status="BLOCKED",
                blockers=list(dict.fromkeys(reasons)), ready=False)
    if reasons:
        return plan, None
    record = dict(kind="nla", spec=spec, original=original, changes=changes, context=guard, channels=channels)
    record["before"] = measure(record, 0)
    plan.update(before=record["before"], ready=bool(changes), status="READY" if changes else "NO_CHANGE",
                guard=digest(record))
    return plan, record
