"""文件交换后台样本。保留工厂对象作选区对照，按导入角色的实际骨名和索引读取。"""

import math

from blender_animation import add_curve
from blender_phase_one import check


FRAMES = (1, 4.5, 9)
PEAK = (0.875, -0.4375, 0.21875)
VERTICES = ((-0.25, 0.125, 0.0625), (0.375, 0.1875, 0.0625),
            (-0.125, 0.875, 0.0625), (0.3125, 1.125, 0.0625),
            (-0.4375, 1.75, 0.0625), (0.25, 1.9375, 0.0625))
FACES = ((0, 1, 3), (0, 3, 2), (2, 3, 4), (3, 5, 4))
UV = ((0, 0), (1, 0), (0, 0.5), (1, 0.5), (0, 1), (1, 1))
TIP_WEIGHTS = (0, 0, 0.25, 0.625, 1, 1)


def _skeleton(bpy):
    context = bpy.context
    rig = bpy.data.objects.new("BT_Rig", bpy.data.armatures.new("BT_Rest"))
    context.scene.collection.objects.link(rig)
    uid = rig.session_uid
    for other in list(context.selected_objects):
        other.select_set(False)
    rig.select_set(True)
    context.view_layer.objects.active = rig
    context.view_layer.update()
    switch = bpy.ops.object.mode_set
    check(switch.poll() and switch(mode="EDIT") == {"FINISHED"}, "enter armature edit mode")
    bones = context.active_object.data.edit_bones
    root = bones.new("Root")
    root.head, root.tail = (0, 0, 0), (0, 1, 0)
    tip = bones.new("Tip")
    tip.head, tip.tail = root.tail, (0, 2, 0)
    tip.parent, tip.use_connect = root, True
    root.roll = tip.roll = 0
    check(switch.poll() and switch(mode="OBJECT") == {"FINISHED"}, "leave armature edit mode")
    rig = context.active_object
    check(rig.session_uid == uid and len(rig.data.bones) == 2, "unexpected armature")
    for bone in rig.pose.bones:
        bone.rotation_mode = "XYZ"
    return rig


def _skin(bpy, rig):
    data = bpy.data.meshes.new("BT_Triangles")
    data.from_pydata(VERTICES, [], FACES)
    layer = data.uv_layers.new(name="UVMap")
    for loop, corner in zip(data.loops, layer.uv, strict=True):
        corner.vector = UV[loop.vertex_index]
    for face in data.polygons:
        face.use_smooth = True
    data.update()
    obj = bpy.data.objects.new("BT_Skin", data)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = rig
    for name in ("Root", "Tip"):
        group = obj.vertex_groups.new(name=name)
        for index, tip in enumerate(TIP_WEIGHTS):
            weight = tip if name == "Tip" else 1-tip
            if weight:
                group.add([index], weight, "REPLACE")
    modifier = obj.modifiers.new("BT_Deform", "ARMATURE")
    modifier.object = rig
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = modifier.use_deform_preserve_volume = False
    return obj


def _animate(bpy, rig):
    act = bpy.data.actions.new("BT_RoundTrip")
    slot = act.slots.new(id_type="OBJECT", name=rig.name)
    bag = act.layers.new(name="Motion").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
    for name, prop, index, peak in [("Root", "location", i, x) for i, x in enumerate(PEAK)] + [
            ("Tip", "rotation_euler", 2, math.pi/3)]:
        path = rig.pose.bones[name].path_from_id(prop)
        rows = [(f, v, "LINEAR") for f, v in zip(FRAMES, (0, peak, 0), strict=True)]
        add_curve(bag, path, index, rows, "CONSTANT")
    binding = rig.animation_data_create()
    binding.action = act
    binding.action_slot = slot
    check(binding.action == act and binding.action_slot == slot, "exchange action slot")


def setup():
    """仅在新后台样本创建一对角色对象，现有对象留在场景且不选中。"""
    import bpy

    c = bpy.context
    check(bpy.app.background and c.mode == "OBJECT" and not bpy.data.armatures
          and not bpy.data.actions and bpy.data.objects.get("Cube"), "fresh factory sample required")
    controls = {obj.session_uid for obj in c.scene.objects}
    scene = c.scene
    scene.unit_settings.system, scene.unit_settings.scale_length = "METRIC", 1
    scene.render.fps, scene.render.fps_base = 24, 1
    scene.frame_start, scene.frame_end = FRAMES[0], FRAMES[-1]
    rig = _skeleton(bpy)
    mesh = _skin(bpy, rig)
    _animate(bpy, rig)
    c.view_layer.update()
    mesh.select_set(True)
    scene.frame_set(FRAMES[0])
    check(c.active_object == rig and set(c.selected_objects) == {rig, mesh}, "exchange selection")
    check({o.session_uid for o in scene.objects} == controls | {rig.session_uid, mesh.session_uid},
          "factory controls changed")
    return rig, mesh


