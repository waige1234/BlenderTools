"""独立台架内验证跨角色传递的身份、作用域与逆操作。"""

from unittest.mock import patch


def _faults(bt, bpy, check, success, failure, plan, target):
    from BlenderTools import _changes, _keyframe_edit as edit
    from BlenderTools._core import QueryError

    original = target.animation_data.action
    initial = sorted(a.session_uid for a in bpy.data.actions)
    for method in ("patch_curve", "_attach", "_refresh"):
        actual = getattr(edit, method)
        calls = []

        def interrupted(*args):
            value = actual(*args)
            calls.append(method)
            if len(calls) == 1:
                if method == "_refresh":
                    raise QueryError("TIMEOUT", "after evaluation")
                raise RuntimeError("test partial copy or attach")
            return value

        with patch.object(edit, method, interrupted):
            report = bt.model(plan=plan, keep=True)
        failure(report, "TIMEOUT" if method == "_refresh" else "CHANGE_FAILED")
        check(calls and report["error"]["details"]["restored"] and not _changes._pending
              and sorted(a.session_uid for a in bpy.data.actions) == initial
              and target.animation_data.action == original, report)

    refresh = edit._refresh

    def break_inverse(state, action):
        refresh(state, action)
        if action == original:
            raise RuntimeError("after reattaching original")

    with patch.object(edit, "_refresh", break_inverse):
        report = bt.model(plan=plan)
    failure(report, "RESTORE_FAILED")
    info = report["error"]["details"]
    check(info["source_reattached"] and target.animation_data.action == original
          and len(bpy.data.actions) == len(initial)+1, report)
    restored = success(bt.restore_model(token=info["recovery"]))
    check(restored["baseline"] == plan["before"] and not _changes._pending
          and sorted(a.session_uid for a in bpy.data.actions) == initial, restored)
    return ["patch_curve", "attach", "evaluation_timeout", "preview_inverse"]


def _curve(action, bag=0):
    return action.layers[0].strips[0].channelbags[bag].fcurves[0]


def _conflicts(bt, bpy, check, success, failure, source, target, args, clean):
    src, dst = source.animation_data.action, target.animation_data.action
    kept = success(bt.model(plan=clean, keep=True))
    token = kept["recovery"]
    copy = target.animation_data.action
    again = success(bt.plan_retarget_transfer(**dict(args, target_action_uid=copy.session_uid)))
    check(again["status"] == "NO_CHANGE" and again["changed_count"] == 0, again)
    failure(bt.model(plan=again), "NO_CHANGE")
    changed = []
    for item, action, bag in (("donor", src, 0), ("original", dst, 1), ("other_slot", copy, 1),
                              ("written_slot", copy, 0)):
        key = _curve(action, bag).keyframe_points[0]
        value = key.co.y
        key.co.y = value + 1
        try:
            failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
            check(key.co.y == value + 1 and target.animation_data.action == copy, "external edit overwritten")
        finally:
            key.co.y = value
        changed.append(item)
    scene = bpy.context.scene
    scene.frame_set(5, subframe=0.25)
    try:
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(scene.frame_subframe == 0.25 and target.animation_data.action == copy, "time overwritten")
    finally:
        scene.frame_set(5)
    restored = success(bt.restore_model(token=token))
    check(restored["baseline"] == clean["before"] and target.animation_data.action == dst, restored)
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    return changed + ["subframe"]


def exercise_guards(bt, bpy, check, success, failure, source, target, args):
    def plan(**overrides):
        return success(bt.plan_retarget_transfer(**dict(args, **overrides)))

    def blocked(code, **overrides):
        result = plan(**overrides)
        check(not result["ready"] and code in result["blockers"], result)
        failure(bt.model(plan=result), "BLOCKED")

    clean = plan()
    check(clean["ready"] and clean["changed_count"] == 3 and clean["replaced_keys"] == 6
          and clean["written_keys"] == 51 and clean["target_slot_total"] == 2, clean)
    for obj, bone, prop, index in ((target, "Base", "lock_location", 0), (target, "Tip", "lock_rotation", 2)):
        locks = getattr(obj.pose.bones[bone], prop)
        locks[index] = True
        try:
            blocked("LOCKED_CHANNEL")
        finally:
            locks[index] = False
    dst = target.animation_data.action
    curve = _curve(dst)
    curve.lock = True
    try:
        blocked("LOCKED_CURVE")
        failure(bt.model(plan=clean), "STALE_PLAN")
    finally:
        curve.lock = False
    failure(bt.plan_retarget_transfer(**dict(args, target_slot_handle=dst.slots[1].handle)), "SLOT_MISMATCH")
    failure(bt.plan_retarget_transfer(**dict(args, source_action_uid=dst.session_uid)), "IDENTITY_MISMATCH")
    src = _curve(source.animation_data.action)
    first = src.keyframe_points[0]
    first.interpolation = "BEZIER"
    try:
        blocked("NON_LINEAR_SOURCE")
        failure(bt.model(plan=clean), "STALE_PLAN")
    finally:
        first.interpolation = "LINEAR"
    first.co.x = 0.5
    try:
        blocked("SOURCE_GRID_MISMATCH")
    finally:
        first.co.x = 1
    blocked("MISSING_TARGET", mapping=None)
    report = plan(limit=1)
    check(report["ready"] and report["channel_total"] == 3 and report["channels_truncated"]
          and len(report["channels"]) == 1 and report["before"]["curve_total"] == 3, report)
    check(success(bt.model(plan=report))["restored"], "limited preview")
    last = plan(limit=2, offset=2)
    check(report["next_offset"] == 1 and last["next_offset"] is None
          and last["change_id"] == report["change_id"] == clean["change_id"] != plan(root_scale=1)["change_id"]
          and last["channels"] == clean["channels"][2:] and last["written_keys"] == 51
          and last["before"]["curves"] == clean["before"]["curves"][2:], last)
    injected = _faults(bt, bpy, check, success, failure, clean, target)
    conflicts = _conflicts(bt, bpy, check, success, failure, source, target, args, clean)
    check(plan() == clean, "guard baseline")
    return dict(locks=True, slot=True, stale=True, grid=True, no_change=True, conflicts=conflicts,
                injected=injected, limited=True)
