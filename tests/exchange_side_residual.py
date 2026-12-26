"""用独立源快照复算原中点、邻域及预留检查点，重建只读取实测姿势及保留时刻。"""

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


def value_times(adaptive):
    """只返回换值键的写入位置与实测来源。其余位置的键值取自该位置本身。"""
    info = adaptive["stats"]["neighbors"]
    if info["mode"] not in ("EDGE", "WINDOW"):
        if "shifts" in info or "limit" in info:
            raise ValueError("旧档不能带换值回执")
        return {}
    pairs, limit = info.get("shifts"), info.get("limit")
    if (type(limit) is not int or not len(adaptive["samples"]) <= limit <= adaptive["options"]["max_keys"]
            or type(pairs) is not list or len(pairs) > limit):
        raise ValueError("换值回执缺失或超出选择档键数")
    rows = {row["frame"]: row for row in adaptive["samples"]}
    result = {}
    for pair in pairs:
        if type(pair) is not list or len(pair) != 2 or any(type(t) is not float for t in pair):
            raise ValueError("换值位置或来源格式无效")
        key, origin = map(_finite, pair)
        if key == origin or key in result or origin in result.values():
            raise ValueError("换值时刻重复")
        if key not in rows or origin not in rows or dict(rows[key], frame=origin) != rows[origin]:
            raise ValueError("换值键与伴随键的交接读数不一致")
        result[key] = origin
    if list(result) != sorted(result):
        raise ValueError("换值键未按写入时刻排序")
    return result


def _edges(spans, eligible, probes, previous):
    """从原中点两侧分别取样，独立推导允许的换值对及其两个保护键。"""
    times, pairs = set(), {}
    for c, mid in spans:
        if c not in eligible:
            continue
        other = 2*mid-c
        sign = 1 if c < mid else -1
        # 以四分之一步为单位列出中点两侧的偏移，另加距中心 2.75 步的边缘内点。
        offsets = [c+sign*11/131072]
        for j in (8, 9, 11, 12, 13):
            u, v = mid-sign*j/131072, mid+sign*j/131072
            offsets.extend((u, v))
            if other in probes and other*8 % 1 and sign*(u-c) > 0:
                pairs[v, other] = (u, c)
        times.update(t for t in offsets if min(c, other) < t < max(c, other)
                     and _single(t) == t and t*65536 % 2 != 1 and t*262144 % 2 != 1)
    return times-previous, pairs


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
    # 各档都沿用最初的采样范围。剔除削减的键时也保留其两侧读数。
    # 独立以 1/131072 源帧列出整数偏移，包含距中心 1.75/32768 的读数。
    centers = original.union(seed)
    neighbors = {t+sign*j/131072 for t in centers for sign in (-1, 1)
                 for j in (4, 7, 12, 16, 20, 24, 32, 40)
                 if start < t+sign*j/131072 < end} - set(grid)
    mode = info["mode"]
    guarded = mode in ("PROTECT", "SELECT", "EDGE", "WINDOW")
    reserved, bridges, extra = set(), set(), set()
    edges, pairs = set(), {}
    if guarded:
        # 多个相邻中心命中同一时刻时，优先保留给复核。neighbors 已排除原候选和中点。
        reserved = {t+sign*3/32768 for t in centers for sign in (-1, 1)}.intersection(neighbors)
        # 从原网格的每个中点反查两端的中心。只计入旧网格与固定偏移以外的时刻。
        spans = [(t, mid) for a, mid, b in zip(grid[:-1:2], grid[1::2], grid[2::2], strict=True)
                 for t in (a, b) if t in centers and abs(mid-t) <= 10/32768]
        bridges = {t+.75*(mid-t) for t, mid in spans} - set(grid) - neighbors
        neighbors.update(bridges)
        if mode in ("SELECT", "EDGE", "WINDOW"):
            # 从八倍键或初选保留的源动作键出发，严格止于中点之前，绝对奇半步留给复读。
            eligible = original | set(seed).intersection(detail["keys"])
            for t, mid in spans:
                if t not in eligible:
                    continue
                for j in (9, 13, 15, 17):
                    x = t+j/131072 if t < mid else t-j/131072
                    if min(t, mid) < x < max(t, mid) and _single(x) == x and x*65536 % 2 != 1:
                        extra.add(x)
            extra.difference_update(grid, neighbors)
            neighbors.update(extra)
            if mode in ("EDGE", "WINDOW"):
                edges, pairs = _edges(spans, eligible, probes, set(grid) | neighbors)
                neighbors.update(edges)
    total = len(grid)+len(neighbors)
    if (not neighbors or type(detail["limit"]) is not int or not total <= detail["limit"] <= _local._MAX_SAMPLES
            or any(_single(t) != t for t in neighbors)):
        raise ValueError("邻点预算不足或时间精度不符")
    selected = [_finite(row["frame"]) for row in adaptive["samples"]]
    added = sorted(set(selected)-set(seed))
    removed = len(set(seed)-set(selected))
    shifts = value_times(adaptive)
    companions = set(shifts.values())
    if mode == "WINDOW":
        windows = info["windows"]
        if len(windows) > 16 or windows != sorted(windows):
            raise ValueError("窗口数量或顺序无效")
        directions = set()
        for c, factor in windows:
            sign = 1 if factor > 0 else -1
            if (abs(factor) not in (.5, 1., 2.) or c not in eligible or c not in original.union(selected)
                    or (c, sign) in directions):
                raise ValueError("平台中心或宽度无效")
            directions.add((c, sign))
            candidates = [m for t, m in spans if t == c and sign*(m-c) > .0001*abs(factor)]
            if len(candidates) != 1:
                raise ValueError("平台跨越中点")
            end = 2*candidates[0]-c
            if any(min(c, end) < t < max(c, end) for t in selected):
                raise ValueError("平台内仍有补采键")
            companions.add(end)
    for v, origin in shifts.items():
        if (v, origin) not in pairs or v not in added or origin not in selected:
            raise ValueError("换值键、实测来源或伴随键不符")
        u, c = pairs[v, origin]
        if u not in added or u in shifts or c not in original.union(selected):
            raise ValueError("换值键缺少对称保护键或原中心")
    if (mode not in ("AUDIT", "PRUNE", "CORRECT", "PROTECT", "SELECT", "EDGE", "WINDOW") or mode != options["neighbors"]
            or selected != sorted(set(selected)) or not set(added) <= neighbors.union(companions)
            or not set(seed).intersection(detail["keys"]) <= set(selected)
            or info["added"] != added or (mode in ("AUDIT", "PRUNE") and added) or (mode == "AUDIT" and removed)
            or type(options["max_keys"]) is not int or not max(len(seed), len(selected)) <= options["max_keys"] <= 256):
        raise ValueError("削减或邻键修正时刻超出允许范围")
    if guarded != ("guard" in info):
        raise ValueError("中点保护回执与模式不符")
    if guarded and (not reserved or not reserved.isdisjoint(selected)):
        raise ValueError("缺少独立复核点或将其用作补采键")
    for data, key, expected in ((stats, "baseline", len(original)), (stats, "probes", len(probes)),
                                (stats, "inserted", len(selected)), (info, "count", len(neighbors)),
                                (info, "total", total), (info, "removed", removed)):
        if type(data[key]) is not int or data[key] != expected:
            raise ValueError("补采或求值计数异常 "+key)
    return sorted(original.union(selected)), grid, sorted(neighbors), reserved, bridges, extra, edges


