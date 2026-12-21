"""同一根骨带动两个支撑点。兼容与互斥样例均由调用方的独立工厂台架承载。"""

import math
from unittest.mock import patch


EPS = 2e-5
TIMES = tuple(1 + i/16 for i in range(129))


def _setup(bpy, fixture, animation, transfer, reference, check):
    import blender_support_edit as single

    with patch.multiple(single, create=True, bpy=bpy, transfer=transfer, reference=reference):
        ids = [o.session_uid for o in single.setup(1.5, 1)]

    def resolve(uid):
        return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)

    for i, uid in enumerate(ids[:2]):
        fixture.select(resolve(uid))
        bones = fixture.switch(uid, "OBJECT", "EDIT").data.edit_bones
        root, tip = reference.BONES[i]
        head, tail = tuple(bones[tip].head), tuple(bones[tip].tail)
        aux = bones.new(tip + "Aux")
        aux.parent, aux.use_connect = bones[root], False
        dx = 0.75 if i else 0.5
        aux.head, aux.tail = (head[0]+dx, *head[1:]), (tail[0]+dx, *tail[1:])
        aux.roll = 0
        fixture.switch(uid, "EDIT", "OBJECT")

    # 两端的模式切换结束后重取对象、姿势骨和曲线，目标数据还供两个对照使用。
    rigs = [resolve(uid) for uid in ids]
    for i, obj in enumerate(rigs):
        name = "TipAux" if i else "ChildAux"
        bone = obj.pose.bones[name]
        bone.rotation_mode = "XYZ"
        if i < 2:
            action = obj.animation_data.action
            bag = action.layers[0].strips[0].channelbags[0]
            rows = [(f, reference.inputs(3 if i else 0, f)[2], "LINEAR") for f in reference.FRAMES]
            animation.add_curve(bag, bone.path_from_id("rotation_euler"), 2, rows, "CONSTANT")
            action.update_tag()
    bpy.context.scene.frame_set(4, subframe=0.25)
    check(rigs[1].data == rigs[2].data == rigs[3].data, "shared armature")
    return rigs


def _sample(bpy, rigs, times):
    scene = bpy.context.scene
    reading = {}
    try:
        for frame in times:
            scene.frame_set(int(frame), subframe=frame-int(frame))
            graph = bpy.context.evaluated_depsgraph_get()
            positions = []
            for i, obj in enumerate(rigs):
                owner = obj.evaluated_get(graph)
                tip = "Tip" if i else "Child"
                positions.append(tuple(tuple(owner.matrix_world @ owner.pose.bones[name].tail)
                                       for name in (tip, tip + "Aux")))
            reading[frame] = positions
    finally:
        scene.frame_set(4, subframe=0.25)
    return reading


def _peaks(reading, times):
    return [max(math.dist(reading[1][1][i], reading[f][1][i]) for f in times) for i in range(2)]


def _signature(transfer, action):
    # 在第五批的原键、手柄及曲线设置之上，再核对关键帧选择和缓动参数。
    slots, curves = transfer.signature(action)
    actual = (c for layer in action.layers for strip in layer.strips
              for bag in strip.channelbags for c in bag.fcurves)
    for row, curve in zip(curves, actual, strict=True):
        for i, p in enumerate(curve.keyframe_points):
            row[-1][i] += (p.select_control_point, p.select_left_handle, p.select_right_handle,
                           p.amplitude, p.back, p.period)
    return slots, curves


def _protected(transfer, rigs, original, check):
    src, active, base, alternate = (o.animation_data.action for o in rigs)
    check(base == alternate and src.users == 1 and base.users == 2 and active.users == 1
          and active != src and active != base, "isolated target")
    check((_signature(transfer, src), _signature(transfer, base)) == original, "original actions")
    for obj, index in zip(rigs, (0, 0, 0, 1), strict=True):
        ad = obj.animation_data
        check(ad.action_slot == ad.action.slots[index], "unexpected slot change")
    slots, curves = _signature(transfer, active)
    check(slots == original[1][0], "slot layout")
    old_keys = inserted = 0
    for before, after in zip(original[1][1], curves, strict=True):
        if before[2] == base.slots[1].handle:
            check(before == after, "control slot changed")
            continue
        old_keys += len(before[-1])
        if not before[3].endswith(".location"):
            check(before == after, "support rotation changed")
            continue
        times = {row[0][0] for row in before[-1]}
        old = [row for row in after[-1] if row[0][0] in times]
        new = [row for row in after[-1] if row[0][0] not in times]
        check(before[:-1] == after[:-1] and before[-1] == old, "original root keys or handles changed")
        check(new and all(1 < row[0][0] < 9 and row[1] == "LINEAR" for row in new), "new root keys")
        inserted += len(new)
    check(old_keys == 68, "unexpected old key count")
    return old_keys, inserted


