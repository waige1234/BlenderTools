"""源姿势补采的选档、预算和单片段交接。交接不携带网格或整条探测轨迹。"""

from math import hypot, isfinite, pi

from ._core import QueryError, checked
from ._exchange_bundle import valid_name
from ._keyframe_values import _single
from ._plans import digest
from ._queries import _invalid
from ._source_refine import refine
from ._source_samples import capture, capture_extra
from . import _platform_risk, _source_hints, _source_local, _source_neighbors

_STRIDE = 16
_LIMITS = dict(angle_rad=pi, position_m=1e6, skin_m=1e6, shape=10.)


def _number(value):
    return type(value) in (int, float) and -1e30 <= value <= 1e30 and isfinite(value)


def _options(row):
    return (type(row) is dict and row.keys()-{"neighbors"} == _LIMITS.keys() | {"max_keys"}
            and ("neighbors" not in row or row["neighbors"] in _source_neighbors.MODES)
            and type(row["max_keys"]) is int and 0 <= row["max_keys"] <= 256
            and all(_number(row[k]) and 1e-6 <= row[k] <= limit for k, limit in _LIMITS.items()))


def profiles(value, subdivisions):
    modes = _source_neighbors.MODES
    if (subdivisions != 8 or type(value) is not dict or not 1 <= len(value) <= len(modes)
            or not all(valid_name(name) and _options(row) for name, row in value.items())
            or len(value) > 4 and {p.get("neighbors") for p in value.values()} != set(modes[:len(value)])
            or len({name.lower() for name in value}) != len(value)):
        _invalid("adaptive", "须配合 subdivisions=8 提供 1 至 4 档或完整五档、六档或七档邻键对照，逐档指定 angle_rad、position_m、"
                 "skin_m、shape 的正容限及 0 至 256 的整数 max_keys")
    if any("neighbors" in row for row in value.values()):
        first = next(iter(value.values()))
        if any("neighbors" not in row or any(row[k] != first[k] for k in (*_LIMITS, "max_keys"))
               for row in value.values()):
            _invalid("adaptive", "对照邻键时各档均须指定 neighbors 并共用容限与键数预算")
    return {name: row.copy() for name, row in value.items()}


def _neighbours(keys, depth):
    """仅细分含映射键的 1/128 小段。两键间的公共子段只处理一次。"""
    cells = {}
    for t in checked(keys):
        cells.setdefault(int(t*128), []).append(t)
    steps = 1 << (depth-1)
    frames = []
    for i, group in checked(cells.items()):
        bounds = [i/128, *group, (i+1)/128]
        for a, b in zip(bounds, bounds[1:]):
            frames.extend(a+(b-a)*j/steps for j in range(1, steps))
            if b != bounds[-1]:
                frames.append(b)
    return frames


def _hint_times(rig, mesh, plan, clip, *, anchors=None):
    depth = plan["key_depth"]
    keys, info = _source_hints.mapping(rig, mesh, plan, clip, anchors=anchors) if depth else (
        [], dict(count=0, pose=0, shape=0, examples=[]))
    frames = _neighbours(keys, depth) if keys else []
    minimum = (clip["end"]-clip["start"])*256+1+2*len(frames)
    if plan.get("adaptive"):
        options = next(iter(plan["adaptive"].values()))
        if "neighbors" in options:
            # 初选前未知去重后的额外时刻数。单列上界，不把预留量当成最低费用。
            modes = {p["neighbors"] for p in plan["adaptive"].values()}
            offsets = 26 if "SELECT" in modes else 18 if "PROTECT" in modes else 16
            if modes.intersection(("EDGE", "WINDOW")):
                from ._source_edge import RESERVE
                offsets = RESERVE
            info["neighbor_reserve"] = offsets*((clip["end"]-clip["start"])*8+options["max_keys"])
    return keys, frames, dict(info, minimum_samples=minimum)


