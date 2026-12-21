"""只在工厂副本内测试条带修改的边界与恢复。"""

from unittest.mock import patch

import blender_rig as fixture
from animation_guards import _curve, _delete_action


def _faults(bt, check, success, failure, request):
    from BlenderTools import _changes, _nla_edit as edit
    from BlenderTools._core import QueryError

    assign, refresh = edit._assign, edit._refresh
    calls = []

    def interrupt(strip, prop, value):
        assign(strip, prop, value)
        calls.append(prop)
        if len(calls) == 2:
            raise RuntimeError("after second setter")

    def timeout(state):
        refresh(state)
        if not calls:
            calls.append("timeout")
            raise QueryError("TIMEOUT", "after evaluation")

    with patch.object(edit, "_assign", interrupt):
        report = bt.model(plan=request, keep=True)
        failure(report, "CHANGE_FAILED")
        check(report["error"]["details"]["restored"] and len(calls) == 4, report)
    calls.clear()
    with patch.object(edit, "_refresh", timeout):
        report = bt.model(plan=request)
        failure(report, "TIMEOUT")
        check(report["error"]["details"]["restored"] and not _changes._pending, report)

    token = success(bt.model(plan=request, keep=True))["recovery"]
    calls.clear()
    with patch.object(edit, "_assign", interrupt):
        failure(bt.restore_model(token=token), "RESTORE_FAILED")
    check(success(bt.restore_model(token=token))["restore_interrupted"], "retry after interrupted inverse")
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    calls.clear()

    def interrupted_preview(strip, prop, value):
        assign(strip, prop, value)
        calls.append(prop)
        if len(calls) == len(request["changes"]) + 1:
            raise RuntimeError("preview inverse interrupted")

    with patch.object(edit, "_assign", interrupted_preview):
        report = bt.model(plan=request)
        failure(report, "RESTORE_FAILED")
    token = report["error"]["details"]["recovery"]
    restored = success(bt.restore_model(token=token))
    check(restored["restore_interrupted"] and restored["baseline"] == request["before"], restored)
    check(not _changes._pending, "stale recovery")


def _mix(bt, bpy, check, success, obj, track, action):
    scene = bpy.context.scene
    origin = scene.frame_current, scene.frame_subframe
    tracks = obj.animation_data.nla_tracks
    extra = tracks.new(prev=track)
    overlay = extra.strips.new("Blend", 10, action)
    overlay.action_slot = action.slots[0]
    overlay.extrapolation = "NOTHING"
    overlay.influence = 0.5
    overlay.use_animated_influence = True
    control, = overlay.fcurves
    key, = control.keyframe_points
    key.co.y = 0.5
    values = {}
    try:
        # 场景 11.5 对应动作 2.5，底层和上层都取 2.5。
        for mode, expected in (("REPLACE", 2.5), ("ADD", 3.75), ("SUBTRACT", 1.25), ("MULTIPLY", 4.375)):
            overlay.blend_type = mode
            scene.frame_set(11, subframe=0.5)
            info = success(bt.nla_contributions(uid=obj.session_uid, data_path="location", array_index=0))
            row, = info["items"]
            check(row["predicted"] == info["actual"] == expected and row["layer_total"] == 2, info)
            check(row["layers"][1]["final_delta"] == expected - 2.5, row)
            values[mode] = info["actual"]
            track.strips[0].mute = True
            scene.frame_set(11, subframe=0.5)
            reduced = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x
            check(row["layers"][0]["final_delta"] == expected - reduced, (row, reduced))
            track.strips[0].mute = False
        overlay.blend_type = "ADD"
        control.keyframe_points.insert(16, 1)
        control.update()
        request = success(bt.plan_nla_edit(uid=obj.session_uid, track_index=1, strip_index=0,
                                           action_uid=action.session_uid, slot_handle=action.slots[0].handle,
                                           influence=0.25))
        check("COMPLEX_INFLUENCE" in request["blockers"] and not request["ready"], request)
    finally:
        check(extra == tracks[-1] and overlay.action == action, "unexpected overlay")
        tracks.remove(extra)
        scene.frame_set(origin[0], subframe=origin[1])
    return values


