"""后台工厂样例。检查姿势通道锁、直接依赖、绑定槽及恢复时新出现的引用。"""

from math import dist, pi, sqrt


def exercise_guards(bt, bpy, check, success, failure):
    import blender_rig as fixture
    from blender_phase_one import snapshot

    before = snapshot()
    c, d = bpy.context, bpy.data
    actions = {a.session_uid for a in d.actions}
    rig, ids = fixture.build("BT_Guard", (2, 1))
    probe = fixture.link("BT_Reader", None)
    pid = probe.session_uid
    root, child = rig.pose.bones["Root"], rig.pose.bones["Child"]

    def deps(bone="Child", **kw):
        return success(bt.pose_dependencies(uid=ids[0], bone=bone, **kw))

    def plan(rotation):
        return success(bt.plan_pose_edit(uid=ids[0], bone="Child", limit=1, rotation=rotation))

    def blocked(rotation, *reasons):
        request = plan(rotation)
        check(request["status"] == "BLOCKED" and not request["ready"]
              and set(reasons) <= set(request["blockers"]), request)
        failure(bt.model(plan=request, keep=True), "POSE_BLOCKED")
        return request["dependencies"]

    def reader(prop, index):
        curve = probe.driver_add("location", 2)
        curve.driver.type = "SUM"
        var = curve.driver.variables.new()
        var.type = "SINGLE_PROP"
        target = var.targets[0]
        target.id = rig
        target.data_path = child.path_from_id(prop) + f"[{index}]"
        return curve

    def remove_reader():
        check(probe.session_uid == pid and probe.driver_remove("location", 2)
              and not probe.animation_data.drivers and not probe.animation_data.action
              and not probe.animation_data.nla_tracks, "reader cleanup")
        probe.animation_data_clear()
        c.view_layer.update()

    rotations = {}
    for mode, prop, zero, target in (
        ("QUATERNION", "rotation_quaternion", [1, 0, 0, 0], [sqrt(0.5), 0, 0, sqrt(0.5)]),
        ("AXIS_ANGLE", "rotation_axis_angle", [0, 0, 0, 1], [pi/2, 0, 0, 1]),
    ):
        child.rotation_mode = mode
        setattr(child, prop, zero)
        child.lock_rotation = (True, False, False)
        child.lock_rotations_4d = child.lock_rotation_w = False
        c.view_layer.update()
        blocked(target, "LOCKED_ROTATION")
        child.lock_rotations_4d = child.lock_rotation_w = True
        c.view_layer.update()
        blocked(target, "LOCKED_ROTATION")
        child.lock_rotation_w = False
        c.view_layer.update()
        kept = success(bt.model(plan=plan(target), keep=True))
        tip = fixture.pose(ids[0], "WORLD")["tail"]
        check(dist(tip, [-1, 2, 0]) < fixture.EPS and dist(getattr(child, prop), target) < fixture.EPS
              and not rig.animation_data and child.rotation_mode == mode, (tip, kept))
        if mode == "QUATERNION":
            # 只增加外部引用，不触碰骨架的通道、约束或动画。
            curve = reader(prop, 3)
            c.view_layer.update()
            external = deps()
            check(external["total"] == external["external_driver_total"] == 1 and not rig.animation_data
                  and external["items"][0]["owner"]["uid"] == pid, external)
            blocked(zero, "EXTERNAL_DRIVER")
            failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
            check(curve.driver.variables[0].targets[0].id == rig and fixture.pose(ids[0], "WORLD")["tail"] == tip,
                  "conflicting reader or pose lost")
            remove_reader()
        restored = success(bt.restore_model(token=kept["recovery"]))
        check(restored["restored"] and list(getattr(child, prop)) == zero and not deps()["total"]
              and fixture.pose(ids[0], "WORLD")["tail"] == [0, 3, 0] and child.rotation_mode == mode
              and child.lock_rotations_4d and not child.lock_rotation_w and child.lock_rotation[0], restored)
        rotations[mode] = dict(tail=tip, restored=True, w_locked=True, non_4d_locked=True)

    child.rotation_mode = "XYZ"
    child.rotation_euler = (0, 0, 0)
    child.lock_rotation = (False, False, False)
    child.lock_rotations_4d = False
    limit = root.constraints.new("LIMIT_ROTATION")
    ik = child.constraints.new("IK")
    ik.chain_count = 2
    follow = probe.constraints.new("COPY_ROTATION")
    follow.target, follow.subtarget = rig, child.name
    limit.mute = ik.mute = follow.mute = True
    incoming = child.driver_add("scale", 0)
    incoming.driver.type = "AVERAGE"
    var = incoming.driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id = rig
    var.targets[0].data_path = root.path_from_id("scale") + "[0]"
    incoming.mute = True
    outgoing = reader("rotation_euler", 2)
    var = outgoing.driver.variables.new()
    var.type = "TRANSFORMS"
    var.targets[0].id = rig
    var.targets[0].bone_target = root.name
    c.view_layer.update()
    target = [0, 0, pi/2]
    reasons = ("POSE_CONSTRAINT", "IK_CONSTRAINT", "POSE_DRIVER", "EXTERNAL_CONSTRAINT", "EXTERNAL_DRIVER")
    first = blocked(target, *reasons)
    full = deps()
    check(first["total"] == full["total"] == 5 and first["truncated"] and first["next_offset"] == 1
          and first["dependency_id"] == full["dependency_id"] and set(first["blockers"]) == set(reasons)
          and full["ancestors"] == ["Root"] and deps("Root")["descendants"] == ["Child"]
          and full["constraint_total"] == 2 and full["ik_total"] == full["driver_total"] == 1
          and full["external_constraint_total"] == full["external_driver_total"] == 1, (first, full))
    pages = [deps(limit=1, offset=i) for i in range(full["total"])]
    check(all(p["dependency_id"] == first["dependency_id"] and p["blockers"] == first["blockers"]
              for p in pages) and first["items"] == pages[0]["items"] and not pages[-1]["truncated"], pages)
    rows = {p["items"][0]["blocker"]: p["items"][0] for p in pages}
    write, read = rows["POSE_DRIVER"], rows["EXTERNAL_DRIVER"]
    sources = next(r for r in full["items"] if r["blocker"] == "EXTERNAL_DRIVER")["details"]["variables"]
    check(rows["POSE_CONSTRAINT"]["relation"] == "ANCESTOR" and rows["POSE_CONSTRAINT"]["mute"]
          and rows["EXTERNAL_CONSTRAINT"]["details"]["subtarget"] == child.name
          and rows["IK_CONSTRAINT"]["mute"] and rows["IK_CONSTRAINT"]["details"]["chain_count"] == 2
          and write["mute"] and write["bone"] == child.name and write["relation"] == "TARGET"
          and write["details"]["variables"][0]["targets"][0]["bone"] == root.name
          and read["details"]["variables_truncated"] and read["owner"]["uid"] == pid
          and [v["targets"][0]["bone"] for v in sources] == ["Child", "Root"]
          and all(v["targets"][0]["direct"] for v in sources), full)
    remove_reader()
    probe.constraints.remove(follow)
    root.constraints.remove(limit)
    child.constraints.remove(ik)
    check(child.driver_remove("scale", 0) and not rig.animation_data.drivers, "incoming driver cleanup")
    rig.animation_data_clear()
    c.view_layer.update()
    check(not deps()["total"] and plan(target)["ready"], "dependency cleanup")

    # 动作和 NLA 独立验证，不在持有恢复凭据时插入关键帧。
    check(child.keyframe_insert(data_path="rotation_euler", index=2, frame=1), "keyframe")
    ad = rig.animation_data
    action = ad.action
    aid = action.session_uid
    check(aid not in actions and ad.action_slot is not None, "action identity")
    track = ad.nla_tracks.new()
    track.mute = True
    strip = track.strips.new("BT_Muted", 10, action)
    strip.action_slot = ad.action_slot
    c.view_layer.update()
    animation = deps()
    binding, channel, nla = animation["items"]
    slot = binding["details"]["slot"]
    check(animation["action_total"] == animation["channel_total"] == animation["nla_total"] == 1
          and binding["details"]["action"]["uid"] == nla["details"]["action"]["uid"] == aid
          and slot["handle"] == ad.action_slot.handle and slot == channel["details"]["slot"] == nla["details"]["slot"]
          and channel["bone"] == "Child" and channel["details"]["array_index"] == 2
          and nla["details"]["track_mute"], animation)
    blocked(target, "POSE_ACTION", "POSE_NLA")
    rig.animation_data_clear()
    c.view_layer.update()
    check(action.session_uid == aid and not action.users and not d.user_map(subset=[action])[action],
          "action cleanup conflict")
    d.actions.remove(action, do_unlink=False)
    check(probe.session_uid == pid and probe.users == 1 and list(probe.users_collection) == [c.scene.collection],
          "reader cleanup conflict")
    d.objects.remove(probe, do_unlink=True)
    fixture.remove(*ids)
    selected = {row[0] for row in before["objects"] if row[1]}
    for obj in c.view_layer.objects:
        obj.select_set(obj.session_uid in selected)
        if obj.session_uid == before["context"][-1]:
            c.view_layer.objects.active = obj
    c.view_layer.update()
    check(snapshot() == before and {a.session_uid for a in d.actions} == actions, "guard restoration")
    return dict(rotations=rotations, new_reader_conflict=True, restored=True, pages=len(pages),
                blockers=first["blockers"], ik_chain=rows["IK_CONSTRAINT"]["details"]["chain_count"],
                driver_sources=[v["targets"][0]["bone"] for v in sources], slot=slot,
                animation_blockers=animation["blockers"], track_mute=nla["details"]["track_mute"])
