"""后台独立验证 Key 驱动的双向直接引用、带槽位动作和静音 NLA。"""


def exercise_animation(bt, bpy, check, success, failure):
    from math import dist
    from blender_phase_one import snapshot
    from skin_deform import EPS

    before = snapshot()
    c, d = bpy.context, bpy.data
    initial_actions = {a.session_uid for a in d.actions}
    initial_keys = {k.session_uid for k in d.shape_keys}
    mesh = d.meshes.new("BT_Animated")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.update()
    mesh_uid = mesh.session_uid
    objects = []

    def link(name, data=None):
        obj = d.objects.new(name, data)
        c.scene.collection.objects.link(obj)
        objects.append((obj, obj.session_uid))
        return obj

    obj, control, probe = link("BT_Keys", mesh), link("BT_Input"), link("BT_Reader")
    obj.shape_key_add(name="Basis", from_mix=False)
    driven = obj.shape_key_add(name='Move"左', from_mix=False)
    motion = obj.shape_key_add(name="Motion", from_mix=False)
    driven.value = motion.value = 0.0
    driven.data[0].co.x = 2.0
    motion.data[1].co.z = 1.0
    keys = mesh.shape_keys
    uid, kid = obj.session_uid, keys.session_uid
    path = driven.path_from_id("value")

    def drivers(**kw):
        return success(bt.shape_drivers(uid=uid, **kw))

    def blocked(reason):
        plan = success(bt.plan_shape_edit(uid=uid, key=driven.name, indices=[0], delta=[0, 0, 1]))
        check(not plan["ready"] and reason in plan["blockers"], plan)
        failure(bt.model(plan=plan), "SHAPE_BLOCKED")
        return plan["blockers"]

    c.view_layer.update()
    check(drivers()["total"] == 0 and not keys.animation_data, "empty animation")
    # 无骨架、无动画的单用户网格先完成一次真实预演。绝对键单独只读。
    request = success(bt.plan_shape_edit(uid=uid, key=driven.name, indices=[0], delta=[0, 0, 1]))
    check(request["ready"] and request["value"] == 0 and request["armature_uid"] is None, request)
    silent = success(bt.model(plan=request))
    check(silent["attributes_verified"] and silent["restored"] and not silent["geometry_changed"]
          and obj.data == mesh and mesh.shape_keys.session_uid == kid, silent)
    keys.use_relative = False
    c.view_layer.update()
    absolute = success(bt.shape_keys(uid=uid, key=driven.name, fields=["depth", "delta_reference"]))
    check(absolute["use_relative"] is False and absolute["items"] == [
        {"depth": None, "delta_reference": "Basis"}], absolute)
    blocked("ABSOLUTE_KEYS")
    keys.use_relative = True
    c.view_layer.update()

    # 保留后新出现的直接引用必须阻止恢复，即使坐标和滑块完全没动。
    fresh = success(bt.plan_shape_edit(uid=uid, key=driven.name, indices=[0], delta=[0, 0, 1]))
    kept = success(bt.model(plan=fresh, keep=True))
    check(mesh.users == 0 and obj.data.session_uid == kept["copy_data_uid"], kept)
    # 先建立外部读取者，Key 自身仍无动画。不能因 Key.animation_data 为空漏掉该依赖。
    reader = probe.driver_add("location", 2)
    reader.driver.type = "AVERAGE"
    variable = reader.driver.variables.new()
    variable.type = "SINGLE_PROP"
    target = variable.targets[0]
    target.id_type = "KEY"
    target.id = keys
    target.data_path = path
    c.view_layer.update()
    failure(bt.restore_model(token=kept["recovery"]), "RESTORE_CONFLICT")
    check(obj.data.session_uid == kept["copy_data_uid"] and target.id == keys, "new driver lost")
    target.id = None
    c.view_layer.update()
    success(bt.restore_model(token=kept["recovery"]))
    check(obj.data == mesh and obj.data.shape_keys == keys, "driver conflict retry")
    target.id = keys
    c.view_layer.update()
    external = drivers(key=driven.name)
    check(not keys.animation_data and external["incoming"] == 0 and external["outgoing"] == 1
          and external["total"] == 1, external)
    blocked("DRIVER_TARGET")

    incoming = driven.driver_add("value")
    incoming.driver.type = "AVERAGE"
    variable = incoming.driver.variables.new()
    variable.type = "TRANSFORMS"
    target = variable.targets[0]
    target.id = control
    target.transform_type = "LOC_X"
    target.transform_space = "LOCAL_SPACE"
    observations = []
    for value in (0.25, 0.75):
        control.location.x = value
        c.view_layer.update()
        page = success(bt.shape_keys(uid=uid, key=driven.name, fields=["name", "value", "evaluated_value"]))
        graph = c.evaluated_depsgraph_get()
        point = list(obj.evaluated_get(graph).data.vertices[0].co)
        z = probe.evaluated_get(graph).matrix_world.translation.z
        row, = page["items"]
        error = dist(point, [2*value, 0, 0])
        check(abs(row["evaluated_value"] - value) <= EPS and abs(z - value) <= EPS and error <= EPS,
              (value, row, point, z))
        observations.append(dict(input=value, original=row["value"], evaluated=row["evaluated_value"],
                                 vertex=point, reader=z, error=error))
    page = drivers(key=driven.name, limit=1)
    second = drivers(key=driven.name, limit=1, offset=1)
    write, read = page["items"][0], second["items"][0]
    a, b = (row["variables"][0]["targets"][0] for row in (write, read))
    check(page["total"] == 2 and page["truncated"] and not second["truncated"]
          and write["owner"]["uid"] == kid and write["key"] == read["key"] == driven.name
          and write["direction"] == "INCOMING" and read["direction"] == "OUTGOING"
          and write["data_path"] == b["data_path"] == path and read["owner"]["uid"] == probe.session_uid
          and a["id"]["uid"] == control.session_uid and a["transform_space"] == "LOCAL_SPACE"
          and a["transform_type"] == "LOC_X" and b["id"]["uid"] == kid
          and all(r["is_valid"] and r["curve_valid"] and not r["missing_targets"] for r in (write, read)),
          (page, second))
    check(drivers(key=motion.name)["total"] == 0, "driver filter")
    incoming.mute = True
    c.view_layer.update()
    check(drivers()["items"][0]["mute"], "muted driver")
    muted = blocked("DRIVEN_KEYS")
    incoming.mute = False
    motion.value = 0.5
    check(motion.keyframe_insert(data_path="value", frame=1), "keyframe")
    ad = keys.animation_data
    action = ad.action
    action_uid = action.session_uid
    check(action_uid not in initial_actions and ad.action_slot is not None, "action identity")
    track = ad.nla_tracks.new()
    track.mute = True
    strip = track.strips.new("BT_Muted", 10, action)
    strip.action_slot = ad.action_slot
    c.view_layer.update()
    animation = drivers(limit=1)["animation"]
    check(animation["action"]["uid"] == action_uid and animation["channel_total"] == 1
          and animation["slot"]["handle"] == ad.action_slot.handle
          and animation["channels"][0]["key"] == motion.name and animation["nla_tracks"] == 1
          and animation["strip_total"] == 1 and animation["strips"][0]["track_mute"]
          and animation["strips"][0]["action"]["uid"] == action_uid
          and animation["strips"][0]["slot"] == animation["slot"], animation)
    blocked("ANIMATED_DATA")
    check(obj.data == mesh and keys.session_uid == kid and keys.user == mesh
          and mesh.users == 1 and probe.driver_remove("location", 2), "driver cleanup")
    probe.animation_data_clear()
    keys.animation_data_clear()
    c.view_layer.update()
    check(not action.users and action.session_uid == action_uid and not d.user_map(subset=[action])[action],
          "action cleanup")
    d.actions.remove(action, do_unlink=False)
    for item, ident in reversed(objects):
        check(item.session_uid == ident and item.users == 1 and list(item.users_collection) == [c.scene.collection],
              "object acquired user")
        d.objects.remove(item, do_unlink=True)
    check(mesh.session_uid == mesh_uid and not mesh.users and not d.user_map(subset=[mesh])[mesh],
          "mesh acquired user")
    d.meshes.remove(mesh, do_unlink=False)
    c.view_layer.update()
    check(snapshot() == before and {a.session_uid for a in d.actions} == initial_actions
          and {k.session_uid for k in d.shape_keys} == initial_keys, "animation cleanup")
    return dict(samples=observations, incoming=page["incoming"], outgoing=page["outgoing"],
                new_reader_conflict=True,
                escaped_path=path, muted_blockers=muted, external_blocked=True, absolute_blocked=True,
                zero_slider_restored=True, animation=animation, restored=True)
