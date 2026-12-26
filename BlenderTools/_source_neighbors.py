"""固定实测集合上删减同步补采键，并检查目标时钟下的邻键残差。"""

from bisect import bisect_left, bisect_right
from math import sqrt

from . import _source_refine as model
from ._clip_timing import NEAR
from ._core import QueryError, checked
from ._keyframe_values import _EPS, _single


GUARDED = ("PROTECT", "SELECT", "EDGE", "WINDOW")
MODES = ("AUDIT", "PRUNE", "CORRECT", *GUARDED)
_METRICS = model._METRICS
_STEP = 1/32768
# 固定八个距离。四分步靠近早帧的可插入下界，远点覆盖反向条带的平台外斜坡。
# PROTECT 将旧中点改作保护集，另留距中心三步的独立读数。
_OFFSETS = (1, 1.75, 3, 4, 5, 6, 8, 10)
_EDGE_STEPS = (2.25, 3.25, 3.75, 4.25)


def grid(start, end, seed, probes, midpoints):
    """以初选时刻为中心，排除所有旧读数。对照、削减和修正共用同一批实测点。"""
    centers = [start+i/8 for i in range((end-start)*8+1)]
    centers.extend(seed)
    times = {x for t in checked(centers) for j in _OFFSETS for s in (-1, 1)
             if start < (x := t+s*j*_STEP) < end}
    times.difference_update(probes)
    times.difference_update(midpoints)
    return sorted(times)


def partition(start, end, seed, probes, midpoints, sides):
    """紧邻旧中点时在其前方留出四分之一间隔。三步复核点优先于任何相交的候选。"""
    centers = [start+i/8 for i in range((end-start)*8+1)] + seed
    holdout, extra = set(), set()
    for t in checked(centers):
        holdout.update((t-3*_STEP, t+3*_STEP))
        i = bisect_left(midpoints, t)
        for m in midpoints[max(0, i-1):i+1]:
            if abs(m-t) <= _OFFSETS[-1]*_STEP:
                extra.add(t+.75*(m-t))
    extra.difference_update(probes, midpoints, sides)
    return extra, holdout.intersection(sides)


