"""用源端实际骨尾、世界旋转和蒙皮读数选择同步补采时刻。不访问宿主。"""

from math import asin, dist, hypot, isclose, isfinite

from ._chain_rotation import multiply, relative
from ._core import QueryError, check_time, checked
from ._rotation_sampling import _unit


_METRICS = ("angle_rad", "position_m", "skin_m", "shape")
_IDENTITY = (1., 0., 0., 0.)


def _finite(x):
    return type(x) in (int, float) and isfinite(x)


def _point(p):
    return isinstance(p, (tuple, list)) and len(p) == 3 and all(_finite(x) for x in p)


def _rest(reference):
    bones, root = reference["bones"], reference["root"]
    if root not in bones:
        raise QueryError("SOURCE_MODEL", "未提供根骨的静止姿势")
    for name, b in checked(bones.items()):
        parent = None if name == root else root
        if "joint" in b:
            joint = parent = b["joint"]
            if (joint == root or name == root or joint not in bones or "joint" in bones[joint]
                    or b["head"] != bones[joint]["tail"]):
                raise QueryError("SOURCE_MODEL", "子骨须连接至一级旋转骨末端")
        if (not isinstance(name, str) or not name or b.get("parent", parent) != parent
                or not _point(b["head"]) or not _point(b["tail"]) or not dist(b["head"], b["tail"])):
            raise QueryError("SOURCE_MODEL", "请检查静止骨长和旋转层级")
    base = reference["vertices"]
    morph = reference.get("morph", base)
    weights = reference["weights"]
    if not base or len(base) != len(morph) or len(base) != len(weights):
        raise QueryError("SOURCE_MODEL", "基形、形态和权重须一一对应")
    for p, q, w in checked(zip(base, morph, weights)):
        if (not _point(p) or not _point(q) or not w.keys() <= bones.keys()
                or any(not _finite(x) or x < 0 for x in w.values())
                or abs(sum(w.values())-1) > 1e-6):
            raise QueryError("SOURCE_MODEL", "需要有限的顶点和归一化的骨骼权重")
    return bones, bones[root]["head"], list(zip(base, morph, weights))


def _read(row, rest, root, angle):
    bones, _, vertices = rest
    if (not _point(row["root"]) or not _finite(row["shape"])
            or row["rotations"].keys() != bones.keys() or row["tails"].keys() != bones.keys()
            or not all(_point(v) for v in checked(row["tails"].values()))
            or len(row["vertices"]) != len(vertices)
            or not all(_point(v) for v in checked(row["vertices"]))):
        raise QueryError("SOURCE_MODEL", "源姿势、形态或蒙皮读数不完整", frame=row["frame"])
    rotations = {n: _unit(q)[0] for n, q in checked(row["rotations"].items())}
    if _angle(rotations[root], _IDENTITY) > min(1e-5, angle):
        raise QueryError("SOURCE_MODEL", "只支持根骨平移", frame=row["frame"])
    for n, bone in bones.items():
        if "joint" in bone:
            rotations[n] = relative(rotations[bone["joint"]], rotations[n])
    return rotations


def _lerp(a, b, t):
    return tuple(x+t*(y-x) for x, y in zip(a, b))


def _angle(a, b):
    # 用弦长，在微小角度下保留精度。符号相反的四元数表示同一旋转。
    return 4*asin(min(dist(a, b), hypot(*(x+y for x, y in zip(a, b))))/2)


def _align(a, b):
    dot = sum(x*y for x, y in zip(a, b))
    if abs(dot) <= 1e-7:
        raise QueryError("ROTATION_ARC", "源端相邻旋转接近半圈，无法确定短弧")
    return b if dot > 0 else tuple(-x for x in b)


def _nlerp(a, b, t):
    q = _lerp(a, b, t)
    norm = hypot(*q)
    return tuple(x/norm for x in q)


def _transform(q, head, travel, p):
    # 先绕静止骨头旋转，再叠加骨头的世界位移。
    w, x, y, z = q
    a, b, c = (v-h for v, h in zip(p, head))
    u, v, r = 2*(y*c-z*b), 2*(z*a-x*c), 2*(x*b-y*a)
    return (p[0]+travel[0]+w*u+y*r-z*v, p[1]+travel[1]+w*v+z*u-x*r,
            p[2]+travel[2]+w*r+x*v-y*u)


def _errors(rest, actual, measured, root, rotations, shape):
    bones, origin, vertices = rest
    travel = tuple(v-h for v, h in zip(root, origin))
    position = dist(root, actual["root"])
    angle = skin = 0.
    shifts = {}
    world = rotations.copy()
    for name, b in checked(bones.items()):
        q, observed = rotations[name], measured[name]
        if "joint" in b:
            parent = b["joint"]
            q = world[name] = multiply(rotations[parent], q)
            observed = multiply(measured[parent], observed)
            head = _transform(rotations[parent], bones[parent]["head"], travel, b["head"])
            shifts[name] = tuple(v-h for v, h in zip(head, b["head"]))
        angle = max(angle, _angle(observed, q))
        tail = _transform(q, b["head"], shifts.get(name, travel), b["tail"])
        position = max(position, dist(tail, actual["tails"][name]))
    for i, (base, morph, weights) in checked(enumerate(vertices)):
        p = _lerp(base, morph, shape)
        vertex = [0., 0., 0.]
        for name, weight in weights.items():
            point = _transform(world[name], bones[name]["head"], shifts.get(name, travel), p)
            for axis in range(3):
                vertex[axis] += weight*point[axis]
        skin = max(skin, dist(vertex, actual["vertices"][i]))
    return dict(angle_rad=angle, position_m=position, skin_m=skin, shape=abs(shape-actual["shape"]))


