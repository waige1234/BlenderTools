"""用同一复读网格比较原键、新增键或已删键的左右邻域。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import dist, floor, hypot, sqrt
from pathlib import Path


_spec = spec_from_file_location("exchange_near_metrics", Path(__file__).with_name("exchange_near_metrics.py"))
_near = module_from_spec(_spec)
_spec.loader.exec_module(_near)
_source = _near._helper("exchange_precision_source")
_variant = _source._variant
_scaled = _variant._scaled
_check, _single, _number = _near._check, _near._single, _near._number
_METRICS = ("angle_rad", "tail_m", "root_m", "skin_m", "shape")
_STEPS = 65536


def _centers(start, end, frames):
    points = set()
    for t in frames:
        _check(start <= _number(t) <= end and t*(2*_STEPS) % 1 == 0 and t*_STEPS % 2 != 1,
               "中心须在片段内且位于 1/131072 帧网格，不能占用绝对奇半步")
        points.add(t)
    return points


def _side(start, end, points, sign):
    return {t for c in points for j in range(1, 17) if start <= (t := c+sign*j/_STEPS) <= end}


def _odd_side(start, end, points, sign):
    # 相对四分步中心的奇数步仍是四分步。按绝对源时钟找每侧最近的八个奇半步。
    return {t for c in points for j in range(1, 33)
            if start <= (t := c+sign*j/(2*_STEPS)) <= end and t*_STEPS % 2 == 1}


def audit_times(start, end, centers):
    """合并原双峰网格、中心、相对邻域、绝对奇半步和两处额外拟合偏移。"""
    _check(type(start) is type(end) is int and start in (1, 11) and end-start == 8, "双峰片段范围无效")
    points = _centers(start, end, centers)
    grid = set(_near._audit_times(start, end)) | points
    for sign in (-1, 1):
        grid.update(_side(start, end, points, sign), _odd_side(start, end, points, sign))
        grid.update(t for c in points for j in (1.75, 10) if start <= (t := c+sign*j/32768) <= end)
    return sorted(grid)


def _errors(source, run, start, end, required):
    request = run["plan"]["request"]
    meta = request["handoff"]["meta"]
    src, dst = source["snapshot"], run["corrected"]["snapshot"]
    ratio = _near._rate(dst)/_near._rate(src)
    _check(_near._rate(meta) == _near._rate(src) and dst["fps"] == request["fps"]
           and dst["fps_base"] == _single(request["fps_base"]), "两端帧率与交接不符")
    frames = [_number(p["frame"]) for p in src["samples"]]
    _check(frames == sorted(set(frames)) and frames[0] == start and frames[-1] == end
           and set(required) <= set(frames), "源端缺失邻域、中心或原双峰网格")
    for t, a, b in zip(frames, src["samples"], dst["samples"], strict=True):
        target = t*ratio
        host = _single(floor(target)+_single(target-floor(target)))
        _check(t == _number(a["evaluated_frame"]) == _number(b["frame"])
               and target == _number(b["received_frame"]) and host == _number(b["evaluated_frame"]),
               "源帧、接收请求或实际求值时刻不符")

    def world(data, received):
        snap, _, bones = _variant._prepare(data, start, end, received, source_times=frames)
        _check(bones.keys() == {"Root", "Tip", "Side"}, "双峰样本缺少预期骨骼")
        _scaled._validate(snap)
        # _prepare 已将逐骨读数换算成米。_transform 再换算根坐标和顶点。
        return _scaled._transform(snap, snap["scale"])

    left, right = world(source, False), world(run["corrected"], True)
    issues = []
    mapping = _scaled._base._map(left["vertices"], right["vertices"], _variant.TOLERANCE, issues)
    _check(not issues, "静止世界顶点对应不唯一或不完整")
    errors = {}
    for x, y, a, b in zip(left["samples"], right["samples"], src["samples"], dst["samples"], strict=True):
        angles = [2*_source._arc(_source._quat(a["pose"][k]), _source._quat(b["pose"][k]))[1] for k in x["pose"]]
        tails = [dist(x["pose"][k]["tail"], y["pose"][k]["tail"]) for k in x["pose"]]
        skin = [dist(x["vertices"][i], y["vertices"][j]) for j, i in enumerate(mapping)]
        errors[x["frame"]] = dict(angle_rad=max(angles), tail_m=max(tails), root_m=dist(x["root"], y["root"]),
                                  skin_m=max(skin), shape=abs(x["shape"]-y["shape"]))
    return errors


def _stats(errors, times):
    peak, rms, frame = (dict.fromkeys(_METRICS) for _ in range(3))
    if times:
        rows = sorted(times)
        for k in _METRICS:
            values = [_number(errors[t][k]) for t in rows]
            peak[k] = max(values)
            frame[k] = rows[values.index(peak[k])]
            rms[k] = hypot(*values)/sqrt(len(rows))
    return dict(count=len(times), peak=peak, rms=rms, frame=frame)


def transitions(errors, middle, start):
    """固定复读两个脉冲的四个斜坡方向，保留原中点及附近半步的各项误差。"""
    result = []
    for owner, left in (("pose", start+3), ("shape", start+3.5)):
        for corner, direction in ((0, 1), (56, -1), (56, 1), (112, -1)):
            for offset in (1.5, 2, 2.5, 3, 3.5, 4, 6, 6.5, 7):
                step = corner+direction*offset
                t = left+step/32768
                _check(t in errors and (t in middle) == (offset == 7), "未覆盖平台邻近的原中点或半步")
                result.append(dict(owner=owner, step=step, offset=offset, frame=t, midpoint=t in middle, **errors[t]))
    return result


def midpoint_changes(baseline, current, frames, options):
    """按相同原中点核对接收实测。分别统计新超限和已有超限继续增大的时刻。"""
    times = sorted(frames)
    _check(times and len(set(times)) == len(times) and set(times) <= baseline.keys() & current.keys(),
           "原中点为空、重复或缺少配对读数")
    failures, metrics = set(), {}
    for key in _METRICS:
        limit = _number(options["position_m" if key in ("tail_m", "root_m") else key])
        _check(limit > 0, "原中点容限无效")
        old = {t for t in times if _number(baseline[t][key]) > limit}
        new = {t for t in times if _number(current[t][key]) > limit}
        worse = {t for t in new & old if current[t][key] > baseline[t][key]}
        failures.update(new-old, worse)
        peak = max(new-old | worse, key=lambda t: (current[t][key]-max(limit, baseline[t][key]), -t),
                   default=None)
        metrics[key] = dict(prior=len(old), current=len(new), cleared=len(old-new),
                            introduced=len(new-old), worsened=len(worse), frame=peak,
                            excess=current[peak][key]-max(limit, baseline[peak][key]) if peak is not None else 0.)
    return dict(count=len(times), violations=len(failures), metrics=metrics)


def verify(source, run, groups):
    return evaluate(source, run, groups)[0]


def evaluate(source, run, groups):
    """分组报告相对邻域的左右、并集。另按绝对源帧的奇数倍 1/65536 独立统计。

    每帧先取三骨或全体顶点的最大误差，再按不同源帧计算峰值和均方根。
    多个邻域交叠时并集只计一次。无样本时峰值、峰帧及均方根均为 None。
    """
    try:
        meta = run["plan"]["request"]["handoff"]["meta"]
        start, end = meta["start"], meta["end"]
        _check(groups and all(type(k) is str and k for k in groups), "须指定具名邻域分组")
        sets = {k: _centers(start, end, v) for k, v in groups.items()}
        expected = audit_times(start, end, set.union(*sets.values()))
        errors = _errors(source, run, start, end, expected)
        result = {}
        for key, points in sets.items():
            stats = result[key] = dict(centers=len(points))
            for prefix, neighborhood in (("", _side), ("odd_", _odd_side)):
                left, right = (neighborhood(start, end, points, s) for s in (-1, 1))
                stats[prefix+"left"] = _stats(errors, left)
                stats[prefix+"right"] = _stats(errors, right)
                stats["odd" if prefix else "all"] = _stats(errors, left | right)
        return result, errors
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError("缺少有效的邻域、时间、骨架或求值读数") from exc
