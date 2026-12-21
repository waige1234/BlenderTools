"""工厂副本内跨角色预检保护。错误输入和无效映射不应触发场景写入。"""

import json
import math


def exercise_hierarchy(bt, bpy, check, success, failure):
    """额外三骨对照。只在工厂基线与重开之间存在，不保存此样例。"""
    import blender_rig as fixture
    from animation_guards import _curve

    def build(name, lengths, roll):
        uid = fixture.build(name, lengths)[1][0]
        bones = fixture.switch(uid, "OBJECT", "EDIT").data.edit_bones
        child = bones["Child"]
        child.roll = roll
        tip = bones.new("Tip")
        tip.head, tip.tail = child.tail, (0, 1+sum(lengths), 0)
        tip.parent, tip.use_connect = child, True
        fixture.switch(uid, "EDIT", "OBJECT")
        return uid

    source = build("BT_Short", (1, 2), 0)
    target = build("BT_Tall", (2, 3), math.pi/4)
    args = dict(source_uid=source, target_uid=target, root="Root", supports=[dict(bone="Tip", point="TAIL")])
    full = success(bt.plan_retarget(**args))
    rows = full["items"]
    ratios = [row["ratio"] for row in rows]
    roll = rows[1]["rest_angle_deg"]
    check(full["ready"] and ratios == [2, 1.5, 1] and full["scale"] == 1.5
          and {"NON_UNIFORM_SCALE", "REST_ORIENTATION", "NO_ACTION_OR_STRIP"} <= set(full["warnings"])
          and abs(roll-45) < 0.001 and rows[1]["direction_angle_deg"] == 0, full)
    check(success(bt.plan_retarget(**args, scale_bone="Root"))["scale"] == 2, "root scale")
    partial = [dict(source=k, target=k) for k in ("Root", "Tip")]
    skipped = success(bt.plan_retarget(**args, mapping=partial))
    check({"UNMAPPED_ANCESTOR", "INVALID_SUPPORT"} <= set(skipped["blockers"]), skipped)
    sample = success(bt.retarget_motion(**args))["sample"]
    bones = fixture.switch(target, "OBJECT", "EDIT").data.edit_bones
    failure(bt.plan_retarget(**args), "WRONG_MODE")
    failure(bt.retarget_motion(**args), "WRONG_MODE")
    bones["Child"].roll = 0
    fixture.switch(target, "EDIT", "OBJECT")
    failure(bt.retarget_motion(**args, reference=sample), "REFERENCE_MISMATCH")
    sample = success(bt.retarget_motion(**args))["sample"]
    obj = next(o for o in bpy.context.view_layer.objects if o.session_uid == target)
    action = bpy.data.actions.new("BT_Track")
    _curve(action, "OBJECT", "Translation", "location", 4)
    track = obj.animation_data_create().nla_tracks.new()
    clip = track.strips.new("Remap", 1, action)
    clip.action_slot = action.slots[0]
    bpy.context.view_layer.update()
    changed = success(bt.plan_retarget(**args))
    check(changed["target"]["animation"]["strip_total"] == 1 and "NLA_TRACKS" in changed["warnings"], changed)
    failure(bt.retarget_motion(**args, reference=sample), "REFERENCE_MISMATCH")
    current = success(bt.retarget_motion(**args))["sample"]
    bpy.context.scene.frame_set(2)
    result = success(bt.retarget_motion(**args, reference=current))["comparison"]
    check(result["root"]["target_object_delta"] == [1, 0, 0]
          and result["supports"][0]["target_sliding"], result)
    bpy.context.scene.frame_set(1)
    bones = fixture.switch(target, "OBJECT", "EDIT").data.edit_bones
    tip = bones["Tip"]
    tip.use_connect = False
    tip.parent = bones["Root"]
    fixture.switch(target, "EDIT", "OBJECT")
    broken = success(bt.plan_retarget(**args))
    check({"PARENT_MISMATCH", "CONNECTION_MISMATCH", "INVALID_SUPPORT"} <= set(broken["blockers"]), broken)
    return dict(ratios=ratios, median=full["scale"], roll=roll, direction=rows[1]["direction_angle_deg"],
                skipped=skipped["blockers"], broken=broken["blockers"], nla_delta=result["root"]["target_delta"])


