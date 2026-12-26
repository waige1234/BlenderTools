"""源 XYZ 在场景时钟上联合求值。静止轴按世界基投影，接收动作仍使用四元数。"""

from bisect import bisect_right
from math import cos, sin, isfinite, dist

from ._clip_timing import NEAR
from ._component_corners import _next, _value
from ._core import QueryError, checked
from ._keyframe_values import _single
from ._pulse_clock import project
from ._retarget_map import _basis, _dot
from ._source_window import boundary


def mapped(left, right, strip):
    """同一仿射变换作用于端点和手柄。反向播放还须反转控制多边形。"""
    from ._source_hints import _scene_time
    points = [list(p) for p in (left.co, left.handle_right, right.handle_left, right.co)]
    if strip:
        x, y = (_scene_time(strip, p[0]) for p in (points[0], points[-1]))
        slope = (y-x)/(right.co[0]-left.co[0])
        points = [[x+(t-left.co[0])*slope, v] for t, v in points]
        if y < x:
            points.reverse()
    if not _segment(points):
        raise QueryError("UNSUPPORTED_SOURCE", "姿势贝塞尔须为时间单调的八倍网格短段")
    return points


def _segment(points):
    a, b, c, d = (p[0] for p in points)
    return (all(len(p) == 2 and all(isfinite(v) for v in p) for p in points)
            and a < b <= c < d and a*8 % 1 == d*8 % 1 == 0 and d-a in (.125, .25))


def _regions(channels, info, start, end):
    """只覆盖异步拐点和曲段。同步的其他平台交给原有标量方案。"""
    ranges = {}
    for row in info["separated"]:
        t = row["frame"]
        ranges.setdefault(row["bone"], []).append((t, t))
    for c in channels:
        for seg in c.get("bezier", []):
            ranges.setdefault(c["bone"], []).append((seg[0][0], seg[-1][0]))
    result = {}
    for name, items in ranges.items():
        spans = []
        for a, b in sorted(items):
            if not start < a <= b < end or a*8 % 1 or b*8 % 1:
                raise QueryError("UNSUPPORTED_SOURCE", "联合拐点必须位于片内八倍网格")
            if spans and a <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], b)
            else:
                spans.append([a, b])
        if len(spans) > 8 or any(b-a > .25 for a, b in spans):
            raise QueryError("UNSUPPORTED_SOURCE", "联合修正最多八段，每段最多四分之一帧")
        result[name] = spans
    return result


def capture(rig, channels, detail, start, end, *, curvature=False):
    from ._source_conform import _rest
    info = detail["components"]
    regions = _regions(channels, info, start, end)
    bases = {}
    quaternion = []
    for name in regions:
        p = rig.pose.bones[name]
        root = name == info["root"]
        path = p.path_from_id("location" if root else "rotation_euler")
        parts = [c for c in channels if c["bone"] == name]
        used = {c["index"] for c in parts}
        if curvature and not root and p.rotation_mode == "QUATERNION":
            from ._curve_refinement import quaternion_channels
            if (not p.parent or (p.parent != rig.pose.bones[info["root"]] and
                    (p.parent.parent != rig.pose.bones[info["root"]] or not p.bone.use_connect
                     or not p.bone.use_inherit_rotation)) or not quaternion_channels(parts)
                    or any(c["path"] != p.path_from_id("rotation_quaternion") for c in parts)):
                raise QueryError("UNSUPPORTED_SOURCE", "源四元数须为同步的完整 WXYZ，键值非零且符号连续", bone=name)
            quaternion.append(name)
        elif (any(c["path"] != path or c["index"] not in range(3) for c in parts)
                or not root and (p.rotation_mode != "XYZ" or p.parent != rig.pose.bones[info["root"]]
                                 or any(p.rotation_euler[i] != 0 for i in range(3) if i not in used))):
            raise QueryError("UNSUPPORTED_SOURCE", "只支持根平移及未动画轴为零的一级 XYZ 旋转", bone=name)
        for a, b in regions[name]:
            if (any(a-.001 <= t+.125 and t-.125 <= b+.001 for t in detail["pulse_centers"])
                    or any(not c["keys"] or c["keys"][0][0] >= a-.001 or c["keys"][-1][0] <= b+.001 or
                           any(a-.001 <= t <= b+.001 and t*8 % 1 for t, _ in c["keys"]) for c in parts)):
                raise QueryError("UNSUPPORTED_SOURCE", "联合区间须有两侧源键且远离峰段", bone=name)
        axes, _, _ = _rest(rig, p)
        bases[name] = [list(v) for v in axes]
    extra = dict(quaternion=sorted(quaternion)) if curvature else {}
    return dict(**extra, regions=regions, bases=bases, unit=rig.users_scene[0].unit_settings.scale_length*
                _rest(rig, rig.pose.bones[info["root"]])[1])