def review_budget(rig, mesh, plan):
    """预检只看键时刻，不切帧。三点曲率可能使最终开销高于下限。"""
    for clip in plan["clips"]:
        anchors = {} if any(p.get("neighbors") in _source_neighbors.GUARDED
                            for p in plan.get("adaptive", {}).values()) else None
        _, hints, info = _hint_times(rig, mesh, plan, clip, anchors=anchors)
        if anchors is not None:
            report = _platform_risk.preflight(clip, hints, anchors)
            clip["timing_risk"]["platform"] = report
            if report["warnings"]:
                plan["warnings"] = sorted(set(plan.get("warnings", [])) | set(report["warnings"]))
                if plan.get("status") == "CLEAR":
                    plan["status"] = "REVIEW"
        clip["key_hints"] = info
        if info["minimum_samples"] > plan["sample_limit"] and "SOURCE_SAMPLE_LIMIT" not in plan["blockers"]:
            plan["blockers"].append("SOURCE_SAMPLE_LIMIT")


def _local_grid(bpy, scene, layer, rig, mesh, plan, clip, ref, coarse):
    depth = plan["local_depth"]
    regions = _source_local.regions(ref, coarse, plan["adaptive"].values())
    active = set(regions)
    strides = [_STRIDE << (depth if i in active else 0) for i in range((clip["end"]-clip["start"])*8)]
    limit = plan.get("sample_limit", 32769)
    detail, hints = None, []
    if plan.get("key_depth"):
        keys, frames, info = _hint_times(rig, mesh, plan, clip)
        if info != clip["key_hints"]:
            raise QueryError("STALE_PLAN", "源键提示与预检不一致")
        hints = _additional(frames, clip["start"], strides)
        detail = dict(depth=plan["key_depth"], keys=keys, frames=hints, limit=limit)
    total = 2*(sum(strides)+len(hints))+1
    if total > limit:
        raise QueryError("SOURCE_SAMPLE_LIMIT", "局部探测与独立复核超过单段时刻上限",
                         clip=clip["name"], samples=total, limit=limit)
    candidates, independent = _source_local.timeline(clip["start"], strides, hints)
    extra = sorted(t for t in candidates+independent if t*128 % 1)
    kwargs = dict(irregular=True) if hints else {}
    added = capture_extra(bpy, scene, layer, rig, mesh, clip, extra, ref, len(coarse), **kwargs)
    rows = sorted(coarse+added, key=lambda r: r["frame"])
    return rows[::2], rows[1::2], strides, dict(depth=depth, regions=regions), detail


def _additional(frames, start, strides):
    return [t for t in checked(frames) if t*8*strides[int((t-start)*8)] % 1]


def _side_grid(bpy, scene, layer, rig, mesh, clip, ref, probes, held, seed, detail, modes):
    args = (clip["start"], clip["end"], seed, [r["frame"] for r in probes], [r["frame"] for r in held])
    frames = _source_neighbors.grid(*args)
    extra, holdout, search, edge = set(), set(), set(), set()
    if modes.intersection(_source_neighbors.GUARDED):
        extra, holdout = _source_neighbors.partition(*args, frames)
        frames = sorted(frames+list(extra))
        if modes.intersection(("SELECT", "EDGE", "WINDOW")):
            search = _source_neighbors.selection_grid(*args, frames, detail["keys"])
            frames = sorted(frames+list(search))
        if modes.intersection(("EDGE", "WINDOW")):
            from ._source_edge import edge_grid
            edge = edge_grid(*args, frames, detail["keys"])
            frames = sorted(frames+list(edge))
    used = len(probes)+len(held)
    limit = detail["limit"]
    if used+len(frames) > limit:
        raise QueryError("SOURCE_SAMPLE_LIMIT", "初选后邻键读数超过片段预算，未写文件",
                         clip=clip["name"], samples=used+len(frames), limit=limit)
    rows = capture_extra(bpy, scene, layer, rig, mesh, clip, frames, ref, used, irregular=True) if frames else []
    extended = [r for r in rows if r["frame"] not in edge]
    full = [r for r in extended if r["frame"] not in search]
    return [r for r in full if r["frame"] not in extra], full, extended, rows, holdout, search, edge


