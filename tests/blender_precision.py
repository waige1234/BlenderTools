"""倾斜双叶骨的单轴、多轴、线性与缓入缓出对照。写入仅限新建工厂后台样本。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import atan2, cos, dist, hypot, pi, sin
from pathlib import Path


CASES = ("CONTROL", "MULTI", "EASE", "BOTH")
_RATIOS = (.45, -.32)
_spec = spec_from_file_location("blender_interval_axes", Path(__file__).with_name("blender_interval_axes.py"))
_axes = module_from_spec(_spec)
_spec.loader.exec_module(_axes)
_check = _axes._check


def _ease(curve, start):
    """只改变一个八分之一帧区间的内部路径，原时刻和值都保留。"""
    before = [(p.co.x, p.co.y) for p in curve.keyframe_points]
    i = [t for t, _ in before].index(start)
    _check(before[i+1][0] == start+.125, "unexpected ease interval")
    left = curve.keyframe_points[i]
    left.interpolation, left.easing = "SINE", "EASE_IN_OUT"
    curve.update()
    _check(before == [(p.co.x, p.co.y) for p in curve.keyframe_points], "ease changed source keys")


def setup(source, case):
    import bpy
    from blender_animation import add_curve

    _check(case in CASES and bpy.app.background and not bpy.data.filepath and not bpy.data.is_saved,
           "invalid precision sample")
    rig, mesh = _axes.setup(source, "TILTED")
    if case == "CONTROL":
        return rig, mesh
    tip = rig.pose.bones["Tip"]
    _check(tip.rotation_mode == "XYZ", "unexpected Tip axes")
    rotation = tip.path_from_id("rotation_euler")
    location = rig.pose.bones["Root"].path_from_id("location")
    ad = rig.animation_data
    shape = mesh.data.shape_keys.animation_data.action
    morph, = shape.layers[0].strips[0].channelbags[0].fcurves
    for i, action in enumerate((ad.action, ad.nla_tracks[0].strips[0].action)):
        bag = action.layers[0].strips[0].channelbags[0]
        if case in ("MULTI", "BOTH"):
            z, = [c for c in bag.fcurves if c.data_path == rotation]
            _check(z.array_index == 2, "missing Tip rotation Z")
            original = [(p.co.x, p.co.y) for p in z.keyframe_points]
            for index, ratio in enumerate(_RATIOS):
                values = [(t, ratio*v, "LINEAR") for t, v in original]
                add_curve(bag, rotation, index, values, "CONSTANT")
        if case in ("EASE", "BOTH"):
            curves = [c for c in bag.fcurves if c.data_path in (rotation, location)]
            _check(len(curves) == (6 if case == "BOTH" else 4), "missing ease channel")
            for curve in curves:
                _ease(curve, 6)
            # NLA 第二段在动作内仍用第 6 帧，形态曲线则沿用场景时间。
            _ease(morph, 6+10*i)
        action.update_tag()
    shape.update_tag()
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(1)
    return rig, mesh


def _motion(case, t):
    factor, shape, angles = _axes._motion(t)
    if case in ("EASE", "BOTH") and (6 < t < 6.125 or 16 < t < 16.125):
        start = 6 if t < 9 else 16
        u = (t-start)*8
        sample = start + (1-cos(pi*u))/16
        factor, shape, eased = _axes._motion(sample)
        angles["Tip"] = eased["Tip"]  # Side 仍沿原时间线性插值。
    z = angles["Tip"]
    x, y = _RATIOS if case in ("MULTI", "BOTH") else (0., 0.)
    angles["Tip"] = (x*z, y*z, z)
    return factor, shape, angles


def _rotate(case, name, vector, angle):
    if name != "Tip":
        return _axes._rotate(case, name, vector, angle)
    # 先投到倾斜叶骨的静止坐标，再依次绕局部 X、Y、Z 旋转，最后回到世界空间。
    x, y, z = _axes._tilt(case, name, vector, True)
    u, v, w = angle
    y, z = cos(u)*y-sin(u)*z, sin(u)*y+cos(u)*z
    x, z = cos(v)*x+sin(v)*z, -sin(v)*x+cos(v)*z
    x, y = cos(w)*x-sin(w)*y, sin(w)*x+cos(w)*y
    return _axes._tilt(case, name, (x, y, z))


def _orientation(angle):
    # qz * qy * qx 的向量部分通过静止骨轴变换，单独覆盖骨尾看不到的扭转。
    cx, cy, cz = (cos(v/2) for v in angle)
    sx, sy, sz = (sin(v/2) for v in angle)
    vector = sx*cy*cz-cx*sy*sz, cx*sy*cz+sx*cy*sz, cx*cy*sz-sx*sy*cz
    return (cx*cy*cz+sx*sy*sz, *_axes._tilt("TILTED", "Tip", vector))


def validate_source(case, snapshot, *, sample_times=None):
    """逐点验证源样本及 Tip 相对静止姿势的完整世界旋转，角差按弧度计。"""
    _check(case in CASES, "unknown precision sample")
    _axes.validate_source("TILTED", snapshot, ticks=256, motion=lambda t: _motion(case, t), rotate=_rotate,
                          sample_times=sample_times)
    peak = 0.
    for row in snapshot["samples"]:
        t = row["frame"]
        expected = _orientation(_motion(case, t)[2]["Tip"])
        q = row["pose"]["Tip"]["rotation"]
        _check(len(q) == 4 and abs(hypot(*q)-1) < 1e-5, ("invalid Tip quaternion", t))
        d1, d2 = dist(q, expected), dist(q, [-x for x in expected])
        error = 4*atan2(min(d1, d2), max(d1, d2))
        _check(error < _axes._EPS, ("source Tip rotation", t, error))
        peak = max(peak, error)
    return dict(count=len(snapshot["samples"]), max_rad=peak)
