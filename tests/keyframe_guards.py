"""区间编辑的保护性实测，仅用于后台工厂样例。"""

from unittest.mock import patch


def _object(bt, bpy, check, success, failure, obj):
    # 独立空对象，单一使用者。原动作脱离后仍要保留到核实恢复。
    action = bpy.data.actions.new("BT_Lone")
    aid = action.session_uid
    slot = action.slots.new(id_type="OBJECT", name=obj.name)
    handle = slot.handle
    strip = action.layers.new(name="Layer").strips.new(type="KEYFRAME")
    bag = strip.channelbags.new(slot=slot)
    curve = bag.fcurves.new("location", index=0)
    for t, value in ((1, 0), (3, 2), (5, 4)):
        curve.keyframe_points.insert(t, value).interpolation = "LINEAR"
    curve.update()
    ad = obj.animation_data_create()
    ad.action = action
    ad.action_slot = slot
    scene = bpy.context.scene
    scene.frame_set(4, subframe=0.25)
    args = dict(uid=obj.session_uid, action_uid=aid, slot_handle=handle,
                channels=[dict(data_path="location", array_index=0)], start=3, end=3, destination=4.25)
    track = ad.nla_tracks.new()
    track.mute = True
    check("NLA" in success(bt.plan_keyframe_edit(**args))["blockers"], "muted track")
    ad.nla_tracks.remove(track)
    drv = obj.driver_add("location", 1)
    drv.mute = True
    check("DRIVER" in success(bt.plan_keyframe_edit(**args))["blockers"], "muted driver")
    check(obj.driver_remove("location", 1), "driver removal")
    cycle = curve.modifiers.new("CYCLES")
    check("FCURVE_MODIFIERS" in success(bt.plan_keyframe_edit(**args))["blockers"], "modifier")
    curve.modifiers.remove(cycle)
    scene.frame_set(4, subframe=0.25)
    plan = success(bt.plan_keyframe_edit(**args))
    check(plan["ready"] and plan["owner_total"] == 1, plan)
    kept = success(bt.model(plan=plan, keep=True))
    values = [kept[name]["matrix_world"][0][3] for name in ("before", "after")]
    check(values == [3.25, 2] and action.users == 0 and kept["pose_changed"], kept)
    success(bt.restore_model(token=kept["recovery"]))
    check(ad.action == action and action.users == 1 and obj.location.x == 3.25, "lone restoration")
    obj.animation_data_clear()
    check(action.session_uid == aid and not action.users and not bpy.data.user_map(subset=[action])[action],
          "lone action user")
    bpy.data.actions.remove(action, do_unlink=False)
    return dict(values=values, restored=True, blocked=["NLA", "DRIVER", "FCURVE_MODIFIERS"])