def collect(bpy, scene, layer, rig, mesh, plan, *, platform_risks=None):
    """在原时钟逐段求值。各档复用公共读数，额外邻点也计入同一总预算。"""
    outputs = {label: {} for label in plan["adaptive"]}
    modes = {p.get("neighbors") for p in plan["adaptive"].values()}
    count = 0
    for clip in checked(plan["clips"]):
        ref, samples = capture(bpy, scene, layer, rig, mesh, clip, _STRIDE)
        depth = plan.get("local_depth", 0)
        held = []
        if depth:
            samples, held, strides, grid, detail = _local_grid(bpy, scene, layer, rig, mesh, plan, clip, ref, samples)
        root = ref["root"]
        shape = plan["reference"]["shape_animated"]
        if not shape and any(row["shape"] for rows in (samples, held) for row in checked(rows)):
            raise QueryError("UNSUPPORTED_SOURCE", "非零形态须具备已绑定的动画通道")
        seed = None
        ordinary = None
        for label, options in checked(plan["adaptive"].items()):
            if depth:
                if seed is None:
                    indices, initial = _source_local.select(ref, samples, held, strides, options,
                                                            hints=detail["frames"] if detail else ())
                stats = initial.copy()
                stats["local"] = grid
                if detail:
                    stats["hints"] = detail
                if "neighbors" in options:
                    if seed is None:
                        seed = [samples[i]["frame"] for i in indices]
                        sides, full, extended, complete, holdout, search, edge = _side_grid(
                            bpy, scene, layer, rig, mesh, clip, ref, samples, held, seed, detail, modes)
                        if not shape and any(row["shape"] for row in complete):
                            raise QueryError("UNSUPPORTED_SOURCE", "邻键处存在未绑定的非零形态")
                    clock = clip["timing_risk"]
                    mode = options["neighbors"]
                    guarded = mode in _source_neighbors.GUARDED
                    pool = {"WINDOW": complete, "EDGE": complete, "SELECT": extended, "PROTECT": full}.get(mode, sides)
                    comparison = None
                    if (guarded and platform_risks is not None
                            and mode == next(k for k in _source_neighbors.GUARDED if k in modes)):
                        if ordinary is None:
                            # 单独请求保护档时也要能比较普通修正。复用已采集读数，不输出对照动作。
                            alt = dict(options, neighbors="CORRECT")
                            alt_rows = _source_neighbors.select(ref, samples, sides, detail, seed,
                                clock["source_rate"], clock["target_rate"], alt)[0]
                            ordinary = [r["frame"] for r in alt_rows]
                        comparison = (ordinary, platform_risks.setdefault(clip["name"], {}))
                    rows, report, after, triggers = _source_neighbors.select(
                        ref, samples, pool, detail, seed, clock["source_rate"],
                        clock["target_rate"], options, held=held if guarded else None, holdout=holdout,
                        comparison=comparison, search=search, edge=edge,
                        scale=clip.get("scale", 1.),
                        cap=plan["request"].get("component_limits", {}).get(clip["name"])
                        if mode == "WINDOW" and plan.get("request", {}).get("component_limits") else None,
                        pulses=clip.get("corner_ownership", {}).get("pulse_centers", ()))
                    if options["neighbors"] == "CORRECT":
                        ordinary = [r["frame"] for r in rows]
                    kept = sorted([r for r in samples if r["frame"]*8 % 1 == 0]+rows, key=lambda r: r["frame"])
                    review = _source_local._independent(ref, kept, held, range(len(kept)), options)
                    stats.update(neighbors=report, after=after, triggers=triggers, inserted=len(rows), independent=review)
                guard = stats.get("neighbors", {}).get("guard")
                if plan["require_independent"] and (not stats["independent"]["within"]
                        or guard and not (guard["holdout"]["within"] and guard["after"]["within"])):
                    risk = (platform_risks or {}).get(clip["name"])
                    raise QueryError("SOURCE_RESIDUAL", "中点或独立时刻复核超限，未写交换文件",
                                     clip=clip["name"], profile=label, options=options, stats=stats,
                                     **({"platform_risk": risk} if risk else {}))
            else:
                indices, stats = refine(ref, samples, _STRIDE, options)
            if seed is None:
                rows = [samples[i] for i in indices]
            count += len(rows)*(3+4*(len(ref["bones"])-1)+int(shape))
            if count > 32768:
                raise QueryError("SOURCE_BUDGET", "本次交接补采标量键合计超过 32768")
            selected = []
            for row in checked(rows):
                rotations = {k: v for k, v in row["rotations"].items() if k != root}
                selected.append(dict(frame=row["frame"], root=row["root"], rotations=rotations, shape=row["shape"]))
            outputs[label][clip["name"]] = dict(root=root, shape=shape, stride=_STRIDE << depth, options=options,
                                                 stats=stats, samples=selected)
        del samples, held
    return outputs


