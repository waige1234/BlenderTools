"""双叶骨的轴向与窄峰对照。宿主写入限于本次工厂后台样例。"""

from contextlib import contextmanager
from math import cos, dist, isclose, radians, sin


CASES = ("COMBINED", "TILTED")
_PULSES = ((6.125, -.25, .1875), (16.125, .375, .75))
# 初始骨向量及其绕世界 X 倾转的 (cos, sin)。两种样例只差两根叶骨的静止朝向。
_REST = {"Tip": (0., 1.625, 0.), "Side": (.5, .375, 0.)}
_TILT = {"Tip": (12/13, 5/13), "Side": (.6, -.8)}
_OFFSET = (.75, -.125, .125)
_JOINT = (.75, .875, .125)
_PEAK = (.875, -.4375, .21875)
_EPS = 2e-5


def _check(condition, message):
    if not condition:
        raise AssertionError(message)


def _tilt(case, name, xyz, inverse=False):
    if case == "COMBINED" or name == "Root":
        return xyz
    c, s = _TILT[name]
    if inverse:
        s = -s
    x, y, z = xyz
    return x, c*y-s*z, s*y+c*z


def _rotate(case, name, vector, angle):
    # 初始骨架叶骨的局部 Z 都是世界 Z。倾转后按 R_x R_z R_x^-1 计算。
    x, y, z = _tilt(case, name, vector, True)
    c, s = cos(angle), sin(angle)
    return _tilt(case, name, (c*x-s*y, s*x+c*y, z))


def _pulse(curve, frame, value):
    """夹在两个既有四分之一帧读数之间，插值前先保留两端。"""
    endpoints = [(t, curve.evaluate(t)) for t in (frame-.125, frame+.125)]
    times = {key.co.x for key in curve.keyframe_points}
    _check(frame not in times, "unexpected pulse key")
    for t, v in endpoints + [(frame, value)]:
        if t not in times:
            curve.keyframe_points.insert(t, v).interpolation = "LINEAR"
    curve.update()
    _check(all(abs(curve.evaluate(t)-v) < 1e-6 for t, v in endpoints), "pulse changed boundaries")


@contextmanager
def _edit(bpy, rig):
    from BlenderTools._leaf_conform import _find, _identity, _owner, _selection, _uid

    c = bpy.context
    _check(bpy.app.background and not bpy.data.filepath and not bpy.data.is_saved and c.mode == "OBJECT",
           "expected unsaved background")
    layer = c.view_layer
    _owner(bpy, rig.data, rig)
    active, selected = _uid(layer.objects.active), _selection(layer)
    obj, data = _identity(rig), _identity(rig.data)
    switch = bpy.ops.object.mode_set
    try:
        for other in layer.objects:
            if _uid(other) in selected and other != rig:
                other.select_set(False, view_layer=layer)
        rig.select_set(True, view_layer=layer)
        layer.objects.active = rig
        _check(_selection(layer) == {obj[0]} and switch.poll() and switch(mode="EDIT") == {"FINISHED"},
               "edit mode unavailable")
        _check(_identity(layer.objects.active) == obj and _identity(layer.objects.active.data) == data,
               "armature changed on entry")
        yield layer.objects.active.data.edit_bones
    finally:
        _check(c.view_layer == layer, "layer changed during edit")
        if c.mode == "EDIT_ARMATURE":
            _check(_identity(layer.objects.active) == obj and _identity(layer.objects.active.data) == data,
                   "armature changed during edit")
            _check(switch.poll() and switch(mode="OBJECT") == {"FINISHED"}, "cannot leave edit mode")
        current = _selection(layer)
        objects = {_uid(x): x for x in layer.objects}
        _check(c.mode == "OBJECT" and _identity(_find(layer.objects, obj).data) == data and
               current <= selected | {obj[0]} and _uid(layer.objects.active) in (active, obj[0]) and
               selected <= objects.keys() and (active is None or active in objects), "edit context changed")
        for uid in current ^ selected:
            objects[uid].select_set(uid in selected, view_layer=layer)
        layer.objects.active = objects.get(active)
        layer.update()
        _check(_selection(layer) == selected and _uid(layer.objects.active) == active, "selection recovery")


