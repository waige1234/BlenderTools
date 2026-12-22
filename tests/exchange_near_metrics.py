"""从双峰样本的同一组接收键分离存键、子帧舍入、直接曲线与局部通道误差。"""

from bisect import bisect_left
from importlib.util import module_from_spec, spec_from_file_location
from math import dist, floor, hypot
from pathlib import Path


def _helper(name):
    spec = spec_from_file_location(name, Path(__file__).with_name(name+".py"))
    helper = module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


_clock = _helper("exchange_precision_clock")
_audit_times = _helper("blender_hint_fixture").audit_times
_check, _single = _clock._keys._check, _clock._keys._single
_number = _clock._number
_EPS = 1e-6


def _rate(owner):
    fps, base = owner["fps"], _number(owner["fps_base"])
    _check(type(fps) is int and 0 < fps <= 32767 and 0 < base <= 1e6, "帧率无效")
    return fps/base


def _schedule(run, snapshot):
    request = run["plan"]["request"]
    meta = request["handoff"]["meta"]
    start, end = meta["start"], meta["end"]
    _check(type(start) is type(end) is int and start in (1, 11) and end-start == 8 and meta["subdivisions"] == 8,
           "双峰样本范围或采样倍率错误")
    source, target = _rate(meta), _rate(request)
    actual = _rate(snapshot)
    _check(snapshot["fps"] == request["fps"] and snapshot["fps_base"] == _single(request["fps_base"]),
           "目标帧率与实际时钟不符")
    extra = [_number(r["frame"]) for r in meta["adaptive"]["samples"]]
    audit = _audit_times(start, end)
    _check(extra and extra == sorted(set(extra)) and set(extra) <= set(audit)
           and all(t*8 % 1 for t in extra), "补采键未与复读时刻唯一配对")
    # 原键按首帧加等间隔校时，补采键从各自的绝对秒换算。理想对照不经过单精度。
    nominal = sorted([start+i/8 for i in range(65)]+extra)
    expected = sorted([_single(start/source*target+i*(target/(source*8))) for i in range(65)]
                      + [_single(t/source*target) for t in extra])
    frames, quats = _clock._track(run["keys"])
    shape = _clock._keys._curves(run["keys"])["shape", 'key_blocks["Rise"].value', 0]
    _check(list(shape) == frames == expected, "四元数与形态存键时刻不符")
    values = [(*q, shape[t]) for t, q in zip(frames, quats, strict=True)]
    ideal = [t*(target/source) for t in nominal]
    return audit, actual/source, target/source, ideal, frames, values, {i for i, t in enumerate(nominal) if t*8 % 1}


def _at(frames, values, t):
    """保留原分量的范数。按实际时间重新定位两端，返回连续插值和最近键下标。"""
    i = bisect_left(frames, t)
    if not i or i == len(frames) or t == frames[i]:
        index = min(i, len(frames)-1)
        return values[index], index
    u = (t-frames[i-1])/(frames[i]-frames[i-1])
    row = tuple(x+u*(y-x) for x, y in zip(values[i-1], values[i], strict=True))
    return row, i-1 if u < .5 else i


def _summary():
    return dict(peak={}, frame={}, snapped=0, snapped_inserted=0, snap_max_frames=0.)


def _record(group, frame, distance, inserted, equal_key, compare, ideal, stored, host, curve, final):
    errors = dict(storage=compare(ideal, stored), query=compare(stored, host), timing=compare(ideal, host),
                  curve=compare(host, curve), final=compare(curve, final), total=compare(ideal, final))
    _check(errors["final"] <= _EPS, "直接曲线与最终通道不符")
    if distance and equal_key and errors["curve"] > _EPS:
        group["snapped"] += 1
        group["snapped_inserted"] += inserted
        group["snap_max_frames"] = max(group["snap_max_frames"], distance)
    for name, value in errors.items():
        if name not in group["peak"] or group["peak"][name] < value:
            group["peak"][name], group["frame"][name] = value, frame
            if name == "total":
                group["at_total_peak"] = errors


def _measure(run):
    snapshot = run["corrected"]["snapshot"]
    audit, ratio, nominal_ratio, ideal, frames, values, extras = _schedule(run, snapshot)
    result = dict(count=len(audit), single_matches=0, two_step_matches=0,
                  key_max_frames=max(abs(a-b) for a, b in zip(ideal, frames, strict=True)),
                  query_max_frames=0., rotation=_summary(), shape=_summary())
    for t, sample, direct in zip(audit, snapshot["samples"], run["direct"], strict=True):
        request, host = _number(sample["received_frame"]), _number(sample["evaluated_frame"])
        whole = floor(request)
        predicted = _single(whole+_single(request-whole))
        _check(t == _number(sample["frame"]) and request == t*ratio and host == predicted,
               "源时刻、按秒请求或二步单精度时钟不符")
        result["single_matches"] += host == _single(request)
        result["two_step_matches"] += host == predicted
        result["query_max_frames"] = max(result["query_max_frames"], abs(host-request))

        continuous, _ = _at(ideal, values, t*nominal_ratio)
        stored, _ = _at(frames, values, t*nominal_ratio)
        evaluated, i = _at(frames, values, host)
        nearest = values[i]
        direct = tuple(map(_number, direct))
        local = tuple(map(_number, sample["pose"]["Tip"]["local"]))
        _check(len(local) == 4 and abs(hypot(*local)-1) <= 1e-5 and len(direct) == 5
               and min(dist(direct, nearest), dist(direct, evaluated)) <= _EPS,
               "直接读数与线性段及最近键均不符，或局部旋转无效")
        rows = continuous, stored, evaluated, direct, (*local, _number(sample["shape"]))
        point = t, abs(host-frames[i]), i in extras
        _record(result["rotation"], *point, direct[:4] == nearest[:4], _clock._angle,
                *(_clock._unit(r[:4]) for r in rows))
        _record(result["shape"], *point, direct[4] == nearest[4], lambda a, b: abs(a-b),
                *(r[4] for r in rows))
    return result


def verify(run):
    """复核一个已通过原键和交接检查的补采档。旋转以弧度计，形态以系数差计。

    storage 只将理想键换成实际存键，query 再换成场景实测帧，timing 合并两项。
    curve 比较实测帧上的连续插值与直接曲线，final 比较直接曲线与最终通道。
    total 比较理想插值与最终通道，不含源端损失。各项峰值不能相加。
    snapped 只统计偏离连续插值超过 1e-6、未落在键上且直接分量与最近键完全相同的点。
    """
    try:
        return _measure(run)
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError) as exc:
        raise ValueError("双峰样本缺少有效的交接、时钟、曲线或通道读数") from exc
