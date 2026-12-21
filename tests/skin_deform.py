"""工厂样例。独立计算两个变形骨的线性混合，核实形态键、共享对照和锁定组。"""

from math import dist, pi


BASE = ((0, 0, 0), (1, 0, 0), (2, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0))
WEIGHTS = ((1, 0), (0.75, 0.25), (0, 1), (0.25, 0.75), (0.125, 0.375), (0, 0))
ORIGIN = (2, -3, 1)
BONES = ("A", "B", "Helper")
EPS = 2e-6


def _world(point):
    return [v + t for v, t in zip(point, ORIGIN, strict=True)]


def _shape(i, amount):
    x, y, z = BASE[i]
    return (x + amount, y, z + amount) if i in (1, 4) else BASE[i]


def _expected(i, pose, amount):
    x, y, z = _shape(i, amount)
    a, b = WEIGHTS[i]
    if not pose or a + b == 0:
        return _world((x, y, z))
    # A 绕原点旋转 90°，B 平移 (0, 1, 2)。第 4 点权重和仅为 0.5。
    return _world(((b * x - a * y) / (a + b), (a * x + b * (y + 1)) / (a + b), z + 2 * b / (a + b)))


def _protected(check, skin, peer, ids):
    mesh = skin.data
    keys = mesh.shape_keys
    check((skin.session_uid, peer.session_uid, mesh.session_uid, keys.session_uid) == ids
          and mesh == peer.data and mesh.users == 2 and not peer.modifiers and keys.user == mesh,
          "shared skin identity")
    basis, offset = keys.key_blocks
    check(keys.use_relative and basis.name == "Basis" and offset.name == "Offset" and offset.relative_key == basis
          and tuple(tuple(v.co) for v in mesh.vertices) == BASE
          and tuple(tuple(v.co) for v in basis.data) == BASE
          and all(tuple(v.co) == _shape(i, 1) for i, v in enumerate(offset.data)), "shape data changed")
    check([(g.name, g.lock_weight) for g in skin.vertex_groups] == [("A", True), ("B", False), ("Helper", False)],
          "group order or lock changed")
    for i, vertex in enumerate(mesh.vertices):
        expected = {j: w for j, w in enumerate(WEIGHTS[i]) if w}
        if i == 5:
            expected[2] = 1
        check({g.group: g.weight for g in vertex.groups} == expected, ("weights changed", i))


def _points(check, obj, graph):
    evaluated = obj.evaluated_get(graph)
    check(evaluated.is_evaluated and evaluated.original == obj, "evaluated mesh identity")
    return [list(evaluated.matrix_world @ v.co) for v in evaluated.data.vertices]


def _sample(bt, bpy, check, success, rig, skin, peer, ids, pose, amount):
    a, b, helper = (rig.pose.bones[name] for name in BONES)
    a.rotation_euler.z = pi / 2 if pose else 0
    b.location = (0, 1, 2) if pose else (0, 0, 0)
    helper.location.x = 10 if pose else 0
    skin.data.shape_keys.key_blocks["Offset"].value = amount
    bpy.context.view_layer.update()
    page = success(bt.pose_bones(uid=rig.session_uid, space="WORLD", fields=["name", "head", "tail"]))
    bones = {row["name"]: row for row in page["items"]}
    heads = [(0, 0, 0), (2, 1, 2), (14, 0, 0)] if pose else [(0, 0, 0), (2, 0, 0), (4, 0, 0)]
    tails = [(-2, 0, 0), (2, 3, 2), (14, 2, 0)] if pose else [(0, 2, 0), (2, 2, 0), (4, 2, 0)]
    for name, head, tail in zip(BONES, heads, tails, strict=True):
        check(dist(bones[name]["head"], _world(head)) <= EPS
              and dist(bones[name]["tail"], _world(tail)) <= EPS, bones[name])
    report = success(bt.weights(uid=skin.session_uid, limit=10))
    check(report["unbound"]["indices"] == [5] and report["sum_anomalies"]["indices"] == [4]
          and not report["over_limit"]["count"], report)
    _protected(check, skin, peer, ids)
    graph = bpy.context.evaluated_depsgraph_get()
    points, control = _points(check, skin, graph), _points(check, peer, graph)
    expected = [_expected(i, pose, amount) for i in range(len(BASE))]
    error = max(dist(p, q) for p, q in zip(points, expected, strict=True))
    check(error <= EPS and points[5] == _world(BASE[5]), (points, expected, error))
    # 共享网格上的形态键同时影响两对象，只有目标有骨架修改器。
    check(control == [_world(_shape(i, amount)) for i in range(len(BASE))], control)
    return dict(vertices=points, peer=control, max_error=error)


