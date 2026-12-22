"""固定实测集合上删减同步补采键，并检查目标时钟下的邻键残差。"""

from bisect import bisect_left, bisect_right
from math import sqrt

from . import _source_refine as model
from ._clip_timing import NEAR
from ._core import QueryError, checked
from ._keyframe_values import _EPS, _single


MODES = ("AUDIT", "PRUNE", "CORRECT")
_METRICS = model._METRICS
_STEP = 1/32768
# 固定八个距离。四分步靠近早帧的可插入下界，远点覆盖反向条带的平台外斜坡。
# 奇数半步保留给实机复读。选点不读取独立中点或复读结果。
_OFFSETS = (1, 1.75, 3, 4, 5, 6, 8, 10)


def grid(start, end, seed, probes, midpoints):
    """以初选时刻为中心，排除所有旧读数。对照、削减和修正共用同一批实测点。"""
    centers = [start+i/8 for i in range((end-start)*8+1)]
    centers.extend(seed)
    times = {x for t in checked(centers) for j in _OFFSETS for s in (-1, 1)
             if start < (x := t+s*j*_STEP) < end}
    times.difference_update(probes)
    times.difference_update(midpoints)
    return sorted(times)


def _blend(rest, root, rows, rotations, a, b, i, u):
    left, right = rows[a], rows[b]
    q = {name: model._nlerp(value, model._align(value, rotations[b][name]), u)
         for name, value in rotations[a].items() if name != root}
    q[root] = model._IDENTITY
    xyz = model._lerp(left["root"], right["root"], u)
    shape = left["shape"]+u*(right["shape"]-left["shape"])
    return model._errors(rest, rows[i], rotations[i], xyz, q, shape)


