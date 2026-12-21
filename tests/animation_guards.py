"""工厂副本中验证无绑定、NLA 时间和共享形态键。只由 blender_animation 调用。"""

import blender_rig as fixture


def _curve(action, kind, name, path, end, *, start=0):
    slot = action.slots.new(kind, name)
    if not action.layers:
        action.layers.new("Layer").strips.new(type="KEYFRAME")
    bag = action.layers[0].strips[0].channelbags.new(slot)
    curve = bag.fcurves.new(path, index=0)
    for frame, value in ((1, start), (5, end)):
        curve.keyframe_points.insert(frame, value).interpolation = "LINEAR"
    curve.update()
    return slot.handle


def _delete_action(bpy, check, action, uid):
    check(action.session_uid == uid and action.users == 0 and not bpy.data.user_map(subset=[action])[action],
          "unexpected action user")
    bpy.data.actions.remove(action, do_unlink=False)


def _nla(bt, bpy, check, success, failure):
    rig, ids = fixture.build("BT_Track", (2, 1))
    uid = ids[0]
    action = bpy.data.actions.new("BT_Remap")
    aid = action.session_uid
    empty = success(bt.actions(uid=aid, fields=bt.help("actions")["fields"]))["items"][0]
    check(empty["slot_total"] == empty["curve_total"] == empty["owner_total"] == 0, empty)
    check(not success(bt.action_slots(action_uid=aid))["total"] and not action.slots, "created empty slot")
    path = rig.pose.bones["Root"].path_from_id("location")
    first = _curve(action, "OBJECT", "Ramp", path, 4)
    second = _curve(action, "OBJECT", "Offset", path, 2, start=2)
    unused = action.slots.new("OBJECT", "Unused").handle
    strip = action.layers[0].strips[0]
    check(not success(bt.fcurves(action_uid=aid, slot_handle=unused))["total"]
          and len(strip.channelbags) == 2, "created unused bag")
    failure(bt.fcurves(action_uid=aid, slot_handle=0), "SLOT_NOT_FOUND")
    ad = rig.animation_data_create()

    def clip(track, name, start, slot):
        item = track.strips.new(name, start, action)
        item.action_slot = action.slots[slot]
        # 多槽动作可能以 0..1 的空槽区间初始化。绑定槽后显式核准两个时间域。
        item.extrapolation = "NOTHING"
        item.action_frame_end = 5
        item.action_frame_start = 1
        item.frame_start = start
        item.frame_end = start + 4
        check((item.action_frame_start, item.action_frame_end, item.frame_start, item.frame_end)
              == (1, 5, start, start + 4), "NLA clip range")
        return item

    track = ad.nla_tracks.new()
    track.name = "Ramp"
    ramp = clip(track, "Repeat", 10, 0)
    ramp.scale, ramp.repeat = 2, 2
    clip(track, "Adjacent", 26, 0)
    overlay = ad.nla_tracks.new(prev=track)
    overlay.name = "Overlay"
    add = clip(overlay, "Add", 12, 1)
    add.blend_type = "ADD"
    scene = bpy.context.scene
    scene.frame_set(14, subframe=0.5)
    info = success(bt.animation(uid=uid, fields=bt.help("animation")["fields"]))
    check(info["slot_status"] == "NO_ACTION" and info["curve_total"] == 0
          and info["strip_total"] == 3 and info["track_total"] == 2 and info["use_nla"], info)
    tracks = success(bt.nla_tracks(uid=uid, fields=bt.help("nla_tracks")["fields"]))
    check([t["strip_total"] for t in tracks["items"]] == [2, 1], tracks)
    rows = success(bt.nla_strips(uid=uid, fields=bt.help("nla_strips")["fields"]))["items"]
    check([(r["track_index"], r["path"], r["slot"]["handle"], r["frame_start"], r["frame_end"])
           for r in rows] == [(0, [0], first, 10, 26), (0, [1], first, 26, 30), (1, [0], second, 12, 16)]
          and rows[0]["repeat"] == rows[0]["scale"] == 2 and rows[2]["blend_type"] == "ADD", rows)
    slots = success(bt.action_slots(action_uid=aid, fields=bt.help("action_slots")["fields"]))["items"]
    check([(s["owner_total"], s["nla_total"], s["curve_total"]) for s in slots] ==
          [(1, 2, 1), (1, 1, 1), (0, 0, 0)], slots)
    summary, = success(bt.actions(uid=aid, fields=bt.help("actions")["fields"]))["items"]
    check(summary["owner_total"] == 1 and summary["binding_total"] == summary["nla_total"] == 3
          and summary["active_total"] == 0, summary)
    raw, = success(bt.fcurves(action_uid=aid, slot_handle=first, frames=[14.5, 3.25]))["items"]
    check([s["value"] for s in raw["samples"]] == [4, 2.25]
          and (scene.frame_current, scene.frame_subframe) == (14, 0.5), raw)

    def read(frame, expected):
        scene.frame_set(int(frame), subframe=frame-int(frame))
        head = fixture.pose(uid, "WORLD", "Root")["head"]
        check(abs(head[0] - expected) < 2e-5, (frame, head, expected))
        return head[0]

    frames = [(11, 0.5), (14.5, 4.25), (17, 3.5), (18.5, 0.25), (22, 2), (27, 1)]
    samples = [[f, read(f, expected)] for f, expected in frames]
    overlay.mute = True
    muted = read(14.5, 2.25)
    binding, = success(bt.action_bindings(action_uid=aid, slot_handle=second,
                                          fields=bt.help("action_bindings")["fields"]))["items"]
    check(binding["track_mute"] and binding["kind"] == "NLA" and binding["owner"]["uid"] == uid
          and binding["slot"]["handle"] == second, binding)
    check(success(bt.nla_strips(uid=uid, track_index=1))["items"][0]["track_mute"], "mute")
    overlay.mute = False
    restored = read(14.5, 4.25)
    add.use_animated_influence = True
    # 此构建开启影响动画时已为新条带添加初始键。只在本次新建的条带中布置两键对照。
    influence, = add.fcurves
    check(influence.data_path == "influence" and len(influence.keyframe_points) == 1, "initial key")
    influence.keyframe_points.clear()
    for f, weight in ((13.5, 0.25), (15.5, 0.75)):
        influence.keyframe_points.insert(f, weight).interpolation = "LINEAR"
    influence.update()
    control, = success(bt.nla_strips(uid=uid, track_index=1,
                                     fields=["use_animated_influence", "fcurves"]))["items"]
    check(control["use_animated_influence"] and control["fcurve_total"] == 1
          and control["fcurves"][0]["data_path"] == "influence"
          and control["fcurves"][0]["keyframe_total"] == 2, control)
    weighted = read(14.5, 3.25)
    rig.animation_data_clear()
    _delete_action(bpy, check, action, aid)
    fixture.remove(*ids)
    return dict(slots=[first, second, unused], bindings=summary["binding_total"], owners=summary["owner_total"],
                raw=raw["samples"], samples=samples, muted=muted, restored=restored,
                weighted=weighted, control=control)