def selection_grid(start, end, seed, probes, midpoints, sides, hints):
    """在窄区间的原键或已入选源键两侧跨越平台边缘，避开原复核网格。"""
    centers = [start+i/8 for i in range((end-start)*8+1)]
    centers.extend(set(seed).intersection(hints))
    result = set()
    # 直接取键的经验半径约 3.28 步。过渡两侧及边缘内外各取一个四分步读数。
    for t in checked(centers):
        i = bisect_left(midpoints, t)
        for m in midpoints[max(0, i-1):i+1]:
            if abs(t-m) > _OFFSETS[-1]*_STEP:
                continue
            for j in _EDGE_STEPS:
                x = t + (j if m > t else -j)*_STEP
                if min(t, m) < x < max(t, m) and x == _single(x) and x*65536 % 2 != 1:
                    result.add(x)
    result.difference_update(probes, midpoints, sides)
    return result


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
        self.bounds = {}
        self.holdout = set()
        self.shifts = {}
        self.windows = {}

    def _error(self, a, b, i, *, continuous=False):
        if i == a or i == b:
            if i in self.shifts:
                v = self.shifts[i]
                return _blend(self.rest, self.root, self.rows, self.rotations, v, v, i, 0.)
            return self.residuals[i]
        t = self.frames[i]
        if continuous or t in self.probes:
            u = (t-self.frames[a])/(self.frames[b]-self.frames[a])
        else:
            left, right = self.stored[a], self.stored[b]
            x = self.evaluated[i]
            if (a, 1) in self.windows and x <= self.windows[a, 1][1]:
                u = 0.
            elif (b, -1) in self.windows and x >= self.windows[b, -1][0]:
                u = 1.
            elif min(x-left, right-x) <= NEAR:
                u = float(x-left > right-x)
            else:
                u = (x-left)/(right-left)
        return _blend(self.rest, self.root, self.rows, self.rotations,
                      self.shifts.get(a, a), self.shifts.get(b, b), i, u)

    def _measure(self, keys, indices, *, continuous=False):
        errors = {}
        for i in checked(indices):
            j = bisect_left(keys, i)
            errors[i] = self._error(keys[j-1], keys[j], i, continuous=continuous)
        return errors

    def protect(self, keys, held, holdout):
        """按原中点逐项设上限，允许初选已经存在的超差，禁止用邻域降幅抵消中点退化。"""
        if not holdout:
            raise QueryError("SOURCE_RESIDUAL", "没有可独立复核的邻点")
        self.holdout = {self.index[t] for t in holdout}
        middle = [self.index[row["frame"]] for row in held]
        self.sides = [i for i in self.sides if i not in self.holdout]
        if any(self.stored[i] is None for i in keys) or any(
                self.stored[b]-self.stored[a] <= _EPS for a, b in zip(keys, keys[1:])):
            raise QueryError("FRAME_PRECISION", "初选补采键无法在指定接收时钟上安全区分")
        self.before = self._measure(keys, middle)
        source = self._measure(keys, middle, continuous=True)
        self.bounds = {i: (self.before[i], source[i]) for i in middle}
        self.sides = [i for i in self.sides if i not in self.bounds]

    def _preserved(self, a, b, i):
        for continuous, baseline in enumerate(self.bounds[i]):
            current = self._error(a, b, i, continuous=continuous)
            if any(current[k] > max(self.options[k], baseline[k]) for k in _METRICS):
                return False
        return True

    def segment(self, a, b):
        """相邻段可共享端点。选中的邻点本身是键，局部代价只统计内点。"""
        if (a, b) in self.cache:
            return self.cache[a, b]
        x, y = self.stored[a], self.stored[b]
        if x is None or y is None or y-x <= _EPS:
            return None
        # 两侧都可能取到键值时，不预测宿主会选哪一端。只允许差异可忽略的平台。
        if y-x <= 2*NEAR and (self.frames[a] not in self.probes or self.frames[b] not in self.probes):
            left, right = self.shifts.get(a, a), self.shifts.get(b, b)
            jump = _blend(self.rest, self.root, self.rows, self.rotations, left, right, right, 0.)
            if any(jump[k] > self.options[k] for k in _METRICS):
                self.cache[a, b] = None
                return None
        peak = dict.fromkeys(_METRICS, 0.)
        cost = 0.
        # 前移外侧探测值的新增键不再与本时刻真值重合，按左端点计一次。
        if a in self.shifts:
            error = self._error(a, b, a)
            model._peak(peak, error)
            cost = sum((error[k]/self.options[k])**2 for k in _METRICS)
        for i in checked(range(a+1, b)):
            if i in self.holdout:
                continue
            if i in self.bounds:
                if not self._preserved(a, b, i):
                    self.cache[a, b] = None
                    return None
                continue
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

    def _stats(self, errors):
        peak, squared = (dict.fromkeys(_METRICS, 0.) for _ in range(2))
        for error in checked(errors.values()):
            model._peak(peak, error)
            for k in _METRICS:
                squared[k] += error[k]**2
        return dict(count=len(errors), peak=peak, within=all(peak[k] <= self.options[k] for k in _METRICS),
                    rms={k: sqrt(v/max(1, len(errors))) for k, v in squared.items()})

    def summary(self, keys):
        candidate, errors = dict.fromkeys(_METRICS, 0.), {}
        at = 0
        for i, t in checked(enumerate(self.frames)):
            if i > keys[at+1]:
                at += 1
            if t in self.probes:
                model._peak(candidate, self._error(keys[at], keys[at+1], i))
            elif i not in self.bounds:
                errors[i] = self._error(keys[at], keys[at+1], i)
        report = self._stats(errors)
        if self.bounds:
            report["guard"] = dict(before=self._stats(self.before),
                                   after=self._stats(self._measure(keys, self.bounds)),
                                   holdout=self._stats({i: v for i, v in errors.items() if i in self.holdout}))
        return candidate, report

    def triggers(self, keys):
        """最终补采键按省略该键时，在该时刻偏差相对容限最大的项计数。"""
        counts = dict.fromkeys(_METRICS, 0)
        base = set(self.base)
        for a, t, b in checked(zip(keys, keys[1:], keys[2:])):
            if t not in base:
                error = self._error(a, b, t)
                counts[max(_METRICS, key=lambda k: error[k]/self.options[k])] += 1
        return counts