def _transforms(bt, bpy, check, success, failure, target, args, reference):
    # 仅台架能改变合成输入。固定场景时间以分别验证对象带动、姿势和世界 Z 方向。
    scene, layer = bpy.context.scene, bpy.context.view_layer
    joint = target.pose.bones["Base"]
    loc, rot, scale = tuple(target.location), tuple(target.rotation_euler), tuple(target.scale)
    pose, display = tuple(joint.rotation_euler), target.data.pose_position
    fps = scene.render.fps
    uid, aid = target.session_uid, target.animation_data.action.session_uid

    def report():
        layer.update()
        return success(bt.retarget_motion(**args, reference=reference))["comparison"]

    def refused(reason):
        layer.update()
        data = success(bt.plan_retarget(**args))
        check(not data["ready"] and reason in data["target"]["blockers"], data)
        failure(bt.retarget_motion(**args), "BLOCKED")

    try:
        target.scale = (-1, 1, 1)
        refused("MIRRORED_TRANSFORM")
        target.scale = (1, 1, 0)
        refused("SINGULAR_TRANSFORM")
        target.scale = (1, 2, 1)
        refused("NON_UNIFORM_TRANSFORM")
        target.scale = (2, 2, 2)
        layer.update()
        large = success(bt.plan_retarget(**args))
        check(large["ready"] and abs(large["world_scale"] - 3) < 2e-5, large)
        target.scale = scale
        target.data.pose_position = "REST"
        refused("REST_DISPLAY")
        target.data.pose_position = display
        scene.render.fps = 24
        layer.update()
        failure(bt.retarget_motion(**args, reference=reference), "REFERENCE_MISMATCH")
        scene.render.fps = fps

        target.location.z += 0.75
        lifted = report()
        tip, = lifted["supports"]
        check(tip["target_lifted"] and not tip["target_sliding"] and abs(tip["target_dz"]-0.75) < 2e-5
              and math.dist(lifted["root"]["target_carried_delta"], [0, 0, 0.75]) < 2e-5
              and math.hypot(*lifted["root"]["target_pose_delta"]) < 2e-5, lifted)
        target.location.z -= 1
        dropped = report()["supports"][0]
        check(dropped["target_dropped"] and abs(dropped["target_dz"]+0.25) < 2e-5, dropped)
        target.location = loc
        target.rotation_euler.z += math.pi/2
        carried = report()["root"]
        check(abs(carried["angle_error_deg"]-90) < 0.001 and abs(carried["target_object_angle_deg"]-90) < 0.001
              and carried["target_pose_angle_deg"] < 0.001, carried)
        target.rotation_euler = rot
        joint.rotation_euler.z = math.pi/6
        pose_only = report()["root"]
        check(abs(pose_only["angle_error_deg"]-30) < 0.001 and pose_only["target_object_angle_deg"] < 0.001
              and abs(pose_only["target_pose_angle_deg"]-30) < 0.001, pose_only)
    finally:
        check(target.session_uid == uid and target.animation_data.action.session_uid == aid, "unexpected target")
        scene.render.fps = fps
        target.data.pose_position = display
        target.location, target.rotation_euler, target.scale = loc, rot, scale
        joint.rotation_euler = pose
        layer.update()
    final = success(bt.retarget_motion(**args))["sample"]
    check(final == reference, "guard positions not restored")
    return dict(scale=large["world_scale"], lift=tip["target_dz"], drop=dropped["target_dz"],
                object_deg=carried["angle_error_deg"], pose_deg=pose_only["angle_error_deg"], restored=True)


