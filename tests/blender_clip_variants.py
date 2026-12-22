"""在第三批工厂角色上分别改变末骨、侧枝、根偏移、帧率和子帧峰值。"""

from math import cos, dist, floor, radians, sin


CASES = ("BASE", "LENGTH", "BRANCH", "OFFSET", "RATE", "PEAK", "COMBINED")
_LOCATION = (.625, -.375, .25)
_REST = (.125, .25, -.125)
_SIDE = (.5, .375, 0.)
_SIDE_WEIGHTS = {3: .5, 5: .25}
# 场景帧、骨架动作峰值相对首段原峰的倍数、形态键值。
_SPIKES = ((4.25, 1.25, .9375), (14.75, -.875, .875))


def rate(case):
    if case not in CASES:
        raise ValueError("未知片段交换样本")
    return (30, 1.001) if case in ("RATE", "COMBINED") else (24, 1.)


def _skeleton(bpy, rig, mesh, case):
    from blender_phase_one import check
    from mathutils import Vector

    switch = bpy.ops.object.mode_set
    ids = rig.session_uid, mesh.session_uid
    offset = case in ("OFFSET", "COMBINED")
    shift = Vector(_REST if offset else (0., 0., 0.))
    length = 1.625 if case in ("LENGTH", "COMBINED") else 1.
    check(switch.poll() and switch(mode="EDIT") == {"FINISHED"}, "enter armature edit")
    try:
        bones = bpy.context.active_object.data.edit_bones
        root, tip = bones["Root"], bones["Tip"]
        root.head, root.tail = shift, shift + Vector((0, 1, 0))
        tip.head, tip.tail = root.tail, root.tail + Vector((0, length, 0))
        if case in ("BRANCH", "COMBINED"):
            side = bones.new("Side")
            side.head, side.tail = root.tail, root.tail + Vector(_SIDE)
            side.parent, side.use_connect, side.roll = root, True, 0.
    finally:
        check(switch.poll() and switch(mode="OBJECT") == {"FINISHED"}, "leave armature edit")
    rig = bpy.context.active_object
    mesh, = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    check((rig.session_uid, mesh.session_uid) == ids and mesh.parent == rig, "role identity changed")
    if offset:
        rig.location = _LOCATION
    return rig, mesh


def _spike(curve, frame, value):
    # 先读两端的旧值，避免加峰后整数帧发生连带变化。
    left = floor(frame)
    endpoints = [(t, curve.evaluate(t)) for t in (left, left+1)]
    existing = {p.co.x for p in curve.keyframe_points}
    for t, v in endpoints + [(frame, value)]:
        if t not in existing:
            curve.keyframe_points.insert(t, v).interpolation = "LINEAR"
    curve.update()


def setup(path, case):
    """在独立后台场景创建两个骨架动作、同步形态键及共享时间轴。"""
    import bpy
    from blender_animation import add_curve
    from blender_dependencies import setup as base
    from exchange_fixture import TIP_WEIGHTS

    fps, fps_base = rate(case)
    rig, mesh, _ = base(path, .01)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = fps, fps_base
    if case in ("LENGTH", "BRANCH", "OFFSET", "COMBINED"):
        rig, mesh = _skeleton(bpy, rig, mesh, case)
    ad = rig.animation_data
    actions = (ad.action, ad.nla_tracks[0].strips[0].action)
    bags = [act.layers[0].strips[0].channelbags[0] for act in actions]
    if case in ("PEAK", "COMBINED"):
        shape = mesh.data.shape_keys.animation_data.action
        shape_curve, = shape.layers[0].strips[0].channelbags[0].fcurves
        for i, (frame, factor, value) in enumerate(_SPIKES):
            # 第二条带以动作第 1 帧对应场景第 11 帧，形态键始终按场景时间。
            for curve in bags[i].fcurves:
                original = curve.evaluate(5) / (1 if i == 0 else -.5)
                _spike(curve, frame-10*i, factor*original)
            _spike(shape_curve, frame, value)
    if case in ("BRANCH", "COMBINED"):
        side = rig.pose.bones["Side"]
        side.rotation_mode = "XYZ"
        group = mesh.vertex_groups.new(name="Side")
        for index, weight in _SIDE_WEIGHTS.items():
            mesh.vertex_groups["Tip"].add([index], TIP_WEIGHTS[index]-weight, "REPLACE")
            group.add([index], weight, "REPLACE")
        for bag, angle in zip(bags, (-45, 30), strict=True):
            add_curve(bag, side.path_from_id("rotation_euler"), 2,
                      [(1, 0, "LINEAR"), (5, radians(angle), "LINEAR"), (9, 0, "LINEAR")], "CONSTANT")
    bpy.context.view_layer.update()
    scene.frame_set(1)
    return rig, mesh