class _Fit:
    """每段只比较左右端点之间的读数。原候选检查连续模型，新增邻点按目标帧取值。"""

    def __init__(self, ref, probes, sides, source, target, options):
        self.options = options
        self.rest, self.root = model._rest(ref), ref["root"]
        self.rows = sorted(probes+sides, key=lambda r: r["frame"])
        self.frames = [row["frame"] for row in self.rows]
        self.rotations, self.residuals = model._verify(self.rest, self.root, self.rows, options, uniform=False)
        self.probes = {r["frame"] for r in probes}
        self.index = {t: i for i, t in enumerate(self.frames)}
        self.base = [i for i, t in enumerate(self.frames) if t*8 % 1 == 0]
        self.sides = [i for i, t in enumerate(self.frames) if t not in self.probes]
        origin = self.frames[0]/source*target
        step = target/(source*8)
        self.stored, self.evaluated = [], []
        for t in checked(self.frames):
            time = t*(target/source)
            self.evaluated.append(_single(int(time)+_single(time-int(time))))
            slot = (t-self.frames[0])*8
            key = origin+slot*step if slot == int(slot) else t/source*target
            self.stored.append(_single(key) if abs(_single(key)-key) <= _EPS else None)
        self.cache = {}

    def _error(self, a, b, i):
        if i == a or i == b:
            return self.residuals[i]
        t = self.frames[i]
        if t in self.probes:
            u = (t-self.frames[a])/(self.frames[b]-self.frames[a])
        else:
            left, right = self.stored[a], self.stored[b]
            x = self.evaluated[i]
            if min(x-left, right-x) <= NEAR:
                u = float(x-left > right-x)
            else:
                u = (x-left)/(right-left)
        return _blend(self.rest, self.root, self.rows, self.rotations, a, b, i, u)

    def segment(self, a, b):
        """相邻段可共享端点。选中的邻点本身是键，局部代价只统计内点。"""
        if (a, b) in self.cache:
            return self.cache[a, b]
        x, y = self.stored[a], self.stored[b]
        if x is None or y is None or y-x <= _EPS:
            return None
        # 两侧都可能取到键值时，不预测宿主会选哪一端。只允许差异可忽略的平台。
        if y-x <= 2*NEAR and (self.frames[a] not in self.probes or self.frames[b] not in self.probes):
            jump = _blend(self.rest, self.root, self.rows, self.rotations, a, b, b, 0.)
            if any(jump[k] > self.options[k] for k in _METRICS):
                self.cache[a, b] = None
                return None
        peak = dict.fromkeys(_METRICS, 0.)
        cost = 0.
        for i in checked(range(a+1, b)):
            error = self._error(a, b, i)
            if self.frames[i] in self.probes:
                if any(error[k] > self.options[k] for k in _METRICS):
                    self.cache[a, b] = None
                    return None
            else:
                model._peak(peak, error)
                cost += sum((error[k]/self.options[k])**2 for k in _METRICS)
        value = cost, peak
        self.cache[a, b] = value
        return value

    def score(self, keys):
        cost = 0.
        peak = dict.fromkeys(_METRICS, 0.)
        for a, b in zip(keys, keys[1:]):
            part = self.segment(a, b)
            if part is None:
                return None
            cost += part[0]
            model._peak(peak, part[1])
        return cost, peak

    def _safe(self, old, new):
        # 原候选须持续达标。邻域内各项峰值不能越过原峰值与容限的较大者。
        return new is not None and all(new[1][k] <= max(old[1][k], self.options[k]) for k in _METRICS)

    def prune(self, keys, protected):
        """仅尝试移除初选补采。合并区间重新检查全部候选和双方邻点。"""
        keys = keys.copy()
        i = 1
        while i < len(keys)-1:
            if keys[i] not in protected:
                a, t, b = keys[i-1:i+2]
                old, new = self.score([a, t, b]), self.score([a, b])
                if self._safe(old, new) and new[0] <= max(old[0], 1.):
                    keys.pop(i)
                    i = max(1, i-1)
                    continue
            i += 1
        return keys

    def _best(self, a, b, budget):
        """每次尝试一个点或同侧的一对点，跨过短平台时可一起保留斜坡端。"""
        old = self.segment(a, b)
        if not any(old[1][k] > self.options[k] for k in _METRICS):
            return None
        times = self.sides[bisect_right(self.sides, a):bisect_left(self.sides, b)]
        best = None
        for sign, edge in ((1, a), (-1, b)):
            pool = [t for t in times if sign*(self.frames[t]-self.frames[edge]) <= _OFFSETS[-1]*_STEP]
            for j, t in checked(enumerate(pool)):
                pairs = [(t,)]
                if budget >= 2:
                    pairs.extend((t, u) for u in pool[j+1:])
                for extra in pairs:
                    new = self.score([a, *extra, b])
                    if not self._safe(old, new):
                        continue
                    gain = (old[0]-new[0])/len(extra)
                    if gain > 1. and (best is None or gain > best[0]):
                        best = gain, extra
        return best

    def correct(self, keys):
        # 按单位新增时刻的降幅分配全片预算。只用固定邻域，不递归申请新读数。
        budget = self.options["max_keys"]-(len(keys)-len(self.base))
        keys = keys.copy()
        pending = {}
        while budget:
            best = None
            for a, b in checked(zip(keys, keys[1:])):
                index = a, b, min(budget, 2)
                if index not in pending:
                    pending[index] = self._best(a, b, budget)
                trial = pending[index]
                if trial and (best is None or trial[0] > best[0]):
                    best = trial
            if not best:
                break
            keys = sorted(keys+list(best[1]))
            budget -= len(best[1])
        return keys

    def summary(self, keys):
        candidate, peak, squared = (dict.fromkeys(_METRICS, 0.) for _ in range(3))
        at = 0
        for i, t in checked(enumerate(self.frames)):
            if i > keys[at+1]:
                at += 1
            error = self._error(keys[at], keys[at+1], i)
            if t in self.probes:
                model._peak(candidate, error)
            else:
                model._peak(peak, error)
                for k in _METRICS:
                    squared[k] += error[k]**2
        return candidate, peak, {k: sqrt(v/max(1, len(self.sides))) for k, v in squared.items()}

    def triggers(self, keys):
        """最终补采键按省略该键时，在该时刻偏差相对容限最大的项计数。"""
        counts = dict.fromkeys(_METRICS, 0)
        base = set(self.base)
        for a, t, b in checked(zip(keys, keys[1:], keys[2:])):
            if t not in base:
                error = self._error(a, b, t)
                counts[max(_METRICS, key=lambda k: error[k]/self.options[k])] += 1
        return counts


