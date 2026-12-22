"""将候选区间和交接预测分别配对到接收端实测的原中点。"""

from bisect import bisect_left
from math import isfinite
from struct import Struct


_METRICS = ("angle_rad", "position_m", "skin_m", "shape")
_RAW = ("angle_rad", "root_m", "tail_m", "skin_m", "shape")
_FLOAT = Struct("f")


def _number(v):
    if type(v) not in (float, int) or not isfinite(v):
        raise ValueError("时刻、误差或容限须为有限数")
    return v


def _single(v):
    return _FLOAT.unpack(_FLOAT.pack(v))[0]


def _clocks(clip, plan, report, options, size):
    clock = clip["timing_risk"]
    source, target = _number(clock["source_rate"]), _number(clock["target_rate"])
    if (min(source, target) <= 0 or plan["source_rate"] != source or plan["target_rate"] != target
            or plan["basis"] != "INITIAL_GRID" or report["basis"] != "TARGET_MODEL"
            or report["midpoints"] != size or max(plan["count"], report["count"]) > size):
        raise ValueError("预警时钟或原中点数量不符")
    ratio = target/source
    for summary, code in ((plan, "PLATFORM_MIDPOINT_RISK"), (report, "CORRECTION_MIDPOINT_RISK")):
        if summary["warnings"] != ([code] if summary["count"] else []):
            raise ValueError("预警代码与区间数量不符")
        for row in summary["examples"]:
            if row["target_range"] != [x*ratio for x in row["scene_range"]]:
                raise ValueError("冲突区间未按秒投到接收时钟")
    for row in plan["examples"]:
        left, right = row["scene_range"]
        key = _number(row["scene_frame"])
        scale = _number(clip.get("scale", 1.)) if row["owner"] == "pose" else 1.
        src, dst, gap = .0001*scale, .0001/ratio, abs(key-row["midpoint"])
        if gap <= src and gap > dst:
            reason = "SOURCE_HOLD"
        elif gap <= dst and gap > src:
            reason = "TARGET_HOLD"
        elif gap > src > dst and gap-src <= dst:
            reason = "EDGE_OVERLAP"
        else:
            raise ValueError("源键平台与中点间距不符合预警条件")
        if (row["owner"] not in ("pose", "shape") or scale <= 0 or key not in (left, right)
                or row["side"] != ("RIGHT" if key == left else "LEFT") or row["reason"] != reason
                or row["source_radius"] != src or row["target_radius"] != dst
                or row["clearance"] != gap-src-dst or row["edge"] != (key+src if key == left else key-src)):
            raise ValueError("源键归属、取值半径或区间方向不符")
    snaps = 0
    for row in report["examples"]:
        x = row["midpoint"]*ratio
        evaluated = _single(int(x)+_single(x-int(x)))
        a, b = map(_number, row["target_keys"])
        distance = min(abs(a-evaluated), abs(b-evaluated))
        k = row["worst"]
        limit = max(options[k], _number(row["before"]))
        if (not a <= evaluated <= b or a >= b or a != _single(a) or b != _single(b)
                or row["evaluated"] != evaluated or row["nearest_gap"] != distance
                or row["snap"] is not (distance <= .0001) or k not in row["metrics"]
                or row["limit"] != limit or not 0 <= _number(row["protected"]) <= limit
                or _number(row["corrected"]) <= limit or row["factor"] != row["corrected"]/limit):
            raise ValueError("交接时钟、邻键距离或主要冲突指标不符")
        snaps += row["snap"]
    if not snaps <= report["snap_count"] <= snaps+report["count"]-len(report["examples"]):
        raise ValueError("近键取值命中数不符")


def _grid(clip, middle):
    # 每个原中点对应唯一相邻候选对。用已知的首端点反推另一端，核对整段没有缺口。
    start, end = _number(clip["start"]), _number(clip["end"])
    frames = sorted(_number(t) for t in middle)
    edges = [start]
    for t in frames:
        if not edges[-1] < t < end:
            raise ValueError("原中点重复、越界或无法反推递增候选")
        edges.append(2*t-edges[-1])
    if not frames or edges[-1] != end:
        raise ValueError("原中点未覆盖片段")
    return frames, edges