def setup(source, case):
    """保持原角色的每个四分之一帧读数，另在两段中加入一个八分之一帧窄峰。"""
    import bpy
    from mathutils import Vector
    import blender_clip_variants as variants

    _check(case in CASES, "unknown interval case")
    rig, mesh = variants.setup(source, "COMBINED")
    if case == "TILTED":
        ids = rig.session_uid, mesh.session_uid
        with _edit(bpy, rig) as bones:
            for name, axis in _REST.items():
                bone = bones[name]
                bone.tail = bone.head + Vector(_tilt(case, name, axis))
                bone.align_roll(Vector(_tilt(case, name, (0., 0., 1.))))
        rig = bpy.context.active_object
        mesh, = [o for o in bpy.context.selected_objects if o.type == "MESH"]
        _check((rig.session_uid, mesh.session_uid) == ids and mesh.parent == rig, "source identity")
    ad = rig.animation_data
    shape = mesh.data.shape_keys.animation_data.action
    morph, = shape.layers[0].strips[0].channelbags[0].fcurves
    for i, action in enumerate((ad.action, ad.nla_tracks[0].strips[0].action)):
        frame, factor, value = _PULSES[i]
        paths = {rig.pose.bones["Root"].path_from_id("location"), rig.pose.bones["Tip"].path_from_id("rotation_euler")}
        curves = [c for c in action.layers[0].strips[0].channelbags[0].fcurves if c.data_path in paths]
        _check(len(curves) == 4, "pulse channels")
        for curve in curves:
            _pulse(curve, frame-10*i, factor*curve.evaluate(5)/(1 if i == 0 else -.5))
        _pulse(morph, frame, value)
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(1)
    return rig, mesh


def _linear(frame, points):
    for (a, x), (b, y) in zip(points, points[1:]):
        if a <= frame <= b:
            return x + (y-x)*(frame-a)/(b-a)
    raise AssertionError(("outside curve", frame))


def _motion(t):
    shape = _linear(t, [(1, 0), (4, .6), (4.25, .9375), (5, .8), (6, 1), (6.125, .1875),
                        (6.25, .9375), (10, 0), (14, .5), (14.75, .875), (15, .4),
                        (16, .3), (16.125, .75), (16.25, .275), (19, 0)])
    if t <= 9:
        factor = _linear(t, [(1, 0), (4, .75), (4.25, 1.25), (5, 1), (6, .75), (6.125, -.25),
                             (6.25, .6875), (9, 0)])
    elif t >= 11:
        factor = _linear(t, [(11, 0), (14, -.375), (14.75, -.875), (15, -.5), (16, -.375),
                             (16.125, .375), (16.25, -.34375), (19, 0)])
    else:
        factor = 0.
    ramp = max(0, 1-abs(t-(5 if t <= 9 else 15))/4)
    return factor, shape, dict(Root=0., Tip=radians(60*factor), Side=radians((-45 if t <= 9 else 30)*ramp))


def validate_source(case, snapshot, *, ticks=32, motion=_motion, rotate=_rotate, sample_times=None, chain=False):
    """在普通 Python 中从已知曲线、骨轴和权重独立计算源端世界骨尾及六点蒙皮。"""
    _check(case in CASES and snapshot["fps"] == 30 and abs(snapshot["fps_base"]-1.001) < 1e-7
           and abs(snapshot["scale"]-.01) < 1e-8 and snapshot["bound"], "source units / rate / binding")
    rows = snapshot["samples"]
    if sample_times is None:
        _check(type(ticks) is int and ticks in (32, 256), "source rate")
        sample_times = [1+i/ticks for i in range(18*ticks+1)]
    _check(len(sample_times) >= 2 and all(a < b for a, b in zip(sample_times, sample_times[1:]))
           and [row["frame"] for row in rows] == sample_times, "source time grid")
    rest = {b["name"]: b for b in snapshot["bones"]}
    _check(len(snapshot["bones"]) == 3 and set(rest) == {"Root", "Tip", "Side"} and
           rest["Root"]["parent"] is None and dist(rest["Root"]["head"], _OFFSET) < _EPS and
           dist(rest["Root"]["tail"], _JOINT) < _EPS, "rest root")
    axes = {n: _tilt(case, n, v) for n, v in _REST.items()}
    if chain:
        axes["Tip"] = _tilt(case, "Tip", (0., 1.25, 0.))
    for name, axis in axes.items():
        bone = rest[name]
        child = chain and name == "Side"
        pivot = rest["Tip"]["tail"] if child else _JOINT
        _check(bone["parent"] == ("Tip" if child else "Root") and dist(bone["head"], pivot) < _EPS and
               dist(bone["tail"], [a+b for a, b in zip(axis, pivot)]) < _EPS, ("rest axis", name))
    weights = snapshot["weights"]
    _check(len(weights) == 6, "vertex count")
    for i, (w, total, side) in enumerate(zip(weights, (0., 0., .25, .625, 1., 1.),
                                            (0., 0., 0., .5, 0., .25), strict=True)):
        _check(w.keys() <= rest.keys() and abs(sum(w.values())-1) < _EPS and abs(w.get("Side", 0.)-side) < _EPS
               and abs(w.get("Tip", 0.)+side-total) < _EPS, ("weights", i))
    for row in rows:
        t, pose = row["frame"], row["pose"]
        factor, shape, angles = motion(t)
        root = [x+y*factor for x, y in zip(_OFFSET, _PEAK)]
        joint = [root[0], root[1]+1, root[2]]
        _check(abs(row["shape"]-shape) < _EPS and pose.keys() == rest.keys() and
               dist(pose["Root"]["head"], root) < _EPS and dist(pose["Root"]["tail"], joint) < _EPS,
               ("source motion", t))
        for name, axis in axes.items():
            delta = rotate(case, name, axis, angles[name])
            pivot = joint
            if chain and name == "Side":
                pivot = [x+y for x, y in zip(joint, rotate(case, "Tip", axes["Tip"], angles["Tip"]))]
                delta = rotate(case, "Tip", delta, angles["Tip"])
            _check(dist(pose[name]["head"], pivot) < _EPS and
                   dist(pose[name]["tail"], [a+b for a, b in zip(pivot, delta)]) < _EPS, ("endpoint", name, t))
        for i, (p, q, w, actual) in enumerate(zip(snapshot["vertices"], snapshot["morph"], weights,
                                                 row["vertices"], strict=True)):
            local = [x+shape*(y-x)-z for x, y, z in zip(p, q, _JOINT, strict=True)]
            expected = joint
            for name, weight in w.items():
                if chain and name == "Side":
                    axis = axes["Tip"]
                    delta = rotate(case, name, [x-y for x, y in zip(local, axis)], angles[name])
                    delta = rotate(case, "Tip", [x+y for x, y in zip(axis, delta)], angles["Tip"])
                else:
                    delta = rotate(case, name, local, angles[name])
                expected = [a+weight*b for a, b in zip(expected, delta, strict=True)]
            _check(dist(actual, expected) < _EPS, ("source skin", i, t, actual, expected))


