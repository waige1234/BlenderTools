"""后台双支撑测试。等长两段绕 Z 轴转动，静止方向均为 +Y，左右弯曲方向相反。"""

import math

import blender_animation as animation
import blender_retarget_transfer as transfer
import blender_rig as fixture
from adaptive_multi import _signature
from blender_phase_one import check


FRAMES = (1, 3, 5, 7, 9)
ROOT_X = (0, 1, 0, -1, 0)
SIDES = (("Upper.L", "Lower.L", 1), ("Upper.R", "Lower.R", -1))
BONES = ("Root", *(name for a, b, _ in SIDES for name in (a, b)))


def _rig(bpy, name, length, extra=False):
    obj = fixture.link(name, bpy.data.armatures.new(name + "_Rest"))
    uid = obj.session_uid
    fixture.select(obj)
    edit = fixture.switch(uid, "OBJECT", "EDIT").data.edit_bones
    root = edit.new("Root")
    root.head, root.tail = (0, 0, 0), (0, length, 0)
    root.use_deform = False
    for upper, lower, sign in SIDES:
        x = sign*length/4
        a, b = edit.new(upper), edit.new(lower)
        a.parent, a.use_connect = root, False
        a.head, a.tail = (x, length, 0), (x, 2*length, 0)
        b.head, b.tail = a.tail, (x, 3*length, 0)
        b.parent, b.use_connect = a, True
        a.roll = b.roll = 0
    if extra:
        helper = edit.new("Follower")
        helper.parent = edit["Lower.L"]
        helper.head, helper.tail = (0, 3*length, 0), (0, 4*length, 0)
    fixture.switch(uid, "EDIT", "OBJECT")
    return uid


def _keys(x):
    # 在目标骨架空间生成原键。用等腰三角形底边中垂线平分顶角，独立于被测求解器。
    # 目标各段长 1.5，骨尾相对上段原始头部偏移 (±0.5625, 2.25)。
    result = []
    for _, _, sign in SIDES:
        dx, dy = sign*0.5625-x, 2.25
        middle = math.atan2(-dx, dy)
        half = sign*math.acos(math.hypot(dx, dy)/3)
        result.extend((middle-half, 2*half))
    return result


def _action(bpy, obj, target):
    action = bpy.data.actions.new(obj.name + "_Motion")
    for label in (("Destination", "Control") if target else ("Source",)):
        action.slots.new(id_type="OBJECT", name=label)
    strip = action.layers.new(name="Pose").strips.new(type="KEYFRAME")
    for index, slot in enumerate(action.slots):
        bag = strip.channelbags.new(slot=slot)
        for j, name in enumerate(BONES):
            bone = obj.pose.bones[name]
            path = bone.path_from_id("rotation_euler" if j else "location")
            if index:
                # 异槽也有相同路径的动画，不能只按路径匹配曲线。
                rows = [(1, 0, "LINEAR"), (9, (j+1)/10, "LINEAR")]
            else:
                rows = [(frame, _keys(x)[j-1] if j else x if target else x/1.5, "LINEAR")
                        for frame, x in zip(FRAMES, ROOT_X, strict=True)]
            animation.add_curve(bag, path, 2 if j else 0, rows, "CONSTANT")
        if not index:
            for curve in bag.fcurves:
                key = curve.keyframe_points[2]
                key.type = "EXTREME"
                key.select_control_point = False
                key.handle_left_type = key.handle_right_type = "FREE"
                key.handle_left = (4.8, key.co.y+0.03)
                key.handle_right = (5.2, key.co.y-0.04)
                curve.update()
    transfer.bind(obj, action, 0)
    return action