def select(ref, probes, sides, detail, seed, source, target, options):
    """各档用同一组源读数。复核中点不传入选点器。"""
    fit = _Fit(ref, probes, sides, source, target, options)
    mode = options["neighbors"]
    keys = sorted(fit.base+[fit.index[t] for t in seed])
    if fit.score(keys) is None:
        raise QueryError("FRAME_PRECISION", "初选补采键无法在指定接收时钟上安全区分")
    if mode != "AUDIT":
        protected = set(fit.base) | {fit.index[t] for t in detail["keys"]}
        keys = fit.prune(keys, protected)
        if mode == "CORRECT":
            keys = fit.correct(keys)
    base = set(fit.base)
    selected = [fit.rows[i] for i in keys if i not in base]
    times = {row["frame"] for row in selected}
    after, peak, rms = fit.summary(keys)
    report = dict(mode=mode, target_rate=target, seed=seed, count=len(sides),
                  total=2*len(probes)-1+len(sides), added=sorted(times.difference(seed)),
                  removed=len(set(seed)-times), peak=peak, rms=rms,
                  within=all(peak[k] <= options[k] for k in _METRICS))
    return selected, report, after, fit.triggers(keys)


def validate(meta, active, hints):
    """重建候选与邻点。复核点不能进入交接，原键、非候选和跨档变更均拒绝。"""
    from ._source_local import timeline

    data = meta["adaptive"]
    options, stats = data["options"], data["stats"]
    r = stats["neighbors"]
    if (hints is None or type(r) is not dict
            or r.keys() != {"mode", "target_rate", "seed", "count", "total", "added", "removed", "peak", "rms", "within"}
            or r["mode"] != options["neighbors"] or not model._finite(r["target_rate"])
            or not 1e-6 <= r["target_rate"] <= 3.28e9
            or any(type(r[k]) is not int for k in ("count", "total", "removed"))):
        return None
    start, end = meta["start"], meta["end"]
    steps = [data["stride"] if i in active else 16 for i in range((end-start)*8)]
    probes, held = timeline(start, steps, sorted(hints))
    seed, added = r["seed"], r["added"]
    for frames in (seed, added):
        if (type(frames) is not list or len(frames) > options["max_keys"]
                or any(type(t) is not float or not start < t < end for t in checked(frames))
                or sorted(set(frames)) != frames):
            return None
    if any(t*8 % 1 == 0 for t in seed) or not set(seed) <= set(probes):
        return None
    sides = grid(start, end, seed, probes, held)
    if (r["count"] != len(sides) or r["total"] != len(probes)+len(held)+len(sides)
            or r["total"] > stats["hints"]["limit"] or any(t != _single(t) for t in checked(sides))
            or not set(added) <= set(sides) or added and r["mode"] != "CORRECT"):
        return None
    times = {row["frame"] for row in data["samples"]}
    removed = set(seed)-times
    if (times-set(seed) != set(added) or r["removed"] != len(removed)
            or removed.intersection(stats["hints"]["keys"]) or removed and r["mode"] == "AUDIT"):
        return None
    for field in ("peak", "rms"):
        values = r[field]
        if (type(values) is not dict or values.keys() != set(_METRICS)
                or any(not model._finite(v) or v < 0 for v in values.values())):
            return None
    if (any(r["rms"][k] > r["peak"][k]*(1+1e-10) for k in _METRICS)
            or r["within"] is not all(r["peak"][k] <= options[k] for k in _METRICS)):
        return None
    return set(added)