def exercise(bt, bpy, check, success):
    from blender_phase_one import snapshot

    c, d = bpy.context, bpy.data
    view = c.view_layer
    check(bpy.app.background and c.mode == "OBJECT" and d.is_saved and view.objects.active,
          "expected saved factory baseline")
    before = snapshot()
    armatures = {a.session_uid for a in d.armatures}
    shape_keys = {k.session_uid for k in d.shape_keys}

    def create(name, data):
        obj = d.objects.new(name, data)
        c.scene.collection.objects.link(obj)
        obj.location = ORIGIN
        view.update()
        return obj

    def switch(mode):
        check(c.active_object.session_uid == uid and c.selected_objects == [c.active_object]
              and bpy.ops.object.mode_set.poll(), "mode poll")
        check(bpy.ops.object.mode_set(mode=mode) == {"FINISHED"}, "mode switch")
        view.update()
        check(c.active_object.session_uid == uid and c.active_object.mode == mode, "armature identity")

    def remove(obj, expected):
        check(c.mode == "OBJECT" and obj.session_uid == expected and obj.users == 1
              and list(obj.users_collection) == [c.scene.collection], "object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)

    rig = create("BT_BlendRig", d.armatures.new("BT_BlendBones"))
    uid, aid = rig.session_uid, rig.data.session_uid
    for item in list(c.selected_objects):
        item.select_set(False)
    rig.select_set(True)
    view.objects.active = rig
    switch("EDIT")
    try:
        for i, name in enumerate(BONES):
            bone = c.active_object.data.edit_bones.new(name)
            bone.head, bone.tail, bone.roll = (2 * i, 0, 0), (2 * i, 2, 0), 0
            bone.use_deform = name != "Helper"
    finally:
        switch("OBJECT")
    rig = c.active_object
    check(rig.data.session_uid == aid and aid not in armatures, "unexpected rig")
    rig.pose.bones["A"].rotation_mode = "XYZ"
    mesh = d.meshes.new("BT_BlendMesh")
    mesh.from_pydata(BASE, [], [(0, 1, 4, 3), (1, 2, 5, 4)])
    mesh.update()
    skin = create("BT_BlendSkin", mesh)
    for j, name in enumerate(("A", "B")):
        group = skin.vertex_groups.new(name=name)
        for i, weights in enumerate(WEIGHTS):
            if weights[j]:
                group.add([i], weights[j], "REPLACE")
        group.lock_weight = name == "A"
    skin.vertex_groups.new(name="Helper").add([5], 1, "REPLACE")
    basis = skin.shape_key_add(name="Basis", from_mix=False)
    offset = skin.shape_key_add(name="Offset", from_mix=False)
    offset.relative_key = basis
    for i in (1, 4):
        offset.data[i].co = _shape(i, 1)
    mod = skin.modifiers.new("BT_Blend", "ARMATURE")
    mod.object = rig
    mod.use_vertex_groups = True
    mod.use_bone_envelopes = mod.use_deform_preserve_volume = False
    peer = create("BT_BlendPeer", mesh)
    ids = skin.session_uid, peer.session_uid, mesh.session_uid, mesh.shape_keys.session_uid
    check(ids[3] not in shape_keys, "unexpected key owner")
    try:
        _protected(check, skin, peer, ids)
        row, = success(bt.weights(uid=ids[0], issue="SUM", fields=["index", "preview"]))["items"]
        preview = row["preview"]
        check(row["index"] == 4 and preview["status"] == "READY"
              and preview["changes"] == [dict(index=1, name="B", before=0.375, after=0.875)], row)
        _protected(check, skin, peer, ids)
        steps = [(False, 0), (False, 0.5), (False, 0), (True, 0), (True, 0.5), (True, 0), (False, 0)]
        samples = [_sample(bt, bpy, check, success, rig, skin, peer, ids, pose, amount)
                   for pose, amount in steps]
        check(samples[0] == samples[2] == samples[-1] and samples[3] == samples[5],
              "shape or pose restoration")
    finally:
        _protected(check, skin, peer, ids)
        remove(peer, ids[1])
        remove(skin, ids[0])
        check(not mesh.users and not d.user_map(subset=[mesh])[mesh], "mesh cleanup conflict")
        d.meshes.remove(mesh, do_unlink=False)
        arm = rig.data
        check(arm.session_uid == aid and arm.users == 1, "armature ownership")
        remove(rig, uid)
        check(not arm.users and not d.user_map(subset=[arm])[arm], "armature cleanup conflict")
        d.armatures.remove(arm, do_unlink=False)
        selected = {r[0] for r in before["objects"] if r[1]}
        for obj in view.objects:
            if obj.session_uid in selected:
                obj.select_set(True)
            if obj.session_uid == before["context"][-1]:
                view.objects.active = obj
        view.update()
        check(snapshot() == before and {a.session_uid for a in d.armatures} == armatures
              and {k.session_uid for k in d.shape_keys} == shape_keys, "deformation sample restoration")
    return dict(baseline=samples[0], shape=samples[1], blend=samples[3], combined=samples[4],
                locked=True, preview=preview["changes"], unbound_unchanged=True, restored=True)