def _cap(fit, keys, cap, pulses, protected):
    """只回收宽峰中心附近的辅助邻键。原键、候选、源提示、换值键和保护中点均不可牺牲。"""
    if len(keys)-len(fit.base) <= cap:
        return keys
    fixed = protected | set(fit.shifts) | set(fit.shifts.values())
    while len(keys)-len(fit.base) > cap:
        choices = []
        for j, i in enumerate(checked(keys)):
            if (i in fixed or fit.frames[i] in fit.probes
                    or not any(abs(fit.frames[i]-p) < .001 for p in pulses)):
                continue
            trial = keys[:j]+keys[j+1:]
            score = fit.score(trial)
            if score is not None:
                choices.append((score[0], trial))
        if not choices:
            raise QueryError("SOURCE_BUDGET", "无法在保护原键和原中点的条件下满足片段上限", limit=cap)
        keys = min(choices)[1]
    return keys


def select(ref, probes, sides, detail, seed, source, target, options, *, held=None, holdout=None,
           comparison=None, search=None, scale=1., edge=None, cap=None, pulses=()):
    """旧档不传中点。保护档将旧中点用于约束，留出点只在定稿后统计。"""
    mode = options["neighbors"]
    fit = _Fit(ref, probes, sides+held if mode in GUARDED else sides, source, target, options)
    keys = sorted(fit.base+[fit.index[t] for t in seed])
    if mode in GUARDED:
        fit.protect(keys, held, holdout)
    if mode in ("SELECT", "EDGE", "WINDOW"):
        # 先隔离新增读数，完全复现保护档的删键和修正结果，随后在扩展网格上与它同点评分。
        extra = {fit.index[t] for t in search}
        later = {fit.index[t] for t in edge} if mode in ("EDGE", "WINDOW") else set()
        fit.holdout.update(extra | later)
        all_sides = fit.sides
        fit.sides = [i for i in all_sides if i not in fit.holdout]
    if fit.score(keys) is None:
        raise QueryError("FRAME_PRECISION", "初选补采键无法在指定接收时钟上安全区分")
    if mode != "AUDIT":
        protected = set(fit.base) | {fit.index[t] for t in detail["keys"]}
        keys = fit.prune(keys, protected)
        if mode in ("SELECT", "EDGE", "WINDOW"):
            from ._source_selection import optimize
            baseline = fit.correct(keys)
            fit.holdout.difference_update(extra)
            fit.sides = [i for i in all_sides if i not in later]
            fit.cache.clear()
            anchors = keys
            # 条带压缩可能使全部追加读数都处在姿势平台外侧。同步补采会同时改写姿势与形态，
            # 缺少平台内侧的新增观测时整段沿用保护档选点，仍在扩展网格上复核。
            if NEAR*scale < _EDGE_STEPS[0]*_STEP:
                keys = baseline
            else:
                keys = optimize(fit, keys, baseline, target/source, scale)
            if mode in ("EDGE", "WINDOW"):
                from ._source_edge import refine
                limit = len(keys)-len(fit.base)
                fit.holdout.difference_update(later)
                fit.sides = all_sides
                fit.cache.clear()
                keys = refine(fit, anchors, keys, detail["keys"], target/source, scale)
                if mode == "WINDOW":
                    from ._source_window import refine as clamp
                    limit = len(keys)-len(fit.base)
                    keys, windows = clamp(fit, keys, detail["keys"], target/source, scale)
                    if cap is not None:
                        keys = _cap(fit, keys, cap, pulses, protected)
        elif mode in ("CORRECT", "PROTECT"):
            keys = fit.correct(keys)
    base = set(fit.base)
    selected = [dict(fit.rows[fit.shifts[i]], frame=fit.frames[i]) if i in fit.shifts else fit.rows[i]
                for i in keys if i not in base]
    times = {row["frame"] for row in selected}
    after, report = fit.summary(keys)
    if mode in ("EDGE", "WINDOW"):
        report.update(limit=limit, shifts=[[fit.frames[i], fit.frames[j]] for i, j in sorted(fit.shifts.items())])
    if mode == "WINDOW":
        report["windows"] = windows
    if comparison is not None:
        from ._platform_risk import compare
        ordinary, output = comparison
        output.update(compare(fit, keys, ordinary, probes, target/source))
    report.update(mode=mode, target_rate=target, seed=seed, total=2*len(probes)-1+len(sides),
                  added=sorted(times.difference(seed)), removed=len(set(seed)-times))
    return selected, report, after, fit.triggers(keys)


