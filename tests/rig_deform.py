"""第三阶段工厂场景内的单骨驱动和蒙皮对照。只能由隔离验收脚本调用。"""

from math import dist


BONE = "Slide"
BASE = [(0, 0, 0), (0, 2, 0), (2, 0, 0)]
ORIGIN = (2, -3, 1)
FIELDS = ["name", "head", "tail", "matrix", "location", "matrix_basis", "driver_total", "drivers"]


def _sample(bt, bpy, check, success, rig, skin, control, shift, lift):
    control.location.x = shift
    skin.data.shape_keys.key_blocks["Lift"].value = lift
    bpy.context.view_layer.update()
    channel = rig.pose.bones[BONE]
    location = list(channel.location)
    basis = [list(row) for row in channel.matrix_basis]
    page = success(bt.pose_bones(uid=rig.session_uid, bone=BONE, space="WORLD", fields=FIELDS))
    row, = page["items"]
    check(row["name"] == BONE and row["driver_total"] == 1 and len(row["drivers"]) == 1, row)
    # 依赖图可能把驱动结果同步回原始通道，直接以此时实际 RNA 读数为准。
    check(row["location"] == location and row["matrix_basis"] == basis, row)
    graph = bpy.context.evaluated_depsgraph_get()
    evaluated = skin.evaluated_get(graph)
    check(evaluated.is_evaluated and evaluated.original == skin, "evaluated mesh identity")
    points = [list(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices]
    x, y, z = ORIGIN
    expected = [[x + shift, y, z + lift], [x + shift, y + 2, z], [x + 2, y, z]]
    errors = [dist(v, w) for v, w in zip(points, expected, strict=True)]
    head = [x + shift, y, z]
    check(dist(row["head"], head) <= 1e-6 and dist(row["tail"], expected[1]) <= 1e-6
          and dist([r[3] for r in row["matrix"][:3]], head) <= 1e-6, row)
    check(all(e <= 1e-6 for e in errors) and errors[2] == 0, (points, expected))
    group = skin.vertex_groups[BONE]
    check(group.lock_weight and [group.weight(i) for i in (0, 1)] == [1, 1]
          and not skin.data.vertices[2].groups and [tuple(v.co) for v in skin.data.vertices] == BASE,
          "weight, lock or original mesh changed")
    return dict(input_x=shift, lift=lift, location_x=location[0], head=row["head"],
                vertices=points, max_error=max(errors))


def exercise(bt, bpy, check, success):
    from blender_phase_one import snapshot

    c, d = bpy.context, bpy.data
    layer = c.view_layer
    check(bpy.app.background and c.mode == "OBJECT" and d.is_saved and layer.objects.active,
          "expected dedicated background baseline")
    before = snapshot()
    armatures = {a.session_uid for a in d.armatures}
    shape_keys = {k.session_uid for k in d.shape_keys}

    def create(name, data):
        obj = d.objects.new(name, data)
        c.scene.collection.objects.link(obj)
        layer.update()
        return obj

    def switch(uid, mode):
        check(c.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "mode poll")
        check(bpy.ops.object.mode_set(mode=mode) == {"FINISHED"}, "mode switch")
        layer.update()
        check(c.active_object.session_uid == uid and c.active_object.mode == mode, "rig identity")

    def remove(obj, uid):
        check(c.mode == "OBJECT" and obj.session_uid == uid and obj.users == 1
              and list(obj.users_collection) == [c.scene.collection], "object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)

    rig = create("BT_SlideRig", d.armatures.new("BT_SlideBones"))
    uid, aid = rig.session_uid, rig.data.session_uid
    for obj in list(c.selected_objects):
        obj.select_set(False)
    rig.select_set(True)
    layer.objects.active = rig
    switch(uid, "EDIT")
    try:
        bone = c.active_object.data.edit_bones.new(BONE)
        bone.head, bone.tail, bone.roll = (0, 0, 0), (0, 2, 0), 0
        bone.use_deform = True
    finally:
        switch(uid, "OBJECT")
    rig = c.active_object
    check(rig.data.session_uid == aid and aid not in armatures, "armature identity")
    mesh = d.meshes.new("BT_SlideMesh")
    mesh.from_pydata(BASE, [], [(0, 1, 2)])
    mesh.update()
    skin = create("BT_SlideSkin", mesh)
    control = create("BT_SlideControl", None)
    sid, cid = skin.session_uid, control.session_uid
    rig.location = skin.location = ORIGIN
    group = skin.vertex_groups.new(name=BONE)
    group.add([0, 1], 1.0, "REPLACE")
    group.lock_weight = True
    basis = skin.shape_key_add(name="Basis", from_mix=False)
    lift = skin.shape_key_add(name="Lift", from_mix=False)
    lift.relative_key = basis
    lift.data[0].co.z = 1
    lift.value = 0
    modifier = skin.modifiers.new("BT_Skin", "ARMATURE")
    modifier.object = rig
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    path = rig.pose.bones[BONE].path_from_id("location")
    curve = rig.driver_add(path, 0)
    curve.driver.type = "SUM"
    variable = curve.driver.variables.new()
    variable.type = "SINGLE_PROP"
    variable.targets[0].id = control
    variable.targets[0].data_path = "location[0]"
    layer.update()
    try:
        steps = [(0, 0), (0, 0.5), (1.5, 0.5), (0, 0.5), (0, 0)]
        samples = [_sample(bt, bpy, check, success, rig, skin, control, x, z) for x, z in steps]
        check(samples[-2:] == [samples[1], samples[0]] and curve.is_valid and curve.driver.is_valid,
              "driver or shape restoration")
    finally:
        control.location.x = lift.value = 0
        layer.update()
        check(rig.driver_remove(path, 0), "driver cleanup")
        check(not rig.animation_data.drivers and not rig.animation_data.action
              and not rig.animation_data.nla_tracks, "animation conflict")
        rig.animation_data_clear()
        check(skin.data == mesh and mesh.users == 1 and mesh.shape_keys.user == mesh
              and mesh.shape_keys.session_uid not in shape_keys, "skin identity")
        remove(skin, sid)
        check(mesh.users == 0 and not d.user_map(subset=[mesh])[mesh], "mesh cleanup conflict")
        d.meshes.remove(mesh, do_unlink=False)
        remove(control, cid)
        arm = rig.data
        check(arm.session_uid == aid and arm.users == 1, "armature ownership")
        remove(rig, uid)
        check(arm.users == 0 and not d.user_map(subset=[arm])[arm], "armature cleanup conflict")
        d.armatures.remove(arm, do_unlink=False)
        selected = {r[0] for r in before["objects"] if r[1]}
        for obj in layer.objects:
            if obj.session_uid in selected:
                obj.select_set(True)
            if obj.session_uid == before["context"][-1]:
                layer.objects.active = obj
        layer.update()
        check(snapshot() == before and {a.session_uid for a in d.armatures} == armatures
              and {k.session_uid for k in d.shape_keys} == shape_keys, "deformation sample restoration")
    return dict(samples=samples[:3], locked=True, unbound_unchanged=True, restored=True)