def _rotate(v, angle):
    c, s = cos(angle), sin(angle)
    x, y, z = v
    return (c*x-s*y, s*x+c*y, z)


def validate_source(case, snapshot):
    """检查两段的整数帧与子帧峰值。按线性混合独立计算六点的源端形变。"""
    from blender_phase_one import check
    from exchange_fixture import PEAK, TIP_WEIGHTS

    fps, base = rate(case)
    eps = 2e-5
    check(snapshot["fps"] == fps and abs(snapshot["fps_base"]-base) < 1e-7
          and abs(snapshot["scale"]-.01) < 1e-8 and snapshot["bound"], "source units / rate / binding")
    rows = snapshot["samples"]
    check([r["frame"] for r in rows] == [1+i/4 for i in range(73)], "source time grid")
    bones = {b["name"]: b for b in snapshot["bones"]}
    branch = case in ("BRANCH", "COMBINED")
    names = {"Root", "Tip", "Side"} if branch else {"Root", "Tip"}
    check(set(bones) == names and bones["Root"]["parent"] is None and
          all(bones[n]["parent"] == "Root" for n in names-{"Root"}), "source hierarchy")
    offset = (.75, -.125, .125) if case in ("OFFSET", "COMBINED") else (0., 0., 0.)
    length = 1.625 if case in ("LENGTH", "COMBINED") else 1.
    check(dist(bones["Root"]["head"], offset) < eps, "rest offset")
    for i, weights in enumerate(snapshot["weights"]):
        side = _SIDE_WEIGHTS.get(i, 0.) if branch else 0.
        check(abs(sum(weights.values())-1) < eps and abs(weights.get("Side", 0.)-side) < eps
              and abs(weights.get("Tip", 0.)+side-TIP_WEIGHTS[i]) < eps, ("source weights", i))
    spikes = {t: (f, v) for t, f, v in _SPIKES} if case in ("PEAK", "COMBINED") else {}
    for row in rows:
        t, pose = row["frame"], row["pose"]
        if t not in spikes and t != floor(t):
            continue
        first = t <= 9
        ramp = max(0, 1-abs(t-(5 if first else 15))/4)
        factor = ramp*(1 if first else -.5)
        shape = (t-1)/5 if t <= 6 else (10-t)/4 if t <= 10 else (t-10)/8 if t <= 14 else (19-t)/10
        factor, shape = spikes.get(t, (factor, shape))
        head = [x+y*factor for x, y in zip(offset, PEAK, strict=True)]
        joint = [head[0], head[1]+1, head[2]]
        angles = dict(Root=0., Tip=radians(60*factor), Side=radians((-45 if first else 30)*ramp))
        check(abs(row["shape"]-shape) < eps and dist(pose["Root"]["head"], head) < eps and
              dist(pose["Root"]["tail"], joint) < eps, ("source motion", t))
        for name in names-{"Root"}:
            axis = _SIDE if name == "Side" else (0., length, 0.)
            tail = [p+q for p, q in zip(joint, _rotate(axis, angles[name]), strict=True)]
            check(dist(pose[name]["head"], joint) < eps and dist(pose[name]["tail"], tail) < eps,
                  ("source endpoint", name, t))
        for i, (p, q, weights, actual) in enumerate(zip(snapshot["vertices"], snapshot["morph"],
                                                       snapshot["weights"], row["vertices"], strict=True)):
            local = [x+shape*(y-x)-z for x, y, z in zip(p, q, bones["Root"]["tail"], strict=True)]
            expected = joint.copy()
            for name, weight in weights.items():
                delta = _rotate(local, angles[name])
                expected = [a+weight*b for a, b in zip(expected, delta, strict=True)]
            check(dist(actual, expected) < eps, ("source skin", i, t, actual, expected))