def _valid_stats(record, options):
    for field in ("peak", "rms"):
        values = record[field]
        if (type(values) is not dict or values.keys() != set(_METRICS)
                or any(not model._finite(v) or v < 0 for v in values.values())):
            return False
    return (all(record["rms"][k] <= record["peak"][k]*(1+1e-10) for k in _METRICS)
            and record["within"] is all(record["peak"][k] <= options[k] for k in _METRICS))


def _valid_guard(r, options, middle_count, reserved):
    guard = r["guard"]
    if not reserved or type(guard) is not dict or guard.keys() != {"before", "after", "holdout"}:
        return False
    for label, record in guard.items():
        if (type(record) is not dict or record.keys() != {"count", "peak", "rms", "within"}
                or type(record["count"]) is not int
                or record["count"] != (len(reserved) if label == "holdout" else middle_count)
                or not _valid_stats(record, options)):
            return False
    return all(guard["after"]["peak"][k] <= max(guard["before"]["peak"][k], options[k])
               and guard["holdout"]["peak"][k] <= r["peak"][k] for k in _METRICS)


def validate(meta, active, hints):
    """重建候选与邻点。复核点不能进入交接，原键、非候选和跨档变更均拒绝。"""
    from ._source_local import timeline

    data = meta["adaptive"]
    options, stats = data["options"], data["stats"]
    r = stats["neighbors"]
    guarded = options["neighbors"] in GUARDED
    fields = {"mode", "target_rate", "seed", "count", "total", "added", "removed", "peak", "rms", "within"}
    if guarded:
        fields.add("guard")
    if options["neighbors"] == "WINDOW":
        fields.add("windows")
    if options["neighbors"] in ("EDGE", "WINDOW"):
        fields.update(("shifts", "limit"))
    if (hints is None or "hints" not in stats or type(r) is not dict or r.keys() != fields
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
    sides = set(grid(start, end, seed, probes, held))
    if not _valid_stats(r, options):
        return None
    if guarded:
        extra, reserved = partition(start, end, seed, probes, held, sides)
        if set(added).intersection(reserved) or not _valid_guard(r, options, len(held), reserved):
            return None
        sides.update(extra)
        if r["mode"] in ("SELECT", "EDGE", "WINDOW"):
            sides.update(selection_grid(start, end, seed, probes, held, sides, stats["hints"]["keys"]))
        if r["mode"] in ("EDGE", "WINDOW"):
            from ._source_edge import edge_grid, validate
            sides.update(edge_grid(start, end, seed, probes, held, sides, stats["hints"]["keys"]))
            if not validate(data, start, end, probes, held, sides):
                return None
    if (r["count"] != len(sides) or r["total"] != len(probes)+len(held)+len(sides)
            or r["total"] > stats["hints"]["limit"] or any(t != _single(t) for t in checked(sides))
            or added and r["mode"] not in ("CORRECT", *GUARDED)):
        return None
    companions = {b for _, b in r.get("shifts", [])}
    if r["mode"] == "WINDOW":
        from ._source_window import validate as windows
        permitted = windows(meta, held, set(probes))
        if permitted is None:
            return None
        companions.update(permitted)
    if not set(added) <= sides | companions:
        return None
    times = {row["frame"] for row in data["samples"]}
    removed = set(seed)-times
    if (times-set(seed) != set(added) or r["removed"] != len(removed)
            or removed.intersection(stats["hints"]["keys"]) or removed and r["mode"] == "AUDIT"):
        return None
    return set(added)