def validate(report, meta):
    info = report["components"]
    data = info["coupled"]
    channels = report["pose"]["channels"]
    if not 0 < data["unit"] < float("inf") or not 0 < len(channels) <= 64:
        return False
    for c in channels:
        keys = c["keys"]
        times = [p[0] for p in keys]
        if (type(c["index"]) is not int or len(keys) != len(c["values"]) or len(keys) > 256 or sorted(set(times)) != times
                or not all(map(isfinite, times+c["values"])) or len(c.get("bezier", [])) > 8):
            return False
        for seg in c.get("bezier", []):
            if not _segment(seg):
                return False
            j = times.index(seg[0][0])
            if [seg[0], seg[-1]] != [[times[k], c["values"][k]] for k in (j, j+1)]:
                return False
    try:
        regions = _regions(channels, info, meta["start"], meta["end"])
    except QueryError:
        return False
    if regions != data["regions"] or regions.keys() != data["bases"].keys():
        return False
    quaternion = data.get("quaternion", [])
    if type(quaternion) is not list or quaternion != sorted(set(quaternion)) or not set(quaternion) <= regions.keys():
        return False
    for name, axes in data["bases"].items():
        if (len(axes) != 3 or any(len(v) != 3 for v in axes)
                or not _basis([list(row)+[0] for row in zip(*axes)]+[[0, 0, 0, 1]])):
            return False
        parts = [c for c in channels if c["bone"] == name]
        ids = {c["index"] for c in parts}
        if (not parts or len(parts) != len(ids) or not ids <= ({0, 1, 2, 3} if name in quaternion else {0, 1, 2})
                or name == info["root"] and axes != info["axes"]):
            return False
        if name in quaternion:
            from ._curve_refinement import quaternion_channels
            if name == info["root"] or not quaternion_channels(parts):
                return False
        for a, b in regions[name]:
            if any(not c["keys"][0][0] < a-.001 < b+.001 < c["keys"][-1][0] or
                   any(a-.001 <= t <= b+.001 and t*8 % 1 for t, _ in c["keys"]) for c in parts):
                return False
    return True


def _component(c, t, width):
    times = [p[0] for p in c["keys"]]
    k = bisect_right(times, t)
    if not 0 < k < len(times):
        raise QueryError("ADAPTIVE_CHANNELS", "联合区间缺少两侧源键")
    a, b = times[k-1:k+1]
    y, z = c["values"][k-1:k+1]
    if t-a <= width*NEAR:
        return y
    if b-t <= width*NEAR:
        return z
    for segment in c.get("bezier", []):
        if segment[0][0] == a:
            return _value(segment, t)
    return y+(z-y)*((t-a)/(b-a))