def _peak(stats, error):
    for k in _METRICS:
        stats[k] = max(stats[k], error[k])


def _verify(rest, root, samples, options, *, uniform=True):
    start = samples[0]["frame"]
    step = (samples[-1]["frame"]-start)/(len(samples)-1) if uniform else None
    rotations, residuals = [], []
    for i, row in checked(enumerate(samples)):
        if not _finite(row["frame"]) or i and row["frame"] <= samples[i-1]["frame"]:
            raise QueryError("FRAME_PRECISION", "源端探测时刻须严格递增")
        if uniform and (step <= 0 or not isclose(row["frame"], start+i*step, rel_tol=0., abs_tol=step*1e-6)):
            raise QueryError("FRAME_PRECISION", "源端探测时刻须等间隔递增")
        measured = _read(row, rest, root, options["angle_rad"])
        # 每个候选时刻即使变成键，也必须能重建实际形变。
        current = measured | {root: _IDENTITY}
        error = _errors(rest, row, measured, row["root"], current, row["shape"])
        if any(error[k] > min(1e-6, options[k]) for k in ("position_m", "skin_m")):
            raise QueryError("SOURCE_MODEL", "源骨尾或蒙皮与重建模型不符", frame=row["frame"], error=error)
        residuals.append(error)
        rotations.append(measured)
    return rotations, residuals


def _select(reference, samples, stride, options, *, uniform=True):
    if (type(stride) is not int or stride < 1 or len(samples) < 2 or (len(samples)-1) % stride
            or type(options["max_keys"]) is not int or options["max_keys"] < 0
            or any(not _finite(options[k]) or options[k] <= 0 for k in _METRICS)):
        raise QueryError("INVALID_ARGUMENT", "请核对源端探测步长、容限及补采时刻预算")
    rest = _rest(reference)
    root = reference["root"]
    rotations, residuals = _verify(rest, root, samples, options, uniform=uniform)
    model, before = dict.fromkeys(_METRICS, 0.), dict.fromkeys(_METRICS, 0.)
    for i, error in checked(enumerate(residuals)):
        _peak(model, error)
        if i % stride == 0:
            _peak(before, error)
    after = before.copy()
    triggers = dict.fromkeys(_METRICS, 0)
    indices = []
    for start in checked(range(0, len(samples)-1, stride)):
        pending = [(start, start+stride)]
        while pending:
            check_time()
            lo, hi = pending.pop()
            left, right = samples[lo], samples[hi]
            end = {n: _align(a, rotations[hi][n]) for n, a in checked(rotations[lo].items()) if n != root}
            peak = dict.fromkeys(_METRICS, 0.)
            worst = 1.
            for i in checked(range(lo+1, hi)):
                # 精确提示会改变局部候选间距。此时用实测帧号求插值比例。
                t = ((i-lo)/(hi-lo) if uniform else
                     (samples[i]["frame"]-left["frame"])/(right["frame"]-left["frame"]))
                q = {n: _nlerp(rotations[lo][n], b, t) for n, b in end.items()}
                q[root] = _IDENTITY
                position = _lerp(left["root"], right["root"], t)
                shape = left["shape"]+t*(right["shape"]-left["shape"])
                error = _errors(rest, samples[i], rotations[i], position, q, shape)
                _peak(peak, error)
                for k in _METRICS:
                    ratio = error[k]/options[k]
                    if ratio > worst:
                        worst, split, reason = ratio, i, k
            if hi-lo == stride:
                _peak(before, peak)
            if worst <= 1.:
                _peak(after, peak)
                continue
            if len(indices) >= options["max_keys"]:
                raise QueryError("SOURCE_BUDGET", "源端补采超出新增时刻预算", frame=samples[split]["frame"])
            indices.append(split)
            _peak(after, residuals[split])
            triggers[reason] += 1
            pending.extend(((split, hi), (lo, split)))
    return sorted(indices), dict(before=before, after=after, model=model, inserted=len(indices),
                                 triggers=triggers, probes=len(samples), baseline=1+(len(samples)-1)//stride)


def refine(reference, samples, stride, options):
    """保留每隔 stride 的原键，返回补采索引与探测格点上的最大误差，非连续时间上界。

    世界坐标以米计，旋转是世界姿势相对静止的 WXYZ，按同半球分量线性插值。
    仅支持纯平移单根和最多两级旋转骨，先形态后线性混合蒙皮。按同步时刻计预算。
    """
    check_time()
    try:
        return _select(reference, samples, stride, options)
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError, ValueError) as exc:
        raise QueryError("INVALID_ARGUMENT", "源端参考、探测读数或补采参数无效") from exc
