"""用独立源快照复算半格和新增邻点，重建只读取实测姿势及保留时刻。"""

from bisect import bisect_left
from importlib.util import module_from_spec, spec_from_file_location
from math import floor, sqrt
from pathlib import Path


_spec = spec_from_file_location("exchange_local_metrics", Path(__file__).with_name("exchange_local_metrics.py"))
_local = module_from_spec(_spec)
_spec.loader.exec_module(_local)
_finite = _local._source._finite


def _single(t):
    return _local._FLOAT.unpack(_local._FLOAT.pack(t))[0]


def _schedule(start, end, adaptive):
    stats, options = adaptive["stats"], adaptive["options"]
    info, detail = stats["neighbors"], stats["hints"]
    grid, probes = _local._grid(start, end, **stats["local"], hints=detail["frames"])
    _local._check_hints(detail, probes)
    original = {start+i/8 for i in range((end-start)*8+1)}
    seed = info["seed"]
    if (type(seed) is not list or any(type(t) is not float for t in seed)
            or seed != sorted(set(seed)) or not set(seed) <= probes-original):
        raise ValueError("初选补采时刻重复或不属于原候选")
    # 三档都沿用最初的采样范围。剔除削减的键时也保留其两侧读数。
    # 独立以 1/131072 源帧列出整数偏移，包含距中心 1.75/32768 的读数。
    neighbors = {t+sign*j/131072 for t in original.union(seed) for sign in (-1, 1)
                 for j in (4, 7, 12, 16, 20, 24, 32, 40)
                 if start < t+sign*j/131072 < end} - set(grid)
    total = len(grid)+len(neighbors)
    if (not neighbors or type(detail["limit"]) is not int or not total <= detail["limit"] <= _local._MAX_SAMPLES
            or any(_single(t) != t for t in neighbors)):
        raise ValueError("邻点预算不足或时间精度不符")
    selected = [_finite(row["frame"]) for row in adaptive["samples"]]
    added = sorted(set(selected)-set(seed))
    removed = len(set(seed)-set(selected))
    mode = info["mode"]
    if (mode not in ("AUDIT", "PRUNE", "CORRECT") or mode != options["neighbors"]
            or selected != sorted(set(selected)) or not set(added) <= neighbors
            or not set(seed).intersection(detail["keys"]) <= set(selected)
            or info["added"] != added or (mode != "CORRECT" and added) or (mode == "AUDIT" and removed)
            or type(options["max_keys"]) is not int or not max(len(seed), len(selected)) <= options["max_keys"] <= 256):
        raise ValueError("削减或邻键修正时刻超出允许范围")
    for data, key, expected in ((stats, "baseline", len(original)), (stats, "probes", len(probes)),
                                (stats, "inserted", len(selected)), (info, "total", total), (info, "removed", removed)):
        if type(data[key]) is not int or data[key] != expected:
            raise ValueError("补采或求值计数异常 "+key)
    return sorted(original.union(selected)), grid, sorted(neighbors)


def _timed(keys, source, target):
    start = keys[0]
    origin, step = start/source*target, target/(source*8)
    requested = [t/source*target if t*8 % 1 else origin+(t-start)*8*step for t in keys]
    stored = list(map(_single, requested))
    if (any(abs(a-b) > .0001 for a, b in zip(stored, requested))
            or any(b-a <= .0001 for a, b in zip(stored, stored[1:]))):
        raise ValueError("校时后原键和补采键间隔过小")
    return stored


def _evaluate(snapshot, rest, rows, keys, frames, times, ratio=None):
    # frames 为源时刻或接收端实存时刻。只替换插值自变量，姿势和顶点均来自源端。
    endpoints = [dict(rows[key], frame=t) for key, t in zip(keys, frames, strict=True)]
    errors = {}
    for t in times:
        x = t
        if ratio is not None:
            requested = t*ratio
            whole = floor(requested)
            x = _single(whole+_single(requested-whole))
        i = max(1, min(len(frames)-1, bisect_left(frames, x)))
        if ratio is not None:
            closest = min((frames[i-1], frames[i]), key=lambda y: abs(y-x))
            if abs(x-closest) <= .0001:
                x = closest
        errors[t] = _local._residual(snapshot, rest, endpoints[i-1], endpoints[i], dict(rows[t], frame=x))
    return errors


