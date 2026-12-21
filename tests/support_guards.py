"""工厂双槽样例上的支撑点修正保护。所有外部改动只用于制造可撤回的冲突。"""

from contextlib import contextmanager
from unittest.mock import patch

from blender_retarget_transfer import signature
from transfer_guards import _curve


@contextmanager
def _temporary(obj, attr, value):
    old = getattr(obj, attr)
    if isinstance(value, tuple):
        old = tuple(old)  # RNA 数组是随宿主变化的视图。
    try:
        setattr(obj, attr, value)
        yield
    finally:
        setattr(obj, attr, old)


def exercise(bt, bpy, check, success, failure, source, target, args):
    from BlenderTools import _changes, _keyframe_edit

    def baseline():
        return sorted((a.session_uid, a.users, signature(a)) for a in bpy.data.actions)

    def plan(**overrides):
        return success(bt.plan_support_edit(**dict(args, **overrides)))

    def blocked(code, **overrides):
        report = plan(**overrides)
        check(not report["ready"] and code in report["blockers"], report)
        failure(bt.model(plan=report), "BLOCKED")
        rejected.append(code)

    src, dst = source.animation_data.action, target.animation_data.action
    scene = bpy.context.scene
    when = scene.frame_current, scene.frame_subframe
    initial, rejected = baseline(), []
    clean = plan(limit=100)
    check(when == (4, 0.25) and clean["ready"] and clean["status"] == "READY"
          and clean["inserted_keys"] == 32 and clean["changed_count"] == 2 and clean["replaced_keys"] == 0
          and clean["sample_total"] == 16 and clean["anchor_total"] == 17, clean)
    first, last = plan(limit=8), plan(limit=8, offset=8)
    check(first["next_offset"] == last["offset"] == 8 and last["next_offset"] is None
          and first["change_id"] == last["change_id"] == clean["change_id"]
          and first["items"] + last["items"] == clean["items"] and len(last["items"]) == 8, last)
    preview = success(bt.model(plan=last))
    check(preview["restored"] and preview["inserted_keys"] == 32 and baseline() == initial, preview)

    root = target.pose.bones["Base"]
    with _temporary(root, "lock_location", (True, False, False)):
        blocked("LOCKED_CHANNEL")
    with _temporary(_curve(dst), "lock", True):
        blocked("LOCKED_CURVE")
        failure(bt.model(plan=clean), "STALE_PLAN")
    with _temporary(_curve(src).keyframe_points[0], "interpolation", "BEZIER"):
        blocked("NON_LINEAR_SOURCE")
    # 第 2 帧与执行时刻不相邻，确认所有保护时刻都要核对。
    with _temporary(_curve(dst).keyframe_points[2].co, "y", -1):
        blocked("PROTECTED_ANCHOR")
    blocked("CORRECTION_LIMIT", max_correction=0.001)
    for overrides, code in ((dict(source_slot_handle=src.slots[0].handle + 1), "SLOT_NOT_FOUND"),
                            (dict(source_action_uid=dst.session_uid), "IDENTITY_MISMATCH"),
                            (dict(target_slot_handle=dst.slots[1].handle), "SLOT_MISMATCH")):
        failure(bt.plan_support_edit(**dict(args, **overrides)), code)
        rejected.append(code)
    check(plan(limit=100) == clean and baseline() == initial, "preflight changed sample")

    insert = _keyframe_edit.insert_points
    written = []

    def interrupt(curve, points):
        insert(curve, points)
        written.append(len(curve.keyframe_points))
        raise RuntimeError("test interruption after first corrected curve")

    with patch.object(_keyframe_edit, "insert_points", interrupt):
        result = bt.model(plan=clean, keep=True)
    failure(result, "CHANGE_FAILED")
    check(written == [33] and result["error"]["details"]["restored"]
          and target.animation_data.action == dst and not _changes._pending and baseline() == initial, result)

    kept = success(bt.model(plan=clean, keep=True))
    token, copy = kept["recovery"], target.animation_data.action
    conflicts = []
    for label, action, slot, frame in (("donor", src, 0, 1), ("other_slot", copy, 1, 1),
                                        ("inserted", copy, 0, 4.25)):
        key, = (k for k in _curve(action, slot).keyframe_points if k.co.x == frame)
        with _temporary(key.co, "y", -1):
            failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
            check(key.co.y == -1 and target.animation_data.action == copy, label)
        conflicts.append(label)
    try:
        scene.frame_set(when[0], subframe=0.125)
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(scene.frame_subframe == 0.125 and target.animation_data.action == copy, "time overwritten")
        conflicts.append("subframe")
    finally:
        scene.frame_set(when[0], subframe=when[1])
    restored = success(bt.restore_model(token=token))
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    check(restored["baseline"] == clean["before"] and target.animation_data.action == dst
          and baseline() == initial and not _changes._pending and plan(limit=100) == clean, restored)
    return dict(rejected=rejected, conflicts=conflicts, stale=True, pages=True, interrupted=written,
                restored=True)