def exercise_guards(bt, bpy, check, success, failure):
    obj = fixture.link("BT_NLA_Guards", None)
    action = bpy.data.actions.new("BT_Protected")
    uid, aid = obj.session_uid, action.session_uid
    slot = _curve(action, "OBJECT", "Ramp", "location", 5, start=1)
    ad = obj.animation_data_create()
    track = ad.nla_tracks.new()
    strip = track.strips.new("Selected", 10, action)
    neighbor = track.strips.new("Protected", 18, action)
    for item in (strip, neighbor):
        item.action_slot = action.slots[0]
        item.extrapolation = "NOTHING"
    bpy.context.view_layer.update()
    spec = dict(uid=uid, track_index=0, strip_index=0, action_uid=aid, slot_handle=slot)

    def plan(**kwargs):
        return success(bt.plan_nla_edit(**spec, **kwargs))

    def blocked(reason, **kwargs):
        result = plan(**kwargs)
        check(not result["ready"] and reason in result["blockers"], result)
        failure(bt.model(plan=result), "BLOCKED")

    blocked("STRIP_OVERLAP", scale=3)
    blocked("INFLUENCE_CONTROL_REQUIRED", influence=0.3)
    failure(bt.plan_nla_edit(**dict(spec, action_uid=aid+1), scale=1.5), "IDENTITY_MISMATCH")
    failure(bt.plan_nla_edit(**dict(spec, slot_handle=slot+1), scale=1.5), "SLOT_MISMATCH")
    failure(bt.model(plan=plan(scale=1)), "NO_CHANGE")
    track.lock = True
    blocked("LOCKED_TRACK", mute=True)
    track.lock = False
    track.mute = True
    blocked("MUTED_TRACK", mute=True)
    track.mute = False
    ad.use_nla = False
    blocked("NLA_DISABLED", mute=True)
    ad.use_nla = True
    obj.lock_location[0] = True
    blocked("LOCKED_CHANNEL", scale=2)
    obj.lock_location[0] = False
    bpy.context.view_layer.update()
    ready = plan(scale=1.5)
    check(ready["ready"], ready)
    neighbor.mute = True
    failure(bt.model(plan=ready), "STALE_PLAN")
    neighbor.mute = False
    check(success(bt.model(plan=ready))["restored"], ready)
    fractional = plan(scale=1.3, repeat=0.75)
    check(success(bt.model(plan=fractional))["restored"], fractional)
    request = plan(scale=4, repeat=0.5, use_reverse=True)
    check(request["ready"] and request["changes"][0]["property"] == "repeat"
          and request["proposed"]["frame_end"] == 18, request)
    _faults(bt, check, success, failure, request)
    token = success(bt.model(plan=request, keep=True))["recovery"]
    neighbor.mute = True
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(neighbor.mute and strip.scale == 4, "external change overwritten")
    neighbor.mute = False
    point = action.layers[0].strips[0].channelbags[0].fcurves[0].keyframe_points[0]
    point.co.y = 2
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(point.co.y == 2 and strip.scale == 4, "source overwritten")
    point.co.y = 1
    check(success(bt.restore_model(token=token))["baseline"] == request["before"], "baseline")
    check((strip.frame_end, neighbor.frame_start, neighbor.frame_end) == (14, 18, 22), "neighbor")
    blends = _mix(bt, bpy, check, success, obj, track, action)
    strip.blend_in = 2
    blocked("BLEND_RAMP", scale=2)
    strip.blend_in = 0
    strip.use_animated_time = True
    control = strip.fcurves.find("strip_time")
    control.keyframe_points.clear()
    for frame, value in ((10, 0), (14, 4)):
        control.keyframe_points.insert(frame, value).interpolation = "LINEAR"
    control.update()
    strip.use_animated_time_cyclic = True
    strip.use_reverse = True
    strip.extrapolation = "HOLD"
    blocked("ANIMATED_TIME", mute=True)
    info = success(bt.nla_time(uid=uid, track_index=0, strip_index=0, frames=[9, 10, 11, 14, 15], action_frame=2))
    times = [row["action_frame"] for row in info["items"]]
    check(times == [-1, -1, 0, 3, 3] and info["inverse"]["status"] == "UNSUPPORTED", info)
    scene = bpy.context.scene
    origin = scene.frame_current, scene.frame_subframe
    try:
        for row in info["items"]:
            scene.frame_set(int(row["scene_frame"]))
            obj_eval = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            check(obj_eval.location.x == max(1, row["action_frame"]), (row, obj_eval.location.x))
    finally:
        scene.frame_set(origin[0], subframe=origin[1])
    check(obj.session_uid == uid and obj.users == 1 and len(obj.users_collection) == 1
          and obj.users_collection[0] == bpy.context.scene.collection, "unverified object")
    obj.animation_data_clear()
    bpy.context.scene.collection.objects.unlink(obj)
    check(obj.users == 0, "temporary object users")
    bpy.data.objects.remove(obj, do_unlink=False)
    _delete_action(bpy, check, action, aid)
    bpy.context.view_layer.update()
    return dict(neighbor=True, interrupted=True, protected=True, blends=blends, cyclic=times,
                preview_recovered=True, marginal_verified=True, fractional_restored=True)