def setup(extra=False):
    import bpy

    check(bpy.app.background and bpy.context.mode == "OBJECT" and not bpy.data.armatures
          and not bpy.data.actions, "fresh background sample required")
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.001
    ids = (_rig(bpy, "BT_Source", 1), _rig(bpy, "BT_Target", 1.5, extra))
    by_id = {o.session_uid: o for o in bpy.context.view_layer.objects}
    source, target = (by_id[uid] for uid in ids)
    same, other = (fixture.link(name, target.data) for name in ("BT_SameSlot", "BT_OtherSlot"))
    rigs = (source, target, same, other)
    for i, obj in enumerate(rigs):
        obj.location = transfer.ORIGINS[i]
        if i:
            obj.rotation_euler = (math.pi/6, 0, math.pi/2)
            obj.scale = (1.25,)*3
        for bone in obj.pose.bones:
            bone.rotation_mode = "XYZ"
    _action(bpy, source, False)
    action = _action(bpy, target, True)
    transfer.bind(same, action, 0)
    transfer.bind(other, action, 1)
    scene.frame_set(4, subframe=0.25)
    check(target.data.users == 3 and action.users == 3, "shared target data and action")
    return rigs


def arguments(rigs):
    source, target = rigs[:2]
    a, b = source.animation_data, target.animation_data
    return dict(source_uid=source.session_uid, target_uid=target.session_uid,
                source_action_uid=a.action.session_uid, source_slot_handle=a.action_slot.handle,
                target_action_uid=b.action.session_uid, target_slot_handle=b.action_slot.handle,
                root="Root", mapping=[dict(source=name, target=name) for name in BONES],
                supports=[dict(bone=lower, point="TAIL") for _, lower, _ in SIDES],
                scale_bone="Upper.L", start=FRAMES[0], end=FRAMES[-1])


def measure(rigs, times, angles=None):
    """每时刻依次保存源、目标、同槽和异槽的世界根头、左骨尾及右骨尾。"""
    import bpy

    scene = bpy.context.scene
    start, sub = scene.frame_current, scene.frame_subframe
    reading = {}
    try:
        for t in times:
            scene.frame_set(int(t), subframe=t-int(t))
            graph = bpy.context.evaluated_depsgraph_get()
            row = []
            for obj in rigs:
                owner = obj.evaluated_get(graph)
                pose, matrix = owner.pose.bones, owner.matrix_world
                if angles is not None and obj == rigs[1]:
                    angles[t] = tuple(pose[name].rotation_euler.z for name in BONES[1:])
                row.append((tuple(matrix @ pose["Root"].head),
                            *(tuple(matrix @ pose[lower].tail) for _, lower, _ in SIDES)))
            reading[t] = tuple(row)
    finally:
        scene.frame_set(start, subframe=sub)
    return reading


def original(rigs):
    """原始动作与两个槽的值快照，不保留 RNA 或会话 UID。"""
    return tuple(_signature(transfer, o.animation_data.action) for o in rigs[:2])


def protected(rigs, original):
    """只允许在目标副本的四条局部 Z 旋转曲线内部追加线性键。"""
    source, target, same, other = rigs
    src, active, base, alternative = (o.animation_data.action for o in rigs)
    check(base == alternative and src != base and active not in (base, src)
          and (src.users, base.users, active.users) == (1, 2, 1)
          and source.data != target.data == same.data == other.data, "action copy or shared rig")
    check((_signature(transfer, src), _signature(transfer, base)) == original, "original actions changed")
    for obj, index in zip(rigs, (0, 0, 0, 1), strict=True):
        ad = obj.animation_data
        check(ad.action_slot == ad.action.slots[index], "unexpected slot change")
    slots, curves = _signature(transfer, active)
    check(slots == original[1][0], "slot layout changed")
    allowed = {(target.pose.bones[name].path_from_id("rotation_euler"), 2) for name in BONES[1:]}
    old_count = inserted = 0
    for before, after in zip(original[1][1], curves, strict=True):
        if before[2] == base.slots[1].handle:
            check(before == after, "other slot changed")
            continue
        old_count += len(before[-1])
        if before[3:5] not in allowed:
            check(before == after, "root channel changed")
            continue
        times = {key[0][0] for key in before[-1]}
        old = [row for row in after[-1] if row[0][0] in times]
        new = [row for row in after[-1] if row[0][0] not in times]
        check(before[:-1] == after[:-1] and old == before[-1], "channel settings, keys or handles changed")
        check(all(1 < row[0][0] < 9 and row[1] == "LINEAR" for row in new), "invalid local keys")
        inserted += len(new)
    check(inserted > 0, "no local correction keys")
    return old_count, inserted
