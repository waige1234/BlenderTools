"""以世界空间残差选择加密时刻。独立检查新增点之间的误差，不切换场景时间。"""

from math import dist, hypot

from ._adaptive_motion import Motion, points
from ._core import check_time, checked
from ._keyframe_values import _EPS, _single
from ._support_fit import fit
from ._support_keys import evaluate, insert, schedule


_ZERO = (0., 0., 0.)
_MAX_PROBES = 8192
_MAX_CHECK_DEPTH = 12


class _Stop(Exception):
    """触及预算时整批停止，不返回部分可执行计划。"""


def _error(requests, shift):
    return max(dist(v, shift) for v in requests)


def inspect_segment(a, b, bend, tolerance, probe, stop):
    """返回超差时刻或线性分段估计。bend 为按帧计的二阶导数上界。"""
    stack = [(a, b, probe(a), probe(b), 0)]
    bound = 0.
    while stack:
        left, right, lo, hi, depth = stack.pop()
        mid = (left+right)/2
        err = probe(mid)
        if err > tolerance:
            return mid, None
        for x, y, ex, ey in ((left, mid, lo, err), (mid, right, err, hi)):
            # 弦与真实位移之差不超过 max|P''| h²/8。端点范数取较大值。
            estimate = max(ex, ey) + bend*(y-x)**2/8
            if estimate <= tolerance:
                bound = max(bound, estimate)
            elif depth >= _MAX_CHECK_DEPTH:
                stop(mid, "PROBE_LIMIT")
            else:
                stack.append((x, y, ex, ey, depth+1))
    return None, bound


class _Refinement:
    def __init__(self, motion, anchors):
        self.motion = motion
        self.spec = motion.spec
        self.tol = self.spec["tolerance"]
        self.anchors = anchors
        self.cache = {}
        self.knots = {}
        self.issues = []
        self.max_bound = 0.

    def read(self, frame):
        check_time()
        if frame not in self.cache:
            if len(self.cache) >= _MAX_PROBES:
                self.stop(frame, "SAMPLE_LIMIT")
            self.cache[frame] = self.motion.sample(frame)
        return self.cache[frame]

    def stop(self, frame, reason):
        self.issues.append(dict(frame=frame, reason=reason))
        raise _Stop

    def inspect(self, a, b, u, v, bend):
        """端点偏移为 u、v。优先检查中点，对仍可能超过容差的半段继续取样。"""
        def probe(t):
            k = (t-a)/(b-a)
            shift = [(1-k)*x + k*y for x, y in zip(u, v, strict=True)]
            return _error(self.read(t)[1], shift)

        witness, bound = inspect_segment(a, b, bend, self.tol, probe, self.stop)
        if witness is not None:
            return witness
        self.max_bound = max(self.max_bound, bound)
        return None

    def refine(self, a, b, u, v, bend, depth):
        witness = self.inspect(a, b, u, v, bend)
        if witness is None:
            return
        frame = _single(witness)
        if min(frame-a, b-frame) <= _EPS:
            self.stop(frame, "TIME_PRECISION")
        location, requests, _ = self.read(frame)
        choice, issue = self.motion.choose(location, requests)
        if issue:
            self.issues.append(dict(issue, frame=frame))
            return
        if depth > self.spec["max_depth"]:
            self.stop(frame, "DEPTH_LIMIT")
        if len(self.knots) >= self.spec["max_keys"]:
            self.stop(frame, "KEY_LIMIT")
        values, shift = choice
        self.knots[frame] = dict(frame=frame, left=a, right=b, depth=depth, values=values,
                                 offset=shift, correction=hypot(*shift),
                                 before=_error(requests, _ZERO), after=_error(requests, shift))
        self.refine(a, frame, u, shift, bend, depth+1)
        self.refine(frame, b, shift, v, bend, depth+1)

    def run(self):
        for t in checked(self.anchors):
            requests = self.read(t)[1]
            error = _error(requests, _ZERO)
            if error > self.tol:
                self.issues.append(dict(frame=t, reason="PROTECTED_ANCHOR", error=error))
                _, radius = fit(requests)
                if radius > self.tol:
                    self.issues.append(dict(frame=t, reason="MULTI_SUPPORT_CONFLICT",
                                            radius=radius, requests=requests))
        for a, b in checked(zip(self.anchors, self.anchors[1:])):
            if any(_error(self.read(t)[1], _ZERO) > self.tol for t in (a, b)):
                continue
            bend = self.motion.bend(a, b)/(b-a)**2
            self.refine(a, b, _ZERO, _ZERO, bend, 1)

    def merge(self):
        """未加密的原段不插键。稀疏分量只在与加密段相邻的保护边界补原插值。"""
        target = self.motion.curves[1]
        changes, count = {}, 0
        for i in self.motion.indices:
            key = self.motion.keys[i]
            original = target[key]
            existing = {r["frame"] for r in original}
            added = {}
            for t, knot in checked(self.knots.items()):
                added[t] = knot["values"][i]
                for boundary in (knot["left"], knot["right"]):
                    if boundary not in existing and boundary not in self.knots:
                        added[boundary] = evaluate(original, boundary)
            if not any(value != _single(evaluate(original, t)) for t, value in checked(added.items())):
                continue
            count += len(added)
            if count > self.spec["max_keys"]:
                self.stop(None, "KEY_LIMIT")
            values, reasons = insert(original, added)
            if reasons:
                self.stop(None, reasons[0])
            changes[key] = values
        return changes

    def verify(self, merged):
        # 从最终曲线重新取根位置，覆盖所有保护时刻和所有测试过的子帧，包含单精度舍入。
        peaks = [dict(before=0., after=0., target_drift=0., extra=0.) for _ in self.motion.chains[0]]
        anchors = set(self.anchors)
        anchor_error = rounding = 0.
        for t, (location, requests, rows) in checked(self.cache.items()):
            actual = [evaluate(merged[key], t) if key in merged else 0. for key in self.motion.keys]
            shift = self.motion.offset(location, actual)
            if t in anchors:
                anchor_error = max(anchor_error, hypot(*shift))
            elif t in self.knots:
                rounding = max(rounding, dist(shift, self.knots[t]["offset"]))
            for peak, req, row in zip(peaks, requests, rows, strict=True):
                peak["before"] = max(peak["before"], row["error"])
                peak["after"] = max(peak["after"], dist(req, shift))
                for key, prop in (("target_drift", "target_delta"), ("extra", "extra_delta")):
                    peak[key] = max(peak[key], hypot(*(v+x for v, x in zip(row[prop], shift, strict=True))))
        error = max(p["after"] for p in peaks)
        # 实际插入轨与规划轨的平移差在每个子段是线性的，只需把端点舍入差加到估计中。
        estimate = self.max_bound + max(rounding, anchor_error)
        if estimate > self.tol or error > self.tol:
            self.stop(None, "VALUE_PRECISION")
        return dict(error=error, per_support=peaks, anchor_shift=anchor_error, linear_bound=estimate)