def _predictions(report, frames, edges, *, preflight):
    count, shown, truncated = report["count"], report["examples"], report["truncated"]
    if (type(count) is not int or type(shown) is not list or len(shown) > 16 or len(shown) > count
            or truncated is not (count > len(shown))):
        raise ValueError("预警总数、示例或截断状态无效")
    points = set()
    metrics = {k: set() for k in _METRICS}
    subdivided = 0
    for example in shown:
        a, b = map(_number, example["scene_range"])
        mid = _number(example["midpoint"])
        i, j = bisect_left(edges, a), bisect_left(edges, b)
        if not (i < j < len(edges) and edges[i] == a and edges[j] == b and mid == (a+b)/2):
            raise ValueError("预警区间或中点未对应实际探测网格")
        section = frames[i:j]
        if not points.isdisjoint(section):
            raise ValueError("预警区间重复或相交")
        points.update(section)
        if preflight:
            # 只读时曲率尚未知。后续若细分，原中点可能已变成候选。
            subdivided += len(section) > 1
        else:
            names = example["metrics"]
            if (len(section) != 1 or type(names) is not list or not names
                    or len(set(names)) != len(names) or not set(names) <= metrics.keys()):
                raise ValueError("交接预警须逐个原中点给出有效的冲突指标")
            for k in names:
                metrics[k].add(mid)
    return points, metrics, subdivided


def _matrix(size, predicted, actual, truncated):
    # 截断后可以核对展示的正例，但未列出的时刻不能当成阴性。
    fp, fn = predicted-actual, actual-predicted
    return dict(predicted=len(predicted), truncated=truncated, unknown=size-len(predicted) if truncated else 0,
                tp=len(predicted & actual), fp=len(fp), fn=None if truncated else len(fn),
                tn=None if truncated else size-len(predicted | actual),
                fp_examples=sorted(fp)[:4], fn_examples=None if truncated else sorted(fn)[:4])


def _protection(ordinary, protected, prior, remaining):
    return dict(avoided=len(ordinary-protected), residual=len(ordinary & protected),
                introduced=len(protected-ordinary), violations=len(protected),
                prior=len(prior), remaining=len(remaining))


def _measure(frames, paired, options):
    # 与 exchange_side_metrics.midpoint_changes 相同，实际超限且超过初选才是新增或恶化。
    # 源端预警的 position_m 取骨端和根位置中的较大值。另存两个通道分开检查的时刻数。
    limits = {k: _number(options[k]) for k in _METRICS}
    if min(limits.values()) <= 0:
        raise ValueError("容限须为正数")
    labels = ("audit", "correct", "protect")
    prior, remaining, ordinary, protected = ({k: set() for k in _METRICS} for _ in range(4))
    separate = dict(correct=0, protect=0)
    for t in frames:
        before, correct, protect = rows = [paired[label][t] for label in labels]
        if any(_number(row[k]) < 0 for row in rows for k in _RAW):
            raise ValueError("接收端误差不能为负")
        for k, limit in limits.items():
            a, b, c = (max(r["root_m"], r["tail_m"]) if k == "position_m" else r[k] for r in rows)
            if a > limit:
                prior[k].add(t)
            if c > limit:
                remaining[k].add(t)
            if b > max(a, limit):
                ordinary[k].add(t)
            if c > max(a, limit):
                protected[k].add(t)
        for label, current in (("correct", correct), ("protect", protect)):
            separate[label] += any(current[k] > max(before[k], limits.get(k, limits["position_m"])) for k in _RAW)
    return (ordinary, protected, prior, remaining), separate


def compare(clip, report, middle, paired, options):
    """分别统计普通修正的冲突、保护后的变化和绝对超差。各指标按时刻取并集。"""
    try:
        frames, edges = _grid(clip, middle)
        size = len(frames)
        plan = clip["timing_risk"]["platform"]
        ranges, _, subdivided = _predictions(plan, frames, edges, preflight=True)
        points, metrics, _ = _predictions(report, frames, edges, preflight=False)
        groups, separate = _measure(frames, paired, options)
        if "basis" in plan or "basis" in report:
            _clocks(clip, plan, report, options, size)
        combined = [set.union(*v.values()) for v in groups]
        actual = combined[0]
        preflight = _matrix(size, ranges, actual, plan["truncated"])
        preflight.update(intervals=plan["count"], subdivided=subdivided)
        detail = {}
        for k in _METRICS:
            truth = groups[0][k]
            detail[k] = dict(actual=len(truth), handoff=_matrix(size, metrics[k], truth, report["truncated"]),
                             protection=_protection(*(v[k] for v in groups)))
        return dict(frames=size, actual=len(actual), preflight=preflight,
                    handoff=_matrix(size, points, actual, report["truncated"]),
                    protection=_protection(*combined), separate=separate, metrics=detail)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError("缺少有效的预警报告或原中点配对读数") from exc