def exercise_guards(bt, bpy, check, success, failure, source, target, args):
    def inspect(**overrides):
        return success(bt.plan_retarget(**dict(args, **overrides)))

    def blocked(reason, **overrides):
        report = inspect(**overrides)
        check(not report["ready"] and reason in report["blockers"], report)
        failure(bt.retarget_motion(**dict(args, **overrides)), "BLOCKED")
        return report

    full = inspect()
    check(full["ready"] and full["target"]["shared"] and "REST_ORIENTATION" in full["warnings"], full)
    check(full["source"]["animation"]["slot_status"] == full["target"]["animation"]["slot_status"] == "BOUND",
          full)
    failure(bt.model(plan=full), "INVALID_ARGUMENT")
    one = inspect(limit=1)
    two = inspect(limit=1, offset=1)
    check(one["items"] + two["items"] == full["items"] and one["binding_id"] == two["binding_id"]
          and one["next_offset"] == 1 and two["next_offset"] is None, "mapping pages")
    root, child = args["mapping"]
    blocked("MISSING_TARGET", mapping=None)
    blocked("INVALID_ROOT", root=child["source"])
    blocked("MISSING_SOURCE", mapping=[root, dict(child, source="Missing")])
    blocked("DUPLICATE_SOURCE", mapping=[root, child, child])
    blocked("DUPLICATE_TARGET", mapping=[root, dict(child, target=root["target"])])
    blocked("PARENT_MISMATCH", mapping=[dict(root, target=child["target"]), dict(child, target=root["target"])])
    blocked("UNMAPPED_ANCESTOR", mapping=[child])
    blocked("INVALID_SCALE_BONE", scale_bone="Missing")
    blocked("INVALID_SUPPORT", supports=[dict(bone="Missing", point="HEAD")])
    partial = inspect(mapping=[root], supports=[], scale_bone=None)
    check(partial["ready"] and "PARTIAL_MAPPING" in partial["warnings"]
          and partial["unmapped_source"]["items"] == [child["source"]], partial)
    check(inspect(scale_bone=None)["scale_method"] == "MEDIAN", "median")
    peer, = [o for o in bpy.context.view_layer.objects if o.data == target.data and o.name == "BT_Scaled"]
    exact = dict(source_uid=target.session_uid, target_uid=peer.session_uid, root="Base",
                 supports=[dict(bone="Tip", point=p) for p in ("HEAD", "TAIL")])
    report = success(bt.plan_retarget(**exact))
    check(report["ready"] and report["mapping_mode"] == "EXACT" and report["scale"] == 1
          and "SAME_ARMATURE_DATA" in report["warnings"], report)
    check(len(success(bt.retarget_motion(**exact))["sample"]["target"]["supports"]) == 2, "supports")
    off_page = inspect(limit=1, mapping=[root, dict(child, target="missing")])
    check(not off_page["ready"] and "MISSING_TARGET" in off_page["blockers"]
          and off_page["items"][0]["blockers"] == [], off_page)
    base = success(bt.retarget_motion(**args))
    sample = json.loads(json.dumps(base["sample"]))
    check(base["comparison"] is None, "unexpected baseline comparison")
    same = success(bt.retarget_motion(**args, reference=sample))["comparison"]
    check(same["root"]["error"] == 0 and same["supports"][0]["status"] == "PLANTED", same)
    failure(bt.retarget_motion(**dict(args, supports=[dict(bone=child["source"], point="HEAD")]),
                               reference=sample), "REFERENCE_MISMATCH")
    failure(bt.retarget_motion(**dict(args, target_uid=peer.session_uid), reference=sample), "REFERENCE_MISMATCH")
    transforms = _transforms(bt, bpy, check, success, failure, target, args, sample)
    sample["target"]["root"][0] += 0.5
    failure(bt.retarget_motion(**args, reference=sample), "INVALID_ARGUMENT")
    return dict(pages=True, blocked=True, reference=True, shared=True, exact=True, transforms=transforms)
