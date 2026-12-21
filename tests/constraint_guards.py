"""独立双骨架。验证复制位置与缩放的实际效果，以及整栈、目标和外部依赖保护。"""

from math import dist


def exercise_guards(bt, bpy, check, success, failure):
    import blender_rig as fixture
    from blender_phase_one import snapshot

    before = snapshot()
    c, d = bpy.context, bpy.data
    actions = {a.session_uid for a in d.actions}
    source, source_ids = fixture.build("BT_Control", (3, 2))
    rig, ids = fixture.build("BT_Dependent", (2, 1))
    probe = fixture.link("BT_Reader", None)
    pid = probe.session_uid
    root, child = rig.pose.bones["Root"], rig.pose.bones["Child"]
    control = source.pose.bones["Root"]
    source.location = (4, 1, 1)
    source.scale = (2, 2, 2)
    control.location = (1, 2, 3)
    control.scale = (1.5, 2, 1)
    c.view_layer.update()
    reference = fixture.pose(source_ids[0], "WORLD", "Root")
    hits = {}

    def add(kind):
        item = root.constraints.new(kind)
        item.name = '跟随"左.' + kind
        item.target, item.subtarget = source, "Root"
        item.owner_space = item.target_space = "WORLD"
        c.view_layer.update()
        return item

    def deps(bone="Root", **kw):
        return success(bt.constraint_dependencies(uid=ids[0], bone=bone, limit=1, **kw))

    def plan(item, bone="Root", **kw):
        return success(bt.plan_constraint_edit(uid=ids[0], bone=bone, constraint=item.name, limit=1, **kw))

    def blocked(item, reason, bone="Root"):
        c.view_layer.update()
        page = deps(bone)
        request = plan(item, bone, influence=0.5)
        check(request["status"] == "BLOCKED" and not request["ready"] and reason in request["blockers"]
              and reason in page["blockers"] and page["dependency_id"] == request["dependencies"]["dependency_id"]
              and page["items"] == request["dependencies"]["items"], (request, page))
        state = [(k.name, k.influence, k.target_space) for k in rig.pose.bones[bone].constraints]
        failure(bt.model(plan=request, keep=True), "CONSTRAINT_BLOCKED")
        check(state == [(k.name, k.influence, k.target_space) for k in rig.pose.bones[bone].constraints],
              "blocked stack changed")
        hits[reason] = page["blockers"]
        return page

    def sample(item, influence=1, space="WORLD"):
        c.view_layer.update()
        graph = c.evaluated_depsgraph_get()
        final = rig.evaluated_get(graph).pose.bones["Root"]
        actual_head, actual_tail = tuple(final.head), tuple(final.tail)
        # 对象位置 (4,1,1) 且等比放大 2。目标骨架空间中的位置和缩放只取姿势通道。
        loc, scale = ((6, 5, 7), (3, 4, 2)) if space == "WORLD" else ((1, 2, 3), (1.5, 2, 1))
        head = [x * influence for x in loc] if item.type == "COPY_LOCATION" else [0, 0, 0]
        factors = [1 + (x-1)*influence for x in scale] if item.type == "COPY_SCALE" else [1, 1, 1]
        tail = [head[0], head[1] + 2*factors[1], head[2]]
        row = fixture.pose(ids[0], "WORLD", "Root")
        error = max(dist(actual_head, head), dist(actual_tail, tail), dist(row["head"], head),
                    dist(row["tail"], tail), dist([row["matrix"][i][i] for i in range(3)], factors))
        check(error < fixture.EPS and item.influence == influence and item.target_space == space
              and item.owner_space == "WORLD" and item.target == source and item.subtarget == control.name
              and tuple(root.location) == (0, 0, 0) and tuple(root.scale) == (1, 1, 1)
              and fixture.pose(source_ids[0], "WORLD", "Root") == reference, (head, tail, row, error))
        return dict(head=row["head"], tail=row["tail"], error=error)

    effects = {}
    for kind in ("COPY_LOCATION", "COPY_SCALE"):
        item = add(kind)
        base = sample(item)
        effects[kind] = dict(before=base)
        noop = plan(item, influence=1)
        check(noop["status"] == "NO_CHANGE" and not noop["ready"], noop)
        failure(bt.model(plan=noop), "NO_CHANGE")
        for label, changes in (("half", dict(influence=0.5)), ("pose", dict(target_space="POSE")),
                               ("both", dict(target_space="POSE", influence=0.5))):
            request = plan(item, **changes)
            check(request["ready"] and request["changed_count"] == len(changes) and sample(item) == base, request)
            kept = success(bt.model(plan=request, keep=True))
            effects[kind][label] = sample(item, changes.get("influence", 1), changes.get("target_space", "WORLD"))
            gap = kept["after"]["target_gap"]
            index = "WORLD" if label == "half" else "POSE"
            if kind == "COPY_LOCATION":
                expected = dist((6, 5, 7) if index == "WORLD" else (1, 2, 3), (0, 0, 0))
            else:
                expected = dist((3, 4, 2) if index == "WORLD" else (1.5, 2, 1), (1, 1, 1))
            check(abs(gap["value"] - expected * (1 - changes.get("influence", 1))) < fixture.EPS
                  and gap["quantity"] == kind[5:], (gap, expected))
            effects[kind][label]["gap"] = gap
            check(kept["recovery"] and not kept["restored"] and effects[kind][label]["tail"] != base["tail"], kept)
            restored = success(bt.restore_model(token=kept["recovery"]))
            check(restored["restored"] and sample(item) == base, restored)
        root.constraints.remove(item)

    focus = add("COPY_LOCATION")
    stale = plan(focus, influence=0.5)
    control.location.z += 1
    c.view_layer.update()
    failure(bt.model(plan=stale), "STALE_PLAN")
    check(control.location.z == 4 and focus.influence == 1, "stale plan applied")
    control.location.z = 3
    check(sample(focus) == effects["COPY_LOCATION"]["before"], "source rollback")

    # 首项合法，只在第二页设置阻止项，第一项的写入也必须被拒绝。
    extra = root.constraints.new("COPY_ROTATION")
    blocked(focus, "MISSING_TARGET")
    extra.target, extra.subtarget = source, "Missing"
    blocked(focus, "MISSING_SUBTARGET")
    extra.subtarget, extra.mute = "Child", True
    first = blocked(focus, "MUTED_CONSTRAINT")
    second = deps(offset=1)
    a, b = first["items"][0], second["items"][0]
    check(first["total"] == 2 and first["target_total"] == 1 and first["next_offset"] == 1
          and second["next_offset"] is None and first["dependency_id"] == second["dependency_id"]
          and first["blockers"] == second["blockers"] and a["name"] == focus.name and not a["blockers"]
          and a["target"]["uid"] == source_ids[0] and b["index"] == 1 and b["mute"]
          and "MUTED_CONSTRAINT" in b["blockers"], (first, second))
    root.constraints.remove(extra)
    focus.use_bbone_shape, focus.head_tail = True, 0.5
    blocked(focus, "BBONE_TARGET")
    focus.use_bbone_shape, focus.head_tail = False, 0
    ik = child.constraints.new("IK")
    ik.chain_count, ik.mute = 2, True
    blocked(focus, "IK_CONSTRAINT")
    child.constraints.remove(ik)

    def driver(curve, obj, path):
        curve.driver.type = "AVERAGE"
        var = curve.driver.variables.new()
        var.type = "SINGLE_PROP"
        var.targets[0].id = obj
        var.targets[0].data_path = path

    def clear_driver(owner, result):
        check(result and not owner.animation_data.drivers and not owner.animation_data.action
              and not owner.animation_data.nla_tracks, "driver cleanup conflict")
        owner.animation_data_clear()
        c.view_layer.update()
        check(plan(focus, influence=0.5)["ready"], "driver protection not released")

    probe.location.x = 1
    driver(focus.driver_add("influence"), probe, "location[0]")
    blocked(focus, "POSE_DRIVER")
    clear_driver(rig, focus.driver_remove("influence"))
    driver(probe.driver_add("location", 2), rig, focus.path_from_id("influence"))
    blocked(focus, "EXTERNAL_DRIVER")
    clear_driver(probe, probe.driver_remove("location", 2))
    driver(control.driver_add("location", 0), probe, "location[0]")
    blocked(focus, "TARGET_POSE_DRIVER")
    clear_driver(source, control.driver_remove("location", 0))
    check(control.keyframe_insert(data_path="location", index=0, frame=1), "control keyframe")
    action = source.animation_data.action
    aid = action.session_uid
    check(aid not in actions and source.animation_data.action_slot is not None, "control action")
    blocked(focus, "TARGET_POSE_ACTION")
    source.animation_data_clear()
    c.view_layer.update()
    check(action.session_uid == aid and not action.users and not d.user_map(subset=[action])[action],
          "control action cleanup conflict")
    d.actions.remove(action, do_unlink=False)
    check(plan(focus, influence=0.5)["ready"] and sample(focus) == effects["COPY_LOCATION"]["before"],
          "dependency cleanup")
    root.constraints.remove(focus)
    # 子骨读取父骨避免循环，仍应保护同一骨架内的引用。
    same = child.constraints.new("COPY_ROTATION")
    same.target, same.subtarget = rig, root.name
    blocked(same, "SELF_TARGET", bone="Child")
    child.constraints.remove(same)
    c.view_layer.update()
    check(probe.session_uid == pid and probe.users == 1 and list(probe.users_collection) == [c.scene.collection],
          "reader cleanup conflict")
    d.objects.remove(probe, do_unlink=True)
    fixture.remove(*ids)
    fixture.remove(*source_ids)
    selected = {row[0] for row in before["objects"] if row[1]}
    for obj in c.view_layer.objects:
        obj.select_set(obj.session_uid in selected)
        if obj.session_uid == before["context"][-1]:
            c.view_layer.objects.active = obj
    c.view_layer.update()
    check(snapshot() == before and {a.session_uid for a in d.actions} == actions, "factory restoration")
    return dict(effects=effects, blockers=hits, stale_target=True, pages=2, restored=True)