def exercise_guards(bt, bpy, check, success, failure, rigs, action, handles):
    from BlenderTools import _changes, _keyframe_edit as edit

    obj = rigs[1]
    path = obj.pose.bones["Root"].path_from_id("rotation_euler")
    args = dict(uid=obj.session_uid, action_uid=action.session_uid, slot_handle=handles[1],
                channels=[dict(data_path=path, array_index=2)], start=2, end=2.5,
                destination=2.25, operation="MOVE", limit=1)
    failure(bt.plan_keyframe_edit(**dict(args, slot_handle=handles[0])), "SLOT_MISMATCH")
    planned = success(bt.plan_keyframe_edit(**args))
    check(planned["ready"] and planned["changed_count"] == 2, planned)
    trial = success(bt.model(plan=planned))
    check(trial["restored"] and trial["protected_verified"] and not _changes._pending
          and len(bpy.data.actions) == 1 and obj.animation_data.action == action, trial)
    from BlenderTools._core import QueryError
    import blender_rig as fixture

    def curve(act, handle):
        bags = act.layers[0].strips[0].channelbags
        return next(c for bag in bags if bag.slot_handle == handle
                    for c in bag.fcurves if c.data_path == path and c.array_index == 2)

    def verify_clean():
        check(not _changes._pending and len(bpy.data.actions) == 1 and action.users == 2
              and all(o.animation_data.action == action and o.animation_data.action_slot.handle == h
                      for o, h in zip(rigs, handles, strict=True)), "cleanup")

    c = curve(action, handles[1])
    blocked = []
    for attr, code in (("lock", "LOCKED_CURVE"), ("mute", "MUTED_CURVE")):
        setattr(c, attr, True)
        blocked_plan = success(bt.plan_keyframe_edit(**args))
        check(code in blocked_plan["blockers"], blocked_plan)
        failure(bt.model(plan=blocked_plan), "BLOCKED")
        setattr(c, attr, False)
        blocked.append(code)
    p = obj.pose.bones["Root"]
    p.lock_rotation[2] = True
    check("LOCKED_CHANNEL" in success(bt.plan_keyframe_edit(**args))["blockers"], "locked rotation")
    p.lock_rotation[2] = False
    blocked.append("LOCKED_CHANNEL")
    no_change = success(bt.plan_keyframe_edit(**dict(args, destination=2)))
    check(not no_change["ready"] and no_change["status"] == "NO_CHANGE", no_change)
    failure(bt.model(plan=no_change), "NO_CHANGE")
    other = curve(action, handles[0]).keyframe_points[-1]
    kind = other.type
    other.type = "BREAKDOWN"
    failure(bt.model(plan=planned), "STALE_PLAN")
    other.type = kind
    verify_clean()
    scene = bpy.context.scene
    scene.frame_set(4, subframe=0.25)
    injected = []
    for name in ("patch_curve", "_attach", "_refresh"):
        original = getattr(edit, name)
        def fault(*a, **kw):
            result = original(*a, **kw)
            if name not in injected:
                injected.append(name)
                if name == "_refresh":
                    raise QueryError("TIMEOUT", "injected timeout")
                raise RuntimeError("injected fault")
            return result
        plan = success(bt.plan_keyframe_edit(**args))
        with patch.object(edit, name, fault):
            failed = bt.model(plan=plan, keep=True)
        failure(failed, "TIMEOUT" if name == "_refresh" else "CHANGE_FAILED")
        check(failed["error"]["details"]["restored"] and name in injected, failed)
        verify_clean()

    # 在预演的逆操作中断开动作与槽两次赋值。凭据须能继续，期间新变化仍要被拒绝。
    attach = edit._attach
    def stop_at_slot(owner, target, handle):
        if target == action:
            owner.animation_data.action = action
            owner.animation_data.action_slot = action.slots[0]
            raise RuntimeError("interrupted slot restoration")
        return attach(owner, target, handle)

    plan = success(bt.plan_keyframe_edit(**args))
    with patch.object(edit, "_attach", stop_at_slot):
        failed = bt.model(plan=plan)
    failure(failed, "RESTORE_FAILED")
    details = failed["error"]["details"]
    token = details["recovery"]
    check(details["source_reattached"] and details["recovery_started"] and not details["restored"]
          and token in _changes._pending and obj.animation_data.action_slot.handle == handles[0], failed)
    scene.frame_set(4, subframe=0.5)
    failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
    scene.frame_set(4, subframe=0.25)
    check(success(bt.restore_model(token=token))["baseline"] == plan["before"], "preview continuation")
    verify_clean()

    first_bag = action.layers[0].strips[0].channelbags[0]
    control = next(c for c in first_bag.fcurves if c.array_index == 0)
    control.lock = True
    pair = dict(args, uid=rigs[0].session_uid, slot_handle=handles[0], start=1, end=7,
                destination=10.5, operation="COPY",
                channels=args["channels"] + [dict(data_path=control.data_path, array_index=0)])
    bad = success(bt.plan_keyframe_edit(**pair))
    check(not bad["ready"] and "LOCKED_CURVE" in bad["channels"][1]["blockers"], bad)
    failure(bt.model(plan=bad), "BLOCKED")
    control.lock = False
    verify_clean()
    reader = fixture.link("BT_Reader", None)
    rid = reader.session_uid
    # 另一个使用者主动绑定同槽，且原动作有假用户。副本仍然只属于目标。
    action.use_fake_user = True
    ad = reader.animation_data_create()
    ad.action = action
    ad.action_slot = action.slots[1]
    attached = success(bt.plan_keyframe_edit(**args))
    check(attached["ready"] and attached["owner_total"] == 3 and attached["owners_truncated"], attached)
    isolated = success(bt.model(plan=attached, keep=True))
    check(ad.action == action and ad.action_slot.handle == handles[1] and action.use_fake_user
          and action.users == 3 and obj.animation_data.action.users == 1, "same-slot peer or fake user")
    success(bt.restore_model(token=isolated["recovery"]))
    check(action.use_fake_user and action.users == 4, "lost fake user")
    reader.animation_data_clear()
    action.use_fake_user = False
    verify_clean()
    first = success(bt.model(plan=success(bt.plan_keyframe_edit(**args)), keep=True))
    token = first["recovery"]
    copy = obj.animation_data.action
    conflicts = []
    def conflict(label):
        failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(token in _changes._pending, label)
        conflicts.append(label)

    for act, label in ((action, "source_slot"), (copy, "copied_slot")):
        key = curve(act, handles[0]).keyframe_points[-1]
        old = key.type
        key.type = "EXTREME"
        conflict(label)
        check(key.type == "EXTREME" and obj.animation_data.action == copy, "external key overwritten")
        key.type = old
    ad = reader.animation_data_create()
    ad.action = copy
    ad.action_slot = copy.slots[0]
    conflict("new_user")
    check(ad.action == copy and copy.users == 2, "reader changed")
    reader.animation_data_clear()
    scene.frame_set(4, subframe=0.5)
    conflict("external_time")
    scene.frame_set(4, subframe=0.25)
    nested = dict(args, action_uid=copy.session_uid, start=2.25, end=2.75, destination=3.25)
    second = success(bt.model(plan=success(bt.plan_keyframe_edit(**nested)), keep=True))
    conflict("order")
    success(bt.restore_model(token=second["recovery"]))
    check(obj.animation_data.action == copy, "nested")
    success(bt.restore_model(token=token))
    verify_clean()
    single = _object(bt, bpy, check, success, failure, reader)
    check(reader.session_uid == rid and reader.users == 1 and list(reader.users_collection) == [scene.collection],
          "reader identity")
    bpy.data.objects.remove(reader, do_unlink=True)
    bpy.context.view_layer.update()
    verify_clean()
    return dict(preview=True, slot_checked=True, blockers=blocked, injected=injected, stale=True,
                conflicts=conflicts, single=single, no_change=True, preview_recovered=True, restored=True,
                same_slot_peer=True, fake_user=True, atomic_block=True)
