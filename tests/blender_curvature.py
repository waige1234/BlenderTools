"""高曲率 XYZ 与非单位源 WXYZ，独立计算解析运动。"""

from math import atan, radians, tan

_X = (1/64, 1/8)
_XYZ = .00013
_QUAT = .000065


def _side(second):
    frames = (1., 5., 5.125, 9.) if second else (1., 4.25, 4.375, 5., 9.)
    angle = radians(30 if second else -45)
    return [(t, tan(angle*(1-abs(t-5)/4)/2)) for t in frames]


def _bend(points, second, lift):
    u, v = points
    u.interpolation = "BEZIER"
    for p in points:
        p.handle_left_type = p.handle_right_type = "FREE"
    a, b = _X
    if second:
        a, b = 1-b, 1-a
    def handle(f):
        return (u.co.x+(v.co.x-u.co.x)*f, u.co.y+(v.co.y-u.co.y)*f+lift)
    u.handle_right, v.handle_left = handle(a), handle(b)


def setup(bag, rig, tip, second, scale, *, chain=False):
    from blender_animation import add_curve
    from blender_phase_one import check
    _bend(tip, second, _XYZ)
    side = rig.pose.bones["Side"]
    side.rotation_mode = "QUATERNION"
    old, = [c for c in bag.fcurves if c.data_path == side.path_from_id("rotation_euler")]
    bag.fcurves.remove(old)
    path = side.path_from_id("rotation_quaternion")
    for i in range(4):
        pairs = sorted((1+(9-t)/scale if second else t, (1., .15*z if chain else 0., .2*z*z if chain else 0., z)[i], "LINEAR")
                       for t, z in _side(second))
        add_curve(bag, path, i, pairs, "CONSTANT")
    q, = [c for c in bag.fcurves if c.data_path == path and c.array_index == 3]
    _bend(q.keyframe_points[1:3], second, _QUAT)
    check(len([c for c in bag.fcurves if c.data_path == path]) == 4, "WXYZ")


def turn(vector, xyz):
    # Side 静止基列为 (0.6,-0.48,0.64)、(0.8,0.36,-0.48)、(0,0.8,0.6)。
    i, j, k = xyz
    x, y, z = .6*i+.8*j, -.48*i+.36*j+.8*k, .64*i-.48*j+.6*k
    a, b, c = vector
    f = 2/(1+x*x+y*y+z*z)
    d = x*a+y*b+z*c
    return (a+f*(d*x-(x*x+y*y+z*z)*a+y*c-z*b),
            b+f*(d*y-(x*x+y*y+z*z)*b+z*a-x*c),
            c+f*(d*z-(x*x+y*y+z*z)*c+x*b-y*a))


def _arch(u):
    # 控制柄的纵向偏离相同。在场景时间上反求曲线参数。
    a, b = _X
    lo, hi = 0., 1.
    for _ in range(36):
        s = (lo+hi)/2
        if ((1-3*b+3*a)*s+3*b-6*a)*s*s+3*a*s < u:
            lo = s
        else:
            hi = s
    return 3*s*(1-s)


def expected(t, angles, scale, *, chain=False):
    second = t >= 10
    frame = t-10 if second else t
    radius = (scale if second else 1.)*.0001
    a = 4.875 if second else 4.125
    x = angles["Tip"][0]
    if abs(frame-a) <= radius:
        x = 0.
    elif abs(frame-a-.125) <= radius:
        x = .0024
    elif a < frame < a+.125:
        u = 8*(frame-a)
        x = .0024*u+_XYZ*_arch(u)
    angles["Tip"] = x, angles["Tip"][1]
    rows = _side(second)
    frame = next((f for f, _ in rows if abs(f-frame) <= radius), frame)
    for (l, y), (r, z) in zip(rows, rows[1:]):
        if l <= frame <= r:
            u = (frame-l)/(r-l)
            qz = y+(z-y)*u
            if r-l == .125:
                qz += _QUAT*_arch(u)
            if chain:
                angles["Side"] = (.15*(y+(z-y)*u), .2*((1-u)*y*y+u*z*z), qz)
            else:
                angles["Side"] = 2*atan(qz)
            break