def _shape(bt, bpy, check, success):
    mesh = bpy.data.meshes.new("BT_Shared")
    mesh.from_pydata([(0, 0, 0)], [], [])
    obj = fixture.link("BT_One", mesh)
    other = fixture.link("BT_Two", mesh)
    ids = [obj.session_uid, other.session_uid]
    mid = mesh.session_uid
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Raise")
    key.data[0].co.z = 2
    keys = mesh.shape_keys
    action = bpy.data.actions.new("BT_Key")
    aid = action.session_uid
    handle = _curve(action, "KEY", keys.name, key.path_from_id("value"), 1)
    ad = keys.animation_data_create()
    ad.action = action
    ad.action_slot = action.slots[0]
    bpy.context.scene.frame_set(3)
    graph = bpy.context.evaluated_depsgraph_get()
    heights = []
    for item in (obj, other):
        for kind in ("OBJECT", "DATA"):
            info = success(bt.animation(uid=item.session_uid, owner=kind))
            check(info["slot_status"] == "NO_ANIMATION" and info["action"] is None, info)
        info = success(bt.animation(uid=item.session_uid, owner="SHAPE_KEYS"))
        check(info["slot"]["handle"] == handle and info["owner"]["uid"] == keys.session_uid
              and info["action"]["uid"] == aid and info["curve_total"] == 1, info)
        heights.append(item.evaluated_get(graph).data.vertices[0].co.z)
    owner, = success(bt.action_bindings(action_uid=aid))["items"]
    check(owner["owner"]["uid"] == keys.session_uid and abs(key.value - 0.5) < 2e-5
          and all(abs(z - 1) < 2e-5 for z in heights), (owner, key.value, heights))
    curve = action.layers[0].strips[0].channelbags[0].fcurves[0]
    curve.modifiers.new("CYCLES")
    curve.update()
    action.update_tag()
    keys.update_tag()
    bpy.context.view_layer.update()
    # 独立读取者跟随共享 Key 的实际值。用普通变量，不运行表达式。
    driver = other.driver_add("location", 2).driver
    driver.type = "AVERAGE"
    var = driver.variables.new()
    var.type = "SINGLE_PROP"
    target = var.targets[0]
    target.id_type, target.id, target.data_path = "KEY", keys, key.path_from_id("value")
    bpy.context.scene.frame_set(6)
    desc, = success(bt.animation(uid=ids[1]))["drivers"]
    check(desc == dict(data_path="location", array_index=2, mute=False, type="AVERAGE", variable_total=1), desc)
    spec = dict(action_uid=aid, slot_handle=handle, data_path=key.path_from_id("value"), array_index=0)
    cycle, = success(bt.fcurves(**spec, fields=bt.help("fcurves")["fields"], frames=[2, 6]))["items"]
    points = success(bt.keyframes(**spec, fields=bt.help("keyframes")["fields"]))
    check(cycle["modifiers"] == ["CYCLES"] and [s["value"] for s in cycle["samples"]] == [0.25, 0.25]
          and points["total"] == 2 and [r["frame"] for r in points["items"]] == [1, 5], (cycle, points))
    evaluated = other.evaluated_get(bpy.context.evaluated_depsgraph_get())
    z, driven = evaluated.data.vertices[0].co.z, evaluated.location.z
    check(abs(z - 0.5) < 2e-5 and abs(driven - 0.25) < 2e-5,
          (z, driven, key.value, ad.action_extrapolation, cycle))
    check(other.driver_remove("location", 2), "reader cleanup")
    other.animation_data_clear()
    keys.animation_data_clear()
    _delete_action(bpy, check, action, aid)
    for item, uid in zip((obj, other), ids, strict=True):
        check(item.session_uid == uid and item.data.session_uid == mid and item.users == 1
              and list(item.users_collection) == [bpy.context.scene.collection], "mesh cleanup conflict")
        bpy.data.objects.remove(item, do_unlink=True)
    check(mesh.users == 0 and not bpy.data.user_map(subset=[mesh])[mesh], "mesh user")
    bpy.data.meshes.remove(mesh, do_unlink=False)
    return dict(owner_type=owner["owner"]["id_type"], value=0.5, heights=heights,
                cycles=cycle["samples"], vertex_z=z, driven_z=driven)


def exercise_guards(bt, bpy, check, success, failure):
    c = bpy.context
    active = c.active_object
    frame, sub = c.scene.frame_current, c.scene.frame_subframe
    check(c.selected_objects == [active] and not bpy.data.shape_keys and not bpy.data.actions, "factory guard")
    check(not success(bt.actions())["total"] and not success(bt.nla_tracks())["total"]
          and not success(bt.nla_strips())["total"] and not active.animation_data, "empty animation")
    missing = success(bt.animation(owner="SHAPE_KEYS"))
    check(missing["slot_status"] == "NO_OWNER" and active.data.shape_keys is None, missing)
    nla = _nla(bt, bpy, check, success, failure)
    shape = _shape(bt, bpy, check, success)
    fixture.select(active)
    c.scene.frame_set(frame, subframe=sub)
    check(not bpy.data.actions and not bpy.data.shape_keys and not bpy.data.armatures, "guard leftovers")
    return dict(empty=True, nla=nla, shape=shape)