def _length(rig, scale):
    tip = rig.data.bones["Tip"]
    return (rig.matrix_world.to_3x3() @ (tip.tail_local-tip.head_local)).length*scale


def probe_axis(rig, request, plan):
    """只在本次导入骨架的数据副本上等长转动 Tip，检查沿骨轴不可达的真实接收现场。"""
    import bpy
    import BlenderTools as bt
    from mathutils import Quaternion
    from BlenderTools._leaf_conform import _find, _identity, _owner, _rest
    from blender_phase_one import success

    c = bpy.context
    _check(bpy.app.background and not bpy.data.filepath and not bpy.data.is_saved and c.mode == "OBJECT"
           and request["rig_uid"] == rig.session_uid, "unexpected axis probe host")
    layer, scene = c.view_layer, c.scene
    _owner(bpy, rig.data, rig)
    objects, data = layer.objects, bpy.data.armatures
    ref, original = _identity(rig), _identity(rig.data)
    state, count = _rest(rig.data), len(data)
    when = scene.frame_current, scene.frame_subframe
    args = dict(request, timeout=60)
    _check(success(bt.plan_clip_conform(**args)) == plan, "stale probe plan")
    scale = scene.unit_settings.scale_length
    before = _length(rig, scale)
    turn = radians(15)
    duplicate = rig.data.copy()
    copy_id = _identity(duplicate)
    try:
        _owner(bpy, duplicate, None)
        rig.data = duplicate
        layer.update()
        with _edit(bpy, rig) as bones:
            tip = bones["Tip"]
            tip.tail = tip.head + Quaternion(tip.z_axis, turn) @ (tip.tail-tip.head)
        rig = _find(objects, ref)
        after = _length(rig, scale)
        _check(isclose(before, after, rel_tol=5e-6, abs_tol=1e-8), "probe changed imported length")
        changed = _rest(rig.data)
        reply = bt.plan_clip_conform(**args)
        _check(not reply["ok"] and reply["error"]["code"] == "CLIP_RIG", "tilted leaf accepted")
        details = reply["error"]["details"]
        target = request["handoff"]["meta"]["lengths"]["Tip"]
        _check(details["bone"] == "Tip" and abs(details["angle_rad"]-turn) < 2e-5 and
               details["projected_error_m"] > details["tolerance_m"] and
               abs(details["projected_error_m"]-2*target*sin(turn/2)) < 1e-7 and
               _rest(_find(data, copy_id)) == changed, ("probe direction", details))
    finally:
        _check(c.view_layer == layer and c.scene == scene and c.mode == "OBJECT" and
               (scene.frame_current, scene.frame_subframe) == when, "probe context changed")
        rig, saved, duplicate = _find(objects, ref), _find(data, original), _find(data, copy_id)
        _check(_rest(saved) == state and rig.data in (saved, duplicate), "original armature changed")
        if rig.data == duplicate:
            _owner(bpy, saved, None)
            _owner(bpy, duplicate, rig)
            rig.data = saved
            scene.frame_set(when[0], subframe=when[1])
            layer.update()
        _owner(bpy, _find(data, original), _find(objects, ref))
        _owner(bpy, _find(data, copy_id), None)
        data.remove(duplicate, do_unlink=False)
        _check(len(data) == count and not any(a.session_uid == copy_id[0] for a in data)
               and success(bt.plan_clip_conform(**args)) == plan, "probe recovery")
    return dict(restored=True, code="CLIP_RIG", details=details, before_length_m=before,
                after_length_m=after, rotation_rad=turn)
