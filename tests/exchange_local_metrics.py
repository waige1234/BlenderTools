"""在相同的非均匀源帧序列上，独立比较选点、半格以及旧网格的实测误差。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import dist
from pathlib import Path
from struct import Struct


_spec = spec_from_file_location("exchange_precision_source", Path(__file__).with_name("exchange_precision_source.py"))
_source = module_from_spec(_spec)
_spec.loader.exec_module(_source)
_variant = _source._variant
_EPS = dict(angle_rad=1e-6, position_m=1e-8, skin_m=1e-8, shape=1e-8)
_FLOAT = Struct("f")
_MAX_SAMPLES = 32769


def _grid(start, end, regions, depth, hints):
    if (type(start) is not int or type(end) is not int or not 0 <= start < end
            or type(depth) is not int or not 1 <= depth <= 3):
        raise ValueError("须指定递增整数首尾和 1 至 3 层局部加密")
    count = (end-start)*8
    if (not isinstance(regions, (list, tuple))
            or any(type(k) is not int or not 0 <= k < count for k in regions)
            or any(a >= b for a, b in zip(regions, regions[1:]))):
        raise ValueError("局部区间须在片段内，按编号递增且不能重复")
    if (not isinstance(hints, (list, tuple))
            or any(type(t) is not float or not start < t < end for t in hints)
            or any(a >= b for a, b in zip(hints, hints[1:]))):
        raise ValueError("源键提示须在片段内部且严格递增")
    if hints and 32*(count+len(regions)*((1 << depth)-1))+2*len(hints)+1 > _MAX_SAMPLES:
        raise ValueError("候选与独立中点合计超出单片段预算")
    dense = set(regions)
    probes = {end}
    for i in range(count):
        steps = 16 << depth if i in dense else 16
        # 各段只取左端，避免密度变化时重复计入边界，也不累加浮点步长。
        probes.update(start+i/8+j/(steps*8) for j in range(steps))
    if not probes.isdisjoint(hints):
        raise ValueError("新增提示与原候选重复")
    probes.update(hints)
    # 提示可能占用旧半格，也可能使原半格消失。必须按新的候选重新计算所有中点。
    ordered = sorted(probes)
    grid = [ordered[0]]
    for a, b in zip(ordered, ordered[1:]):
        mid = (a+b)/2
        if not a < mid < b:
            raise ValueError("无法区分独立时刻与候选")
        grid.extend((mid, b))
    if hints and any(_FLOAT.unpack(_FLOAT.pack(t))[0] != t for t in grid):
        raise ValueError("单精度源时钟无法精确表示提示或独立中点")
    return grid, probes


def times(start, end, regions, depth, *, hints=()):
    """按源场景帧合并局部候选、额外提示和重新划分的独立中点。"""
    return _grid(start, end, regions, depth, hints)[0]


def readings(src, dst, start, end, *, regions, depth, hints=(), audit=None, sections=None):
    """复核两端完整时序。加密区无独立时刻时 dense_only 为 None。"""
    measured, probes = _grid(start, end, regions, depth, hints)
    grid = measured if audit is None else audit
    held = set(measured[1::2])
    size = len(grid)
    subsets = dict(on_grid=[i for i, t in enumerate(grid) if t*8 % 1 == 0],
                   probes=[i for i, t in enumerate(grid) if t in probes],
                   held_out=[i for i, t in enumerate(grid) if t in held],
                   legacy=[i for i, t in enumerate(grid) if t*256 % 1 == 0])
    if audit is not None:
        if not set(measured) < set(grid):
            raise ValueError("外部复核须额外覆盖候选和独立中点之外的时刻")
        subsets["unseen"] = [i for i, t in enumerate(grid) if t not in probes and t not in held]
    if regions:
        dense = set(regions)
        subsets["dense_only"] = [i for i in subsets["held_out"] if int((grid[i]-start)*8) in dense]
    if hints:
        extra = set(hints)
        subsets["hinted"] = [i for i, t in enumerate(grid) if t in extra]
        near = {measured[i] for i in range(1, len(measured), 2)
                if measured[i-1] in extra or measured[i+1] in extra}
        subsets["near_hints"] = [i for i in subsets["held_out"] if grid[i] in near]
    if sections:
        for name, timeset in sections.items():
            if not timeset or name in subsets or name == "all" or not set(timeset) <= set(grid):
                raise ValueError("附加对照组名称重复、为空或包含未实测的帧")
            subsets[name] = [i for i, t in enumerate(grid) if t in timeset]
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


def _product(q, p):
    # 用标量积和向量积独立重算相对姿势。输入来自源快照。
    a, *v = q
    b, *w = p
    real = a*b-sum(x*y for x, y in zip(v, w))
    return _source._clip._unit([real]+[a*w[i]+b*v[i]+v[i-2]*w[i-1]-w[i-2]*v[i-1] for i in range(3)])


def _residual(snap, rest, left, right, row):
    # 只读取两侧保留键的实测姿势。插值距离以时间计，不能用非均匀网格的下标代替。
    t = (row["frame"]-left["frame"])/(right["frame"]-left["frame"])
    root = _source._lerp(left["root"], right["root"], t)
    shift = _source._clip._difference(root, rest["Root"]["head"])
    shape = left["shape"]+t*(right["shape"]-left["shape"])
    rotation = {"Root": (1., 0., 0., 0.)}
    position, angle = dist(root, row["root"]), 0.
    offsets = {}
    for name in sorted(rest, key=lambda n: rest[n].get("parent") == "Tip"):
        bone = rest[name]
        child = bone.get("parent") == "Tip"
        if name != "Root":
            a, b = (_source._quat(x["pose"][name]) for x in (left, right))
            if child:
                parents = [_source._quat(x["pose"]["Tip"]) for x in (left, right)]
                a, b = [_product([p[0], *(-v for v in p[1:])], q) for p, q in zip(parents, (a, b))]
            b, _ = _source._arc(a, b)
            rotation[name] = _source._clip._unit(_source._lerp(a, b, t))
            if child:
                rotation[name] = _product(rotation["Tip"], rotation[name])
                axis = _source._clip._difference(bone["head"], rest["Tip"]["head"])
                offsets[name] = _source._clip._difference(_source._turn(rotation["Tip"], axis), axis)
        actual = row["pose"][name]
        angle = max(angle, 2*_source._arc(rotation[name], _source._quat(actual))[1])
        axis = _source._clip._difference(bone["tail"], bone["head"])
        direction = _source._turn(rotation[name], axis)
        tail = [x+y+z for x, y, z in zip(bone["head"], shift, direction, strict=True)]
        if child:
            tail = [v+d for v, d in zip(tail, offsets[name])]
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
                vertex[i] += weight*(head[i]+delta[i]+(offsets[name][i] if name in offsets else 0.))
        skin = max(skin, dist(vertex, actual))
    return dict(angle_rad=angle, position_m=position*snap["scale"], skin_m=skin*snap["scale"],
                shape=abs(shape-row["shape"]))


def _check_hints(info, probes):
    """按源键和粗网格逐轮二分，校验新增帧列表，已在局部候选中的时刻只算一次。"""
    keys, depth = info["keys"], info["depth"]
    if (type(keys) is not list or type(depth) is not int or not 1 <= depth <= 3
            or len(keys) > len(probes)
            or any(type(t) is not float or t*128 % 1 == 0 or t not in probes for t in keys)
            or any(a >= b for a, b in zip(keys, keys[1:]))):
        raise ValueError("映射源键时刻或邻域深度无效")
    expected = set(keys)
    coarse = {t for t in probes if t*128 % 1 == 0}
    for _ in range(depth-1):
        knots = sorted(coarse | expected)
        expected |= {(a+b)/2 for a, b in zip(knots, knots[1:]) if a in expected or b in expected}
    extra = set(info["frames"])
    if extra != expected-(probes-extra):
        raise ValueError("提示帧与源键邻域不符")


def _errors(snapshot, adaptive):
    rows, stats = snapshot["samples"], adaptive["stats"]
    _variant._scaled._validate(snapshot)
    start, end = int(rows[0]["frame"]), int(rows[-1]["frame"])
    hints = ()
    if "hints" in stats:
        hints, limit = stats["hints"]["frames"], stats["hints"]["limit"]
        if type(hints) is not list or type(limit) is not int or not len(rows) <= limit <= _MAX_SAMPLES:
            raise ValueError("源键提示列表或总采样预算无效")
    if (end-start)*256+1 > len(rows):
        raise ValueError("源时刻数量不足")
    grid, probes = _grid(start, end, **stats["local"], hints=hints)
    if [r["frame"] for r in rows] != grid:
        raise ValueError("独立复核未覆盖完整源网格")
    if "hints" in stats:
        _check_hints(stats["hints"], probes)
    rest = {bone["name"]: bone for bone in snapshot["bones"]}
    if (len(snapshot["bones"]) != 3 or adaptive["root"] != "Root"
            or {k: v["parent"] for k, v in rest.items()} != {"Root": None, "Tip": "Root", "Side": "Root"}
            or len(snapshot["vertices"]) != 6 or any(not w.keys() <= rest.keys() or min(w.values()) < 0
                or abs(_source._finite(sum(w.values()))-1) > 1e-6 for w in snapshot["weights"])):
        raise ValueError("独立复核须使用三骨、六顶点和归一化权重的原始样本")
    extra = [_source._finite(r["frame"]) for r in adaptive["samples"]]
    candidates = {t for t in probes if t*8 % 1}
    if (extra != sorted(set(extra)) or not set(extra) <= candidates
            or type(stats["inserted"]) is not int or len(extra) != stats["inserted"]
            or type(stats["probes"]) is not int or len(probes) != stats["probes"]):
        raise ValueError("新增时刻与候选网格不符，不能使用独立半格作为键")
    if "max_keys" in adaptive["options"]:
        budget = adaptive["options"]["max_keys"]
        if type(budget) is not int or not len(extra) <= budget <= 256:
            raise ValueError("补采时刻超出新增键预算")
    keep = set(extra)
    keys = [r for r in rows if r["frame"]*8 % 1 == 0 or r["frame"] in keep]
    errors = {}
    i = 0
    for row in rows:
        if row["frame"] in probes:
            continue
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