def holdout_times(start, end, adaptive):
    """按保护档的初选时刻重建独立点，供各档在相同的接收帧集合上比较。"""
    reserved = _schedule(start, end, adaptive)[3]
    if not reserved:
        raise ValueError("请用保护档重建独立复核点")
    return reserved


def bridge_times(start, end, adaptive):
    """保护档在窄区间另取的桥接时刻，剔除已计费的读数。"""
    return _schedule(start, end, adaptive)[4]


def selection_times(start, end, adaptive):
    """仅返回 SELECT 档在旧候选、邻点和桥接读数之外增加的时刻。"""
    return _schedule(start, end, adaptive)[5]


def edge_times(start, end, adaptive):
    """仅返回 EDGE 比 SELECT 额外计费的源端时刻，包括未被选作键的读数。"""
    return _schedule(start, end, adaptive)[6]


def _timed(keys, source, target):
    start = keys[0]
    origin, step = start/source*target, target/(source*8)
    requested = [t/source*target if t*8 % 1 else origin+(t-start)*8*step for t in keys]
    stored = list(map(_single, requested))
    if (any(abs(a-b) > .0001 for a, b in zip(stored, requested))
            or any(b-a <= .0001 for a, b in zip(stored, stored[1:]))):
        raise ValueError("校时后原键和补采键间隔过小")
    return stored


def window_ranges(adaptive, source):
    """在本批源场景的浮点时钟中寻找平台最后一个可表示时刻。"""
    result = []
    info = adaptive["stats"]["neighbors"]
    ratio = info["target_rate"]/source
    for c, factor in info.get("windows", []):
        tick = 2.**(int(c).bit_length()-24)
        edge = c+int(.0001*factor/tick)*tick
        q = edge*ratio
        last = _single(int(q)+_single(q-int(q)))
        center = _single(c/source*info["target_rate"])
        if abs(last-center) <= .0001:
            raise ValueError("窗口未超出接收直接取键范围")
        result.append([min(last, center), max(last, center), center])
    return sorted(result)