def _check(errors, record, options, *, independent):
    if (type(record["count"]) is not int or record["count"] != len(errors)
            or record["peak"].keys() != _local._EPS.keys()
            or record["frames" if independent else "rms"].keys() != _local._EPS.keys()):
        raise ValueError("复核时刻数或指标不符")
    peak, frames = {}, {}
    for key, eps in _local._EPS.items():
        frames[key] = max(errors, key=lambda t: _finite(errors[t][key]))
        peak[key] = errors[frames[key]][key]
        reported = _finite(record["peak"][key])
        if _finite(options[key]) <= 0 or reported < 0 or abs(peak[key]-reported) > eps:
            raise ValueError("复算峰值超出误差范围 "+key)
        if independent:
            at = _finite(record["frames"][key])
            if at not in errors or abs(errors[at][key]-peak[key]) > eps:
                raise ValueError("原独立中点峰值帧不符 "+key)
    within = all(peak[k] <= options[k] for k in peak)
    if record["within"] is not within or within != all(record["peak"][k] <= options[k] for k in peak):
        raise ValueError("残差通过状态不符")
    report = dict(count=len(errors), peak=peak, frames=frames, within=within)
    if not independent:
        report["rms"] = {k: sqrt(sum(e[k]**2 for e in errors.values())/len(errors)) for k in peak}
        for k, v in report["rms"].items():
            given = _finite(record["rms"][k])
            if given < 0 or abs(given-v) > _local._EPS[k]:
                raise ValueError("邻点均方根不符 "+k)
    return report


def check_model(snapshot, adaptive):
    """原独立中点用源时间连续插值。邻点按目标时钟和近键取值模型重建。"""
    try:
        _local._variant._scaled._validate(snapshot)
        rest = {bone["name"]: bone for bone in snapshot["bones"]}
        if (adaptive["root"] != "Root" or len(rest) != len(snapshot["bones"])
                or {k: b["parent"] for k, b in rest.items()} != {"Root": None, "Tip": "Root", "Side": "Root"}
                or len(snapshot["vertices"]) != 6 or any(not w.keys() <= rest.keys() or min(w.values()) < 0
                    or abs(_finite(sum(w.values()))-1) > 1e-6 for w in snapshot["weights"])):
            raise ValueError("源骨架或权重不符")
        samples = snapshot["samples"]
        rows = {row["frame"]: row for row in samples}
        start, end = int(samples[0]["frame"]), int(samples[-1]["frame"])
        if (start != samples[0]["frame"] or end != samples[-1]["frame"] or list(rows) != sorted(rows)
                or len(rows) != len(samples) or not 0 < end-start <= 128):
            raise ValueError("源复读区间无效或帧序异常")
        keys, grid, neighbors = _schedule(start, end, adaptive)
        if not set(grid).union(neighbors) <= rows.keys():
            raise ValueError("缺少原候选、中点或邻点")
        for t in grid+neighbors:
            row = rows[t]
            if _finite(row.get("evaluated_frame", t)) != t or row["pose"].keys() != rest.keys():
                raise ValueError("实际源时刻或姿势骨集合不符")
            for bone in row["pose"].values():
                _local._variant._bone(bone, snapshot["scale"])
        stats, options = adaptive["stats"], adaptive["options"]
        info = stats["neighbors"]
        target = _finite(info["target_rate"])
        source = _finite(snapshot["fps"])/_finite(snapshot["fps_base"])
        if min(target, source) <= 0:
            raise ValueError("时钟无效")
        stored = _timed(keys, source, target)
        # 目标近键区重叠时，任一端均可能被直接取值。用前键姿势重建后键的形变。
        added = set(info["added"])
        for i, (a, b) in enumerate(zip(keys, keys[1:])):
            if stored[i+1]-stored[i] <= .0002 and (a in added or b in added):
                jump = _local._residual(snapshot, rest, rows[a], rows[b], dict(rows[b], frame=a))
                if any(_finite(jump[k]) > _finite(options[k])+eps for k, eps in _local._EPS.items()):
                    raise ValueError("修正键与邻键取值范围重叠，平台形变差超过容限")
        held = _evaluate(snapshot, rest, rows, keys, keys, grid[1::2])
        near = _evaluate(snapshot, rest, rows, keys, stored, neighbors, target/source)
        probes = _evaluate(snapshot, rest, rows, keys, keys, grid[::2])
        for k, eps in _local._EPS.items():
            peak = max(_finite(e[k]) for e in probes.values())
            given = _finite(stats["after"][k])
            if not 0 <= given <= _finite(options[k]) or abs(peak-given) > eps:
                raise ValueError("原候选残差峰值不符 "+k)
        return dict(total=len(grid)+len(near),
                    independent=_check(held, stats["independent"], options, independent=True),
                    neighbors=_check(near, info, options, independent=False))
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("源姿势、时钟或补采回执不完整") from exc