def attach(handoffs, outputs):
    result = {}
    for label, clips in checked(outputs.items()):
        result[label] = {}
        for name, data in checked(clips.items()):
            meta = dict(handoffs[name]["meta"], adaptive=data)
            if not valid(meta):
                raise QueryError("UNSUPPORTED_SOURCE", "补采结果与源片段不符")
            result[label][name] = dict(meta=meta, digest=digest(meta))
    return result


def _local_stats(data, start, base):
    stats, stride = data["stats"], data["stride"]
    local, review = stats["local"], stats["independent"]
    if (type(local) is not dict or local.keys() != {"depth", "regions"}
            or type(local["depth"]) is not int or local["depth"] not in (1, 2, 3)
            or stride != _STRIDE << local["depth"] or type(local["regions"]) is not list
            or type(review) is not dict or review.keys() != {"count", "peak", "frames", "within"}):
        return False
    regions = local["regions"]
    if (len(regions) >= base or any(type(i) is not int or not 0 <= i < base-1 for i in regions)
            or sorted(set(regions)) != regions):
        return False
    active = set(regions)
    count = (base-1)*_STRIDE+len(active)*(stride-_STRIDE)
    midpoints, hints = None, set()
    if "hints" in stats:
        info = stats["hints"]
        if (type(info) is not dict or info.keys() != {"keys", "frames", "depth", "limit"}
                or type(info["depth"]) is not int or not 1 <= info["depth"] <= 3
                or type(info["limit"]) is not int or not 2*count+1 <= info["limit"] <= 32769
                or type(info["keys"]) is not list or len(info["keys"]) > 16384
                or type(info["frames"]) is not list or len(info["frames"]) > 16384):
            return False
        last = start
        for t in checked(info["keys"]):
            if (type(t) is not float or not last < t < start+(base-1)/8 or not t*128 % 1 or _single(t) != t):
                return False
            last = t
        strides = [stride if i in active else _STRIDE for i in range(base-1)]
        frames = _additional(_neighbours(info["keys"], info["depth"]), start, strides)
        count += len(frames)
        if (2*count+1 > info["limit"] or any(type(t) is not float for t in info["frames"])
                or frames != info["frames"]):
            return False
        candidates, mids = _source_local.timeline(start, strides, frames)
        if any(_single(t) != t for t in checked(candidates+mids)):
            return False
        midpoints, hints = set(mids), set(frames)
    if (2*count+1 > 32769 or type(review["count"]) is not int or review["count"] != count
            or any(type(review[k]) is not dict or review[k].keys() != _LIMITS.keys()
                   for k in ("peak", "frames"))):
        return False
    for k, peak in review["peak"].items():
        t = review["frames"][k]
        if not _number(peak) or peak < 0 or not _number(t) or not start < t < start+(base-1)/8:
            return False
        step = stride if int((t-start)*8) in active else _STRIDE
        if (t not in midpoints if midpoints is not None else (t-start)*16*step % 2 != 1):
            return False
    if review["within"] is not all(v <= data["options"][k] for k, v in review["peak"].items()):
        return False
    return count+1, active, hints