def _chain(rig, mesh):
    # 优先识别原骨名。若格式改名或增加了外围骨，只接受唯一可辨认的父子对。
    bones = rig.data.bones
    groups = {group.name for group in mesh.vertex_groups}
    pairs = [(bone.parent, bone) for bone in bones if bone.parent]
    for match in (lambda a, b: a.name == "Root" and b.name == "Tip",
                  lambda a, b: {a.name, b.name} <= groups,
                  lambda a, b: a.name == "Root" or b.name == "Tip"):
        candidates = [(a, b) for a, b in pairs if match(a, b)]
        if len(candidates) == 1:
            return candidates[0]
    check(len(pairs) == 1, ("ambiguous exchange skeleton", [b.name for b in bones]))
    return pairs[0]


def _points(obj):
    world = obj.matrix_world
    return [list(world @ v.co) for v in obj.data.vertices]


def _rest(scene, rig, mesh, root, tip):
    data = mesh.data
    bones = [root, tip] + [b for b in rig.data.bones if b not in (root, tip)]
    uv = data.uv_layers.active
    groups = [g.name for g in mesh.vertex_groups]
    binding = rig.animation_data
    action = binding.action if binding else None
    slot = binding.action_slot if binding else None
    return dict(
        rig=rig.name, mesh=mesh.name, vertices=_points(mesh), faces=[list(p.vertices) for p in data.polygons],
        uv_layers=[layer.name for layer in data.uv_layers],
        uv=[[list(uv.uv[i].vector) for i in p.loop_indices] for p in data.polygons] if uv else [],
        groups=groups, weights=[{groups[e.group]: e.weight for e in v.groups} for v in data.vertices],
        bones=[dict(name=b.name, parent=b.parent.name if b.parent else None,
                    head=list(rig.matrix_world @ b.head_local), tail=list(rig.matrix_world @ b.tail_local))
               for b in bones],
        modifiers=[m.type for m in mesh.modifiers],
        bound=any(m.type == "ARMATURE" and m.object == rig and m.show_viewport and m.use_vertex_groups
                  for m in mesh.modifiers),
        action=action.name if action else None, slot=slot.identifier if slot else None,
        fps=scene.render.fps, fps_base=scene.render.fps_base,
        units=scene.unit_settings.system, scale=scene.unit_settings.scale_length,
        start=scene.frame_start, end=scene.frame_end, samples=[])


def read(rig, mesh, times, *, morph=False, all_bones=False, precision=False):
    """在帧 1 获取原始数据，再读各指定时刻的最终世界姿势和蒙皮，最后恢复起始时间。"""
    import bpy

    c = bpy.context
    check(bpy.app.background and c.mode == "OBJECT" and rig.type == "ARMATURE" and mesh.type == "MESH",
          "expected a background exchange rig and mesh")
    scene = c.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    try:
        scene.frame_set(1)
        root, tip = _chain(rig, mesh)
        snapshot = _rest(scene, rig, mesh, root, tip)
        keys = mesh.data.shape_keys
        if morph:
            snapshot["morph"] = ([list(mesh.matrix_world @ p.co) for p in keys.key_blocks[1].data]
                                 if keys and len(keys.key_blocks) == 2 else None)
        a, b = root.name, tip.name
        for f in times:
            scene.frame_set(math.floor(f), subframe=f-math.floor(f))
            graph = c.evaluated_depsgraph_get()
            owner, skin = rig.evaluated_get(graph), mesh.evaluated_get(graph)
            check(owner.original == rig and skin.original == mesh, "unexpected evaluated pair")
            world, pose = owner.matrix_world, owner.pose.bones
            snapshot["samples"].append(dict(frame=f, root=list(world @ pose[a].head),
                                            head=list(world @ pose[b].head), tail=list(world @ pose[b].tail),
                                            vertices=_points(skin)))
            if all_bones:
                snapshot["samples"][-1]["pose"] = {
                    p.name: dict(head=list(world @ p.head), tail=list(world @ p.tail)) for p in pose}
                if precision:
                    # 先消去世界静止旋转。直接比较局部四元数会把导入后的静止轴重建算进运动。
                    row = snapshot["samples"][-1]
                    row["evaluated_frame"] = scene.frame_current_final
                    for p in pose:
                        rest = (world @ p.bone.matrix_local).to_quaternion()
                        current = (world @ p.matrix).to_quaternion()
                        row["pose"][p.name]["rotation"] = list((current @ rest.inverted()).normalized())
                    row["pose"]["Tip"]["local"] = list(pose["Tip"].matrix_basis.to_quaternion().normalized())
            if morph:
                snapshot["samples"][-1]["shape"] = (
                    keys.key_blocks[1].value if snapshot["morph"] is not None else None)
        return snapshot
    finally:
        scene.frame_set(frame, subframe=subframe)