def _local(parts, t, width, basis, factor):
    xyz = [0., 0., 0.]
    for c in parts:
        xyz[c["index"]] = _component(c, t, width)
    if factor is not None:
        return [factor*_dot(row, xyz) for row in basis]
    # Rz Ry Rx。换基只旋转四元数向量部分，不能拆开对四个分量分别套用平台。
    x, y, z = (v/2 for v in xyz)
    a, b, c = cos(x), cos(y), cos(z)
    i, j, k = sin(x), sin(y), sin(z)
    v = (i*b*c-a*j*k, a*j*c+i*b*k, a*b*k-i*j*c)
    return [a*b*c+i*j*k, *(_dot(row, v) for row in basis)]


def build(info, name, axes, unit, columns, context, clock, width, ratio):
    data = info["coupled"]
    basis = [[_dot(axis, src) for src in data["bases"][name]] for axis in axes]
    parts = [c for c in info["channels"] if c["bone"] == name]
    factor = data["unit"]/unit if name == info["root"] else None
    narrow, anchors, samples, _ = context
    adaptive = "quaternion" in data
    quaternion = name in data.get("quaternion", ())
    spans = []
    for a, b in checked(data["regions"][name]):
        pad = max(2*width*NEAR, 2*NEAR/ratio)
        if (any(a-.001 <= v and u <= b+.001 for u, v in narrow+clock[0])
                or any(a-.001 <= t <= b+.001 for t in samples) or pad >= .001):
            raise QueryError("ADAPTIVE_CHANNELS", "联合修正与补采、峰段或平台边界冲突")
        controls, locked = {}, {}
        sign = 1

        def value(t):
            if quaternion:
                from ._curve_refinement import rotation
                return [sign*v for v in rotation(parts, t, width, basis)]
            return [sign*v for v in _local(parts, t, width, basis, factor)]

        for n in range(round((b-a)*8)+1):
            t = a+n/8
            if t not in anchors:
                raise QueryError("ADAPTIVE_CHANNELS", "联合姿势缺少八倍锚点", frame=t)
            j = anchors[t]
            point = [col[j]["value"] for col in columns]
            if not n and factor is None and _dot(point, value(t)) < 0:
                sign = -1
            if dist(point, value(t)) > (1e-6/unit if factor else 2e-5):
                raise QueryError("ADAPTIVE_CHANNELS", "联合姿势与接收存键不符", bone=name, frame=t)
            x = columns[0][j]["frame"]
            if abs(x-project(t, ratio)) > NEAR:
                raise QueryError("FRAME_PRECISION", "联合姿势存键与接收时钟不符")
            locked[x] = point
            locked[project(t, ratio)] = point

        def emit(t):
            tick = project(t, ratio)
            controls.setdefault(tick, {})[t] = value(t)

        # 平台两侧按相邻源浮点时刻分别取值。若投影时钟重合，只在该时刻取折中值。
        for n in range(round((b-a)*8)+1):
            t = a+n/8
            for s in (-1, 1):
                edge = boundary(t, s*width, 1.)
                emit(edge)
                emit(_next(edge, s))
        emit(a-pad)
        emit(b+pad)
        if adaptive:
            from ._curve_refinement import refine, uniform_xyz
        if adaptive and factor is None and (quaternion or not uniform_xyz(parts, a, b)):
            for n in range(round((b-a)*8)):
                refine(a+n/8, a+(n+1)/8, width, value, emit)
        else:
            for n in range(1, round((b-a)*128)):
                emit(a+n/128)
        for x, group in controls.items():
            if x not in locked:
                locked[x] = [_single(sum(v)/len(v)) for v in zip(*group.values())]
        spans.append(sorted(locked.items()))
    return basis, spans


def compact(spans):
    """包络首点前、末点后由宿主直接返回端值。避免常量段重复做单精度加权。"""
    result = []
    for j, (left, right, points) in enumerate(spans):
        if any(a <= left <= right <= b for a, b, _ in spans[j+1:]):
            continue
        lo, hi = 0, len(points)-1
        while lo < hi and points[lo][1] == points[lo+1][1]:
            lo += 1
        while hi > lo and points[hi][1] == points[hi-1][1]:
            hi -= 1
        result.append([left, right, points[lo:hi+1]])
    return result
