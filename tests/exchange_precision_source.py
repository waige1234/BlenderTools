"""只用源端八倍网格还原三骨角色，隔离匀速短弧和线性重建丢失的运动。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import dist, hypot, sin
from pathlib import Path


_spec = spec_from_file_location("exchange_rotation_metrics", Path(__file__).with_name("exchange_rotation_metrics.py"))
_rotation = module_from_spec(_spec)
_spec.loader.exec_module(_rotation)
_variant = _rotation._variant
_clip = _variant._clip
_finite = _variant._finite
_TICKS = _rotation.TICKS
_STEP = _TICKS//8


def _sets(rows):
    return dict(all=rows, on_grid=rows[::_STEP], between=[r for i, r in enumerate(rows) if i % _STEP])


def _quat(bone):
    q = bone["rotation"]
    if len(q) != 4 or abs(hypot(*map(_finite, q))-1) > 1e-5:
        raise ValueError("世界姿势相对静止姿势的旋转须为单位四元数 WXYZ")
    return _clip._unit(q)


def _arc(a, b):
    # 只为数值比较和重建选同一半球。接收端的实际分量符号由另一项检查单独核对。
    if sum(u*v for u, v in zip(a, b)) < 0:
        b = [-v for v in b]
    return b, _clip._angle(a, b)


def compare_rotations(src, dst):
    """按源帧配对，测 Tip 的完整世界旋转差，含绕骨长轴的扭转，单位为弧度。"""
    try:
        left, right = (data["snapshot"]["samples"] for data in (src, dst))
        start = _finite(left[0]["frame"])
        if start % 1 or len(left) < 2 or (len(left)-1) % _TICKS:
            raise ValueError("旋转对照须覆盖完整整数帧区间")
        timed = "received_frame" in right[0]
        last, readings = None, []
        for i, (x, y) in enumerate(zip(left, right, strict=True)):
            frame = _finite(x["frame"])
            if (frame != start+i/_TICKS or frame != _finite(y["frame"])
                    or timed != ("received_frame" in y)):
                raise ValueError("旋转对照帧序不符")
            if timed:
                received = _finite(y["received_frame"])
                if last is not None and received <= last:
                    raise ValueError("接收时刻未递增")
                last = received
            _, angle = _arc(_quat(x["pose"]["Tip"]), _quat(y["pose"]["Tip"]))
            readings.append(("Tip", 2*angle, frame, last))
        return {key: _variant._stats(group) for key, group in _sets(readings).items()}
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("完整旋转读数缺失或无效") from exc


def _turn(q, point):
    # 单位四元数旋转向量。先算两倍向量部叉积，再展开 q v q*。
    w, x, y, z = q
    a, b, c = point
    u, v, t = 2*(y*c-z*b), 2*(z*a-x*c), 2*(x*b-y*a)
    return [a+w*u+y*t-z*v, b+w*v+z*u-x*t, c+w*t+x*v-y*u]


def _lerp(x, y, t):
    return [a+t*(b-a) for a, b in zip(x, y, strict=True)]


def _pose(left, right, rest, t):
    a, b = _quat(left), _quat(right)
    b, angle = _arc(a, b)
    if abs(sum(u*v for u, v in zip(a, b))) <= 1e-7:
        raise ValueError("源端相邻转动接近半圈，短弧不唯一")
    u, v = sin((1-t)*angle), sin(t*angle)
    q = _clip._unit([u*x+v*y for x, y in zip(a, b)]) if angle else a
    head = _lerp(left["head"], right["head"], t)
    delta = _turn(q, _clip._difference(rest["tail"], rest["head"]))
    return dict(head=head, tail=[x+y for x, y in zip(head, delta)], rotation=q)


def _rebuild(snap, rest, left, right, t):
    pose = {name: _pose(left["pose"][name], right["pose"][name], bone, t)
            for name, bone in rest.items()}
    shape = left["shape"]+t*(right["shape"]-left["shape"])
    # 先应用形态键，再用静止骨头到当前骨头的刚体变换做线性混合蒙皮。
    vertices = []
    for base, morph, weights in zip(snap["vertices"], snap["morph"], snap["weights"], strict=True):
        point = _lerp(base, morph, shape)
        result = [0., 0., 0.]
        for name, weight in weights.items():
            bone = pose[name]
            delta = _turn(bone["rotation"], _clip._difference(point, rest[name]["head"]))
            for axis in range(3):
                result[axis] += weight*(bone["head"][axis]+delta[axis])
        vertices.append(result)
    return dict(frame=left["frame"]+t/8, shape=shape, root=pose["Root"]["head"], pose=pose,
                head=pose["Tip"]["head"], tail=pose["Tip"]["tail"], vertices=vertices)


def _summary(a, b, rotations, names):
    # 两条曲线在同一源场景中，直接用顶点索引和各自片首根位置。接收帧保持空值。
    first_a, first_b = a["samples"][0]["root"], b["samples"][0]["root"]
    scale = a["scale"]
    rows = []
    for x, y in zip(a["samples"], b["samples"], strict=True):
        travel = dist(_clip._difference(x["root"], first_a), _clip._difference(y["root"], first_b))
        rows.append(dict(frame=x["frame"], received_frame=None, travel=scale*travel,
                         root=scale*dist(x["root"], y["root"]), shape=abs(x["shape"]-y["shape"]),
                         skin=[scale*dist(p, q) for p, q in zip(x["vertices"], y["vertices"], strict=True)],
                         bones={n: _variant._errors(x["pose"][n], y["pose"][n]) for n in names}))
    result = {}
    for key, group in _sets(rows).items():
        physical = {k: _variant._stats((None, r[k], r["frame"], None) for r in group)
                    for k in ("root", "shape")}
        physical["vertices"] = _variant._stats((i, v, r["frame"], None)
                                               for r in group for i, v in enumerate(r["skin"]))
        stats = result[key] = _variant._group(group, physical, names)
        stats["peaks"]["rotation"] = rotations[key]
        stats["rotation_max"] = rotations[key]["max"]
    return result


def source_metrics(src, start, end):
    """返回虚拟源片段及与密集源实测的差异。距离用米，方向与完整旋转用弧度。

    限三骨样例，根骨仅平移，两个子骨无本地位移或缩放。只用每 1/8 帧的运动读数
    还原，原网格也独立重算骨尾和蒙皮。所得差异取决于选定的短弧和线性重建方式。
    """
    if type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段须使用递增整数首尾")
    try:
        snap = src["snapshot"]
        rest = {b["name"]: b for b in snap["bones"]}
        if ({k: v["parent"] for k, v in rest.items()} != {"Root": None, "Tip": "Root", "Side": "Root"}
                or len(snap["vertices"]) != 6 or any(not w.keys() <= rest.keys() or min(w.values()) < 0
                                                    or abs(sum(w.values())-1) > 1e-6 for w in snap["weights"])):
            raise ValueError("源样本需要指定的三骨、六顶点和归一化权重")
        _variant._scaled._validate(snap)
        a = _variant._prepare(src, start, end, False, _TICKS)[0]
        grid = snap["samples"][::_STEP]
        samples = [_rebuild(snap, rest, left, right, j/_STEP)
                   for left, right in zip(grid, grid[1:]) for j in range(_STEP)]
        samples.append(_rebuild(snap, rest, grid[-2], grid[-1], 1.))
        virtual = dict(src, snapshot=dict(snap, samples=samples))
        b = _variant._prepare(virtual, start, end, False, _TICKS)[0]
        return virtual, _summary(a, b, compare_rotations(src, virtual), rest)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("源动画读数缺失或无效") from exc
