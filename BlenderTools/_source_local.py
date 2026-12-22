"""按相邻姿势的中点残差定位高曲率区间，独立复核补采后的半格。"""

from itertools import groupby

from . import _source_refine as model
from ._core import QueryError, check_time, checked


_COARSE = 16
_LOCAL_MARGIN = 7/8
_METRICS = model._METRICS


def _error(rest, root, left, right, a, b, actual, measured):
    """按最终保留的两个时刻重建，四元数使用与接收端一致的同半球分量插值。"""
    t = (actual["frame"]-left["frame"])/(right["frame"]-left["frame"])
    rotations = {k: model._nlerp(q, model._align(q, b[k]), t) for k, q in checked(a.items()) if k != root}
    rotations[root] = model._IDENTITY
    position = model._lerp(left["root"], right["root"], t)
    shape = left["shape"]+t*(right["shape"]-left["shape"])
    return model._errors(rest, actual, measured, position, rotations, shape)


def timeline(start, strides, hints=()):
    """合并局部网格与额外场景帧。独立复核点取新网格每对相邻候选的中点。"""
    check_time()
    if (not model._finite(start) or not strides or not isinstance(hints, (tuple, list))
            or any(type(s) is not int or s not in (16, 32, 64, 128) for s in checked(strides))):
        raise QueryError("INVALID_ARGUMENT", "局部网格或提示时刻列表无效")
    frames = [start]
    for i, stride in checked(enumerate(strides)):
        frames.extend(start+i/8+j/(8*stride) for j in range(1, stride+1))
    previous = start
    for frame in checked(hints):
        if type(frame) is not float or not previous < frame < frames[-1]:
            raise QueryError("FRAME_PRECISION", "额外提示时刻须在片段内严格递增")
        previous = frame
    if hints:
        frames.extend(hints)
        frames.sort()
    held = []
    for a, b in checked(zip(frames, frames[1:])):
        mid = (a+b)/2
        if not a < mid < b:
            raise QueryError("FRAME_PRECISION", "候选时刻重复或独立中点不可区分", frame=a)
        held.append(mid)
    return frames, held


def _match(rows, frames):
    for row, expected in checked(zip(rows, frames, strict=True)):
        frame = row["frame"]
        if not model._finite(frame) or frame != expected:
            raise QueryError("FRAME_PRECISION", "局部候选或独立复核时刻与网格不符", frame=frame)


def regions(ref, coarse, options_list):
    """每个八分之一源帧内做三点对照，返回超过任一最严容限一半的区间编号。"""
    check_time()
    try:
        profiles = list(options_list)
        if (not profiles or len(coarse) <= _COARSE or (len(coarse)-1) % _COARSE
                or any(not model._finite(p[k]) or p[k] <= 0 for p in profiles for k in _METRICS)):
            raise QueryError("INVALID_ARGUMENT", "请核对源端粗探测时刻和容限")
        options = {k: min(p[k] for p in profiles) for k in _METRICS}
        start = coarse[0]["frame"]
        _match(coarse, (start+i/(8*_COARSE) for i in range(len(coarse))))
        rest, root = model._rest(ref), ref["root"]
        rotations, _ = model._verify(rest, root, coarse, options)
        found = []
        for lo in checked(range(0, len(coarse)-1, _COARSE)):
            # 不跨越八倍采样键，键两侧各自匀速但存在折角时不必加密。
            for i in checked(range(lo+1, lo+_COARSE)):
                error = _error(rest, root, coarse[i-1], coarse[i+1], rotations[i-1], rotations[i+1],
                               coarse[i], rotations[i])
                if any(error[k] > options[k]*.5 for k in _METRICS):
                    found.append(lo//_COARSE)
                    break
        return found
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError, ValueError) as exc:
        raise QueryError("INVALID_ARGUMENT", "请核对源端参考、粗探测读数和容限") from exc


def _independent(ref, samples, held, keys, options):
    rest, root = model._rest(ref), ref["root"]
    peak, frames = dict.fromkeys(_METRICS, 0.), dict.fromkeys(_METRICS, held[0]["frame"])
    rotations = {i: model._read(samples[i], rest, root, options["angle_rad"]) for i in checked(keys)}
    measured, _ = model._verify(rest, root, held, options, uniform=False)
    current = 0
    for i, row in checked(enumerate(held)):
        # 两个候选点之间的中点不一定是两个保留键之间的中点。
        while row["frame"] > samples[keys[current+1]]["frame"]:
            current += 1
        lo, hi = keys[current], keys[current+1]
        error = _error(rest, root, samples[lo], samples[hi], rotations[lo], rotations[hi], row, measured[i])
        for k in _METRICS:
            if error[k] > peak[k]:
                peak[k], frames[k] = error[k], row["frame"]
    return dict(count=len(held), peak=peak, frames=frames, within=all(peak[k] <= options[k] for k in _METRICS))


def select(ref, samples, held, strides, options, *, hints=()):
    """按局部网格和额外候选选键，共用全片预算。所有选点完成后再用独立时刻实测残差。"""
    check_time()
    try:
        if (not samples or len(held) != len(samples)-1
                or type(options["max_keys"]) is not int or options["max_keys"] < 0):
            raise QueryError("INVALID_ARGUMENT", "局部网格、独立读数数量或预算无效")
        origin = samples[0]["frame"]
        frames, midpoints = timeline(origin, strides, hints)
        if len(frames) != len(samples):
            raise QueryError("INVALID_ARGUMENT", "候选读数数量与局部网格及提示时刻不符")
        _match(samples, frames)
        sizes = list(strides)
        for t in checked(hints):
            sizes[int((t-origin)*8)] += 1
        stats = {k: dict.fromkeys(_METRICS, 0.) for k in ("before", "after", "model")}
        triggers = dict.fromkeys(_METRICS, 0)
        indices, keys = [], [0]
        start = 0
        # 合并候选数相同的相邻区间。每隔 stride 个读数仍是一个原键，区间内间距可变。
        for stride, group in groupby(sizes):
            end = start+sum(group)
            rows = samples[start:end+1]
            limits = dict(options, max_keys=options["max_keys"]-len(indices))
            # 加密区间按固定比例预留插值余量。选点时没有读取独立半格的任何残差。
            if stride > _COARSE:
                limits.update({k: options[k]*_LOCAL_MARGIN for k in _METRICS})
            extra, part = model._select(ref, rows, stride, limits, uniform=not hints)
            indices.extend(start+i for i in extra)
            keys.extend(range(start+stride, end+1, stride))
            for name in stats:
                model._peak(stats[name], part[name])
            for k in _METRICS:
                triggers[k] += part["triggers"][k]
            start = end
        _match(held, midpoints)
        review = _independent(ref, samples, held, sorted(keys+indices), options)
        return indices, dict(stats, inserted=len(indices), triggers=triggers, probes=len(samples),
                             baseline=len(keys), independent=review)
    except (KeyError, AttributeError, TypeError, IndexError, ArithmeticError, ValueError) as exc:
        raise QueryError("INVALID_ARGUMENT", "局部候选、独立读数或补采参数无效") from exc