def solve(spec, scale, root, chains, curves, current):
    """先保护两端已有键，再按误差递归插键，预算或任一支撑失败时禁止部分提交。"""
    anchors, _, blockers = schedule(*curves, spec["start"], spec["end"], 2)
    info = dict(anchor_total=len(anchors), sample_total=0, refinement_total=0, conflict_total=0,
                conflicts=[], items=[], next_offset=None)
    if blockers:
        return info, {}, None, blockers
    motion = Motion(spec, scale, root, chains, curves)
    work = _Refinement(motion, anchors)
    changes = {}
    try:
        work.run()
        if not work.issues:
            changes = work.merge()
            merged = dict(curves[1])
            merged.update(changes)
            info["predicted"] = work.verify(merged)
    except _Stop:
        pass
    offset, limit = spec["offset"], spec["limit"]
    info.update(sample_total=len(work.cache)-len(anchors), conflict_total=len(work.issues),
                conflicts=work.issues[offset:offset+limit])
    if work.issues:
        info["next_offset"] = offset+limit if offset+limit < len(work.issues) else None
        return info, {}, None, list(dict.fromkeys(row["reason"] for row in work.issues))
    rows = sorted(work.knots.values(), key=lambda r: r["frame"])
    info.update(refinement_total=len(rows), items=rows[offset:offset+limit],
                next_offset=offset+limit if offset+limit < len(rows) else None,
                correction_peak=max((r["correction"] for r in rows), default=0.),
                depth_used=max((r["depth"] for r in rows), default=0),
                before_peak=max(p["before"] for p in info["predicted"]["per_support"]))
    check = dict(source=points(chains[0], curves[0], current), before=points(chains[1], curves[1], current),
                 after=points(chains[1], merged, current), tolerance=min(spec["tolerance"], 2e-5))
    return info, changes, check, []