def exercise(bt, bpy, fixture, animation, transfer, reference, check, success, failure):
    check(bpy.app.background and bpy.context.mode == "OBJECT" and not bpy.data.actions
          and not bpy.data.armatures, "fresh background sample required")
    rigs = _setup(bpy, fixture, animation, transfer, reference, check)
    source, target = rigs[:2]
    args = dict(transfer.arguments(source, target), start=1, end=9, mode="PLANT",
                max_correction=10, tolerance=0.002)
    args["mapping"].append(dict(source="ChildAux", target="TipAux"))
    args["supports"].append(dict(bone="ChildAux", point="TAIL"))

    initial = transfer.state(rigs)
    original = tuple(_signature(transfer, o.animation_data.action) for o in rigs[:2])
    baseline = _sample(bpy, rigs, TIMES)
    for actual, expected in zip(baseline[1][1], ((2.5, 0, 1), (2.5, 0.75, 1)), strict=True):
        check(math.dist(actual, expected) < EPS, ("two distinct anchors", actual))
    before = _peaks(baseline, TIMES)
    check(min(before) > 0.006 and max(_peaks(baseline, reference.FRAMES)) < EPS, before)
    request = success(bt.plan_adaptive_support(**args))
    check(request["ready"] and request["status"] == "READY" and transfer.state(rigs) == initial, request)
    kept = success(bt.model(plan=request, keep=True))
    old_keys, inserted = _protected(transfer, rigs, original, check)
    corrected = _sample(bpy, rigs, TIMES)
    after = _peaks(corrected, TIMES)
    check(max(after) <= args["tolerance"], ("support drift", after))
    for f in TIMES:
        for i in (0, 2, 3):
            check(corrected[f][i] == baseline[f][i], ("source or shared control changed", f, i))
        if f in reference.FRAMES:
            check(corrected[f][1] == baseline[f][1], ("old support moved", f))
    restored = success(bt.restore_model(token=kept["recovery"]))
    check(restored["restored"] and restored["baseline"] == kept["before"]
          and _sample(bpy, rigs, TIMES) == baseline and transfer.state(rigs) == initial, "multi recovery")
    check(tuple(_signature(transfer, o.animation_data.action) for o in rigs[:2]) == original, "restored keys")

    # 仅让辅助骨在 4.5 帧多转一整圈。所有原键仍命中原处，键间两点需要相反的修正。
    action = target.animation_data.action
    path = target.pose.bones["TipAux"].path_from_id("rotation_euler")
    def spin_key():
        curves = action.layers[0].strips[0].channelbags[0].fcurves
        curve, = (c for c in curves if c.data_path == path and c.array_index == 2)
        key, = (p for p in curve.keyframe_points if p.co.x == 4.5)
        return key

    def spin(value):
        spin_key().co.y = value
        action.update_tag()
        bpy.context.scene.frame_set(4, subframe=0.25)

    angle = spin_key().co.y
    # 两点的需求相近但不相同。共同根平移应把两点的误差分摊，不能只跟随第一点。
    try:
        spin(angle + 0.0005)
        shifted = transfer.state(rigs)
        old = tuple(_signature(transfer, o.animation_data.action) for o in rigs[:2])
        planned = success(bt.plan_adaptive_support(**args))
        check(planned["ready"], planned)
        kept = success(bt.model(plan=planned, keep=True))
        _protected(transfer, rigs, old, check)
        sample = _sample(bpy, rigs, TIMES)
        split = [math.dist(p, q) for p, q in zip(sample[1][1], sample[4.25][1], strict=True)]
        check(min(split) > 0.0003 and abs(split[0]-split[1]) < EPS
              and max(_peaks(sample, TIMES)) < args["tolerance"], split)
        success(bt.restore_model(token=kept["recovery"]))
        check(transfer.state(rigs) == shifted, "joint correction not restored")
    finally:
        spin(angle)

    try:
        spin(angle + math.tau)
        conflict = transfer.state(rigs)
        measured = _sample(bpy, rigs, reference.FRAMES)
        key_peak = max(_peaks(measured, reference.FRAMES))
        check(key_peak < EPS, ("old key drift", key_peak))
        plan = success(bt.plan_adaptive_support(**args))
        check(plan["status"] == "BLOCKED" and not plan["ready"] and "MULTI_SUPPORT_CONFLICT" in plan["blockers"]
              and plan["conflict_total"] > 0 and plan["conflicts"], plan)
        row = plan["conflicts"][0]
        time, radius = row["frame"], row["radius"]
        check(4 < time < 5 and time != 4.5 and radius > args["tolerance"], row)
        # 任意共用平移均不能改变两点的相对位移，其变化量的一半就是最小可达最大残差。
        def separation(pair):
            return tuple(a-b for a, b in zip(*pair, strict=True))

        current = _sample(bpy, rigs, [time])[time][1]
        expected = math.dist(separation(current), separation(measured[1][1])) / 2
        check(abs(radius-expected) < EPS, (radius, expected))
        failure(bt.model(plan=plan, keep=True), "BLOCKED")
        check(transfer.state(rigs) == conflict, "blocked plan changed actions or bindings")
    finally:
        spin(angle)
    check(transfer.state(rigs) == initial and _signature(transfer, action) == original[1], "conflict fixture cleanup")
    return dict(measured=len(TIMES), before=before, after=after, inserted=inserted, old_keys=old_keys,
                protected=True, restored=True, conflict_total=plan["conflict_total"], conflict_frame=time,
                conflict_radius=radius, key_peak=key_peak, blocked=True, unchanged=True, split=split)
