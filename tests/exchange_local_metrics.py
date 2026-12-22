"""在相同的非均匀源帧序列上，独立比较选点、半格以及旧网格的实测误差。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import dist
from pathlib import Path


_spec = spec_from_file_location("exchange_precision_source", Path(__file__).with_name("exchange_precision_source.py"))
_source = module_from_spec(_spec)
_spec.loader.exec_module(_source)
_variant = _source._variant
_EPS = dict(angle_rad=1e-6, position_m=1e-8, skin_m=1e-8, shape=1e-8)


def times(start, end, regions, depth):
    """返回源端候选与独立半格的并集，区间编号从本段首帧的第一个 1/8 帧开始。"""
    if (type(start) is not int or type(end) is not int or not 0 <= start < end
            or type(depth) is not int or not 1 <= depth <= 3):
        raise ValueError("须指定递增整数首尾和 1 至 3 层局部加密")
    count = (end-start)*8
    if (not isinstance(regions, (list, tuple))
            or any(type(k) is not int or not 0 <= k < count for k in regions)
            or any(a >= b for a, b in zip(regions, regions[1:]))):
        raise ValueError("局部区间须在片段内，按编号递增且不能重复")
    dense = set(regions)
    frames = []
    for i in range(count):
        steps = 32 << depth if i in dense else 32
        # 各段只取左端，避免密度变化时重复计入边界，也不累加浮点步长。
        frames.extend(start+i/8+j/(steps*8) for j in range(steps))
    return [*frames, end]


def readings(src, dst, start, end, *, regions, depth):
    """复核两端完整时序。加密区无独立时刻时 dense_only 为 None。"""
    grid = times(start, end, regions, depth)
    size = len(grid)
    subsets = dict(on_grid=[i for i, t in enumerate(grid) if t*8 % 1 == 0],
                   probes=range(0, size, 2), held_out=range(1, size, 2),
                   legacy=[i for i, t in enumerate(grid) if t*256 % 1 == 0])
    # 每个区间的总细分数均为偶数。仅加密区域的半格位于旧 1/256 网格之外。
    if regions:
        subsets["dense_only"] = [i for i in subsets["held_out"] if grid[i]*256 % 1]
    try:
        result = _variant._compare(src, dst, start, end, source_times=grid, subsets=subsets)
        frames = []
        for x, y in zip(src["snapshot"]["samples"], dst["snapshot"]["samples"], strict=True):
            errors = []
            for name in ("Root", "Tip", "Side"):
                a, b = (_source._quat(row["pose"][name]) for row in (x, y))
                _, angle = _source._arc(a, b)
                errors.append((name, 2*angle, x["frame"], y["received_frame"]))
            frames.append(errors)
        for group, indices in dict(all=range(size), **subsets).items():
            result[group]["rotation"] = _variant._stats(r for i in indices for r in frames[i])
        result.setdefault("dense_only", None)
        return result
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("局部复核缺少有效的源或接收读数") from exc


def _residual(snap, rest, left, right, row):
    # 只读取两侧保留键的实测姿势。插值距离以时间计，不能用非均匀网格的下标代替。
    t = (row["frame"]-left["frame"])/(right["frame"]-left["frame"])
    root = _source._lerp(left["root"], right["root"], t)
    shift = _source._clip._difference(root, rest["Root"]["head"])
    shape = left["shape"]+t*(right["shape"]-left["shape"])
    rotation = {"Root": (1., 0., 0., 0.)}
    position, angle = dist(root, row["root"]), 0.
    for name, bone in rest.items():
        if name != "Root":
            a, b = (_source._quat(x["pose"][name]) for x in (left, right))
            b, _ = _source._arc(a, b)
            rotation[name] = _source._clip._unit(_source._lerp(a, b, t))
        actual = row["pose"][name]
        angle = max(angle, 2*_source._arc(rotation[name], _source._quat(actual))[1])
        axis = _source._clip._difference(bone["tail"], bone["head"])
        direction = _source._turn(rotation[name], axis)
        tail = [x+y+z for x, y, z in zip(bone["head"], shift, direction, strict=True)]
        position = max(position, _source._finite(dist(tail, actual["tail"])))
    skin = 0.
    for base, morph, weights, actual in zip(snap["vertices"], snap["morph"], snap["weights"],
                                             row["vertices"], strict=True):
        point = _source._lerp(base, morph, shape)
        vertex = shift.copy()
        for name, weight in weights.items():
            head = rest[name]["head"]
            delta = _source._turn(rotation[name], _source._clip._difference(point, head))
            for i in range(3):
                vertex[i] += weight*(head[i]+delta[i])
        skin = max(skin, dist(vertex, actual))
    return dict(angle_rad=angle, position_m=position*snap["scale"], skin_m=skin*snap["scale"],
                shape=abs(shape-row["shape"]))


def _errors(snapshot, adaptive):
    rows, stats = snapshot["samples"], adaptive["stats"]
    _variant._scaled._validate(snapshot)
    start, end = int(rows[0]["frame"]), int(rows[-1]["frame"])
    if (end-start)*256+1 > len(rows) or [r["frame"] for r in rows] != times(start, end, **stats["local"]):
        raise ValueError("独立复核未覆盖完整源网格")
    rest = {bone["name"]: bone for bone in snapshot["bones"]}
    if (len(snapshot["bones"]) != 3 or adaptive["root"] != "Root"
            or {k: v["parent"] for k, v in rest.items()} != {"Root": None, "Tip": "Root", "Side": "Root"}
            or len(snapshot["vertices"]) != 6 or any(not w.keys() <= rest.keys() or min(w.values()) < 0
                or abs(_source._finite(sum(w.values()))-1) > 1e-6 for w in snapshot["weights"])):
        raise ValueError("独立复核须使用三骨、六顶点和归一化权重的原始样本")
    extra = [_source._finite(r["frame"]) for r in adaptive["samples"]]
    candidates = {r["frame"] for r in rows[::2] if r["frame"]*8 % 1}
    if (extra != sorted(set(extra)) or not set(extra) <= candidates or len(extra) != stats["inserted"]
            or len(rows[::2]) != stats["probes"]):
        raise ValueError("新增时刻与候选网格不符，不能使用独立半格作为键")
    keep = set(extra)
    keys = [r for r in rows[::2] if r["frame"]*8 % 1 == 0 or r["frame"] in keep]
    errors = {}
    i = 0
    for row in rows[1::2]:
        while keys[i+1]["frame"] < row["frame"]:
            i += 1
        errors[row["frame"]] = _residual(snapshot, rest, keys[i], keys[i+1], row)
    return errors


def check_model(snapshot, adaptive):
    """用源实测快照及保留的帧号复算半格，不依赖交接中的姿势值或选点模块。"""
    try:
        errors = _errors(snapshot, adaptive)
        record, options = adaptive["stats"]["independent"], adaptive["options"]
        if (type(record["count"]) is not int or record["count"] != len(errors)
                or record["peak"].keys() != _EPS.keys() or record["frames"].keys() != _EPS.keys()):
            raise ValueError("独立复核数量或误差项不符")
        peak, frames = {}, {}
        for key, eps in _EPS.items():
            frames[key] = max(errors, key=lambda frame: errors[frame][key])
            peak[key] = _source._finite(errors[frames[key]][key])
            given, frame = (_source._finite(record[k][key]) for k in ("peak", "frames"))
            if (given < 0 or abs(given-peak[key]) > eps or frame not in errors
                    or abs(errors[frame][key]-peak[key]) > eps or _source._finite(options[key]) <= 0):
                raise ValueError("独立复核峰值、帧号或容限不符 "+key)
        within = all(peak[k] <= options[k] for k in peak)
        if record["within"] is not within or within != all(record["peak"][k] <= options[k] for k in peak):
            raise ValueError("独立复核通过状态不符")
        return dict(count=len(errors), peak=peak, frames=frames, within=within)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("独立复核读数无效") from exc