def _stats(stats, base, count, options, probes):
    fields = {"inserted", "baseline", "probes", "triggers", "before", "after", "model"}
    if "local" in stats:
        fields.update(("local", "independent"))
        if "hints" in stats:
            fields.add("hints")
    if "neighbors" in options:
        fields.add("neighbors")
    if stats.keys() != fields:
        return False
    for key, target in (("inserted", count), ("baseline", base), ("probes", probes)):
        if type(stats[key]) is not int or stats[key] != target:
            return False
    for key in ("before", "after", "model", "triggers"):
        values = stats[key]
        if (type(values) is not dict or values.keys() != _LIMITS.keys()
                or any(not _number(x) or x < 0 for x in values.values())):
            return False
    triggers = stats["triggers"]
    return (all(type(n) is int for n in triggers.values()) and sum(triggers.values()) == count
            and all(stats["after"][k] <= options[k] for k in _LIMITS))


def _vector(v, size):
    return type(v) is list and len(v) == size and all(map(_number, v))


def valid(meta):
    """调用者统一捕获字段缺失等异常。新增时刻必须在声明的候选网格上，排除复核点。"""
    data = meta["adaptive"]
    if (meta["subdivisions"] != 8 or type(data) is not dict
            or data.keys() != {"root", "shape", "stride", "options", "stats", "samples"}
            or type(data["stride"]) is not int or type(data["stats"]) is not dict
            or data["shape"] is not meta["shape_animated"] or not _options(data["options"])):
        return False
    rows, root = data["samples"], data["root"]
    from ._chain_rotation import hierarchy
    if not hierarchy(meta["parents"], root, meta["tails"], meta.get("heads")):
        return False
    leaves = meta["parents"].keys()-{root}
    base = (meta["end"]-meta["start"])*8+1
    probes, active, hints = (base-1)*_STRIDE+1, set(), set()
    if data["stride"] != _STRIDE:
        detail = _local_stats(data, meta["start"], base)
        if not detail:
            return False
        probes, active, hints = detail
    elif "local" in data["stats"]:
        return False
    if (type(root) is not str or not root or root in leaves
            or type(rows) is not list or len(rows) > data["options"]["max_keys"]
            or base > 2049 or len(rows)*(3+4*len(leaves)+int(data["shape"])) > 32768
            or not _stats(data["stats"], base, len(rows), data["options"], probes)):
        return False
    if "neighbors" in data["options"]:
        added = _source_neighbors.validate(meta, active, hints)
        if added is None:
            return False
        hints = hints | added
    previous = meta["start"]
    for item in checked(rows):
        if type(item) is not dict or item.keys() != {"frame", "root", "shape", "rotations"}:
            return False
        t, rotations = item["frame"], item["rotations"]
        if not _number(t) or not previous < t < meta["end"]:
            return False
        stride = data["stride"] if int((t-meta["start"])*8) in active else _STRIDE
        if (t*8 % 1 == 0 or (t*8*stride % 1 and t not in hints)
                or not _vector(item["root"], 3) or not _number(item["shape"])
                or (not data["shape"] and item["shape"] != 0)
                or type(rotations) is not dict or rotations.keys() != leaves
                or any(not _vector(q, 4) or abs(hypot(*q)-1) > 1e-6 for q in rotations.values())):
            return False
        previous = t
    return True