def _evaluate(snapshot, rest, rows, keys, frames, times, ratio=None, *, key_rows=None, windows=()):
    # 只替换插值端点。即使在换值键本身，真值也须取自原位置的实测姿势与顶点。
    readings = rows if key_rows is None else key_rows
    endpoints = [dict(readings[key], frame=t) for key, t in zip(keys, frames, strict=True)]
    errors = {}
    for t in times:
        x = t
        if ratio is not None:
            requested = t*ratio
            whole = floor(requested)
            x = _single(whole+_single(requested-whole))
            for low, high, anchor in windows:
                if low <= x <= high:
                    x = anchor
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


def _guard(snapshot, rest, rows, keys, stored, held, reserved, source, target, adaptive, key_rows):
    """每个原中点按两种时钟与初选比较，防止新的局部超差被别处的峰值掩盖。"""
    info, options = adaptive["stats"]["neighbors"], adaptive["options"]
    guard = info["guard"]
    if (guard.keys() != {"before", "after", "holdout"}
            or any(r.keys() != {"count", "peak", "rms", "within"} for r in guard.values())):
        raise ValueError("保护档回执字段不符")
    centers = sorted([t for t in keys if t*8 % 1 == 0]+info["seed"])
    initial = _evaluate(snapshot, rest, rows, centers, centers, held)
    before = _evaluate(snapshot, rest, rows, centers, _timed(centers, source, target), held, target/source)
    after = _evaluate(snapshot, rest, rows, keys, stored, held, target/source, key_rows=key_rows)
    for prior, final in ((initial, held), (before, after)):
        for t in held:
            for k, eps in _local._EPS.items():
                if _finite(final[t][k]) > max(_finite(prior[t][k]), _finite(options[k]))+eps:
                    raise ValueError(f"原中点误差超过保护上限 {t} {k}")
    return {name: _check(errors, guard[name], options, independent=False)
            for name, errors in (("before", before), ("after", after), ("holdout", reserved))}


def check_model(snapshot, adaptive):
    """原中点检查源时间连续插值。保护档再按接收时钟复算原中点与独立复核点。"""
    try:
        _local._variant._scaled._validate(snapshot)
        rest = {bone["name"]: bone for bone in snapshot["bones"]}
        if (adaptive["root"] != "Root" or len(rest) != len(snapshot["bones"])
                or {k: b["parent"] for k, b in rest.items()} not in ({"Root": None, "Tip": "Root", "Side": "Root"},
                                                                          {"Root": None, "Tip": "Root", "Side": "Tip"})
                or len(snapshot["vertices"]) != 6 or any(not w.keys() <= rest.keys() or min(w.values()) < 0
                    or abs(_finite(sum(w.values()))-1) > 1e-6 for w in snapshot["weights"])):
            raise ValueError("源骨架或权重不符")
        samples = snapshot["samples"]
        rows = {row["frame"]: row for row in samples}
        start, end = int(samples[0]["frame"]), int(samples[-1]["frame"])
        if (start != samples[0]["frame"] or end != samples[-1]["frame"] or list(rows) != sorted(rows)
                or len(rows) != len(samples) or not 0 < end-start <= 128):
            raise ValueError("源复读区间无效或帧序异常")
        keys, grid, neighbors, reserved, *_ = _schedule(start, end, adaptive)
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
        shifts = value_times(adaptive)
        key_rows = {t: dict(rows[shifts.get(t, t)], frame=t) for t in keys}
        # 目标近键区重叠时，任一端均可能被直接取值。用前键姿势重建后键的形变。
        added = set(info["added"])
        for i, (a, b) in enumerate(zip(keys, keys[1:])):
            if stored[i+1]-stored[i] <= .0002 and (a in added or b in added):
                jump = _local._residual(snapshot, rest, key_rows[a], key_rows[b], dict(key_rows[b], frame=a))
                if any(_finite(jump[k]) > _finite(options[k])+eps for k, eps in _local._EPS.items()):
                    raise ValueError("修正键与邻键取值范围重叠，平台形变差超过容限")
        held = _evaluate(snapshot, rest, rows, keys, keys, grid[1::2], key_rows=key_rows)
        near = _evaluate(snapshot, rest, rows, keys, stored, neighbors, target/source,
                         key_rows=key_rows, windows=window_ranges(adaptive, source))
        probes = _evaluate(snapshot, rest, rows, keys, keys, grid[::2], key_rows=key_rows)
        for k, eps in _local._EPS.items():
            peak = max(_finite(e[k]) for e in probes.values())
            given = _finite(stats["after"][k])
            if not 0 <= given <= _finite(options[k]) or abs(peak-given) > eps:
                raise ValueError("原候选残差峰值不符 "+k)
        report = dict(total=len(grid)+len(near),
                      independent=_check(held, stats["independent"], options, independent=True),
                      neighbors=_check(near, info, options, independent=False))
        if reserved:
            held_out = {t: near[t] for t in sorted(reserved)}
            report["guard"] = _guard(snapshot, rest, rows, keys, stored, held, held_out, source, target, adaptive,
                                     key_rows)
        return report
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("源姿势、时钟或补采回执不完整") from exc
