"""为独立两节铰链选择插键时刻。只使用通道快照，根和所有祖先均按原动作求值。"""

from dataclasses import replace
from math import dist

from . import _ik_hinge
from ._adaptive import _MAX_PROBES, _Stop, inspect_segment
from ._adaptive_motion import Motion, _angles, _bend, points, pose
from ._core import checked
from ._keyframe_values import _EPS, _single
from ._support_fit import fit
from ._support_fk import position
from ._support_keys import evaluate, insert, schedule


def _keys(chain):
    return [(chain.links[i][0], "rotation_euler", 2) for i in (1, 0)]


def _issues(chains, target, settings):
    for index, chain in enumerate(chains):
        reason = _ik_hinge.validate(chain)
        if reason:
            yield dict(reason, support=index)
            continue
        for key in _keys(chain):
            name = key[0]
            if any(name in {link[0] for link in other.links}
                   for i, other in enumerate(chains) if i != index):
                yield dict(reason="IK_OVERLAP", support=index, bone=name)
            if key not in target:
                yield dict(reason="MISSING_TARGET_CHANNEL", support=index, bone=name)
            if settings[name]["locked"]:
                yield dict(reason="IK_LOCKED", support=index, bone=name)
            if any(p["value"] for i in (0, 1) for p in target.get((name, "rotation_euler", i), ())):
                yield dict(reason="IK_ROTATION", support=index, bone=name)


class _Local:
    def __init__(self, motion, settings, anchors):
        self.motion = motion
        self.spec = motion.spec
        self.target = motion.curves[1]
        self.anchors = anchors
        self.tol = self.spec["tolerance"]
        self.settings = settings
        self.cache, self.changes, self.knots = {}, {}, []
        self.count = self.conflicts = 0
        self.bound = self.angle_peak = 0.
        self.index = None
        self.issues = []

    def stop(self, frame, reason, **details):
        self.issues.append(dict(frame=frame, reason=reason, support=self.index, **details))
        raise _Stop

    def read(self, t):
        if t not in self.cache:
            if len(self.cache) >= _MAX_PROBES:
                self.stop(t, "SAMPLE_LIMIT")
            _, requests, rows = self.motion.sample(t)
            goals = []
            for (_, start), row in zip(self.motion.origins, rows, strict=True):
                goals.append(start if self.spec["mode"] == "PLANT" else
                             [x+y for x, y in zip(start, row["expected_delta"], strict=True)])
            if (len(requests) > 1 and any(row["error"] > self.tol for row in rows)
                    and fit(requests)[1] > self.tol):
                self.conflicts += 1
            self.cache[t] = goals, [row["error"] for row in rows]
        return self.cache[t]

    def check_limits(self, t, angles):
        for (name, _, _), angle in zip(self.keys, angles, strict=True):
            limits = self.settings[name]["limits"]
            if limits and not limits[0] <= angle <= limits[1]:
                self.stop(t, "IK_JOINT_LIMIT", bone=name, angle=angle, limits=limits)
        side = _ik_hinge.branch(self.chain, angles[1])
        if side is None or (self.side is not None and side != self.side):
            self.stop(t, "IK_SINGULAR", bone=self.keys[1][0])
        self.side = side

    def angles(self, t):
        return [evaluate(self.target[key], t) for key in self.keys]

    def error(self, t, angles):
        goal = self.read(t)[0][self.index]
        location, rotations = pose(self.target, t)
        for key, value in zip(self.keys, angles, strict=True):
            rotations[key[0]] = [0., 0., value]
        return dist(position(self.chain, location, rotations), goal)

    def refine(self, a, b, u, v, depth):
        # 铰链的角行程须按新端点重算。祖先和源仍按同一原键段内的线性插值。
        turns = _angles(self.target, a, b)
        for (name, _, _), x, y in zip(self.keys, u, v, strict=True):
            turns[name] = abs(x-y)
        bend = _bend(self.chain, turns)
        if self.spec["mode"] == "MATCH_SOURCE":
            source = self.motion.chains[0][self.index]
            bend += self.motion.world_scale*_bend(source, _angles(self.motion.curves[0], a, b))

        def probe(t):
            f = (t-a)/(b-a)
            return self.error(t, [x+(y-x)*f for x, y in zip(u, v, strict=True)])

        witness, bound = inspect_segment(a, b, bend/(b-a)**2, self.tol, probe, self.stop)
        if witness is None:
            self.bound = max(self.bound, bound)
            return
        t = _single(witness)
        if min(t-a, b-t) <= _EPS:
            self.stop(t, "TIME_PRECISION")
        location, rotations = pose(self.target, t)
        goal = self.read(t)[0][self.index]
        angles, issue = _ik_hinge.solve(self.chain, location, rotations, goal, self.spec["max_angle"])
        if issue:
            self.stop(t, **issue)
        if depth > self.spec["max_depth"]:
            self.stop(t, "DEPTH_LIMIT")
        if len(self.knots) >= self.spec["max_keys"]:
            self.stop(t, "KEY_LIMIT")
        values = [_single(x) for x in angles]
        self.check_limits(t, values)
        delta = max(abs(x-y) for x, y in zip(values, self.angles(t), strict=True))
        after = self.error(t, values)
        if delta > self.spec["max_angle"] or after > self.tol:
            self.stop(t, "VALUE_PRECISION")
        self.angle_peak = max(self.angle_peak, delta)
        self.knots.append(dict(support=self.index, frame=t, depth=depth, values=values, angle=delta,
                               before=self.read(t)[1][self.index], after=after))
        self.refine(a, t, u, values, depth+1)
        self.refine(t, b, values, v, depth+1)

    def single(self, index, chain):
        self.index, self.chain, self.keys, self.side = index, chain, _keys(chain), None
        for t in checked(self.anchors):
            self.check_limits(t, self.angles(t))
        added = [{}, {}]
        for a, b in checked(zip(self.anchors, self.anchors[1:])):
            first = len(self.knots)
            self.refine(a, b, self.angles(a), self.angles(b), 1)
            if len(self.knots) > first:
                for i, column in enumerate(added):
                    column.update((row["frame"], row["values"][i]) for row in self.knots[first:])
                    for t in (a, b):
                        column[t] = self.angles(t)[i]
        for key, column in zip(self.keys, added, strict=True):
            original = self.target[key]
            for p in checked(original):
                column.pop(p["frame"], None)
            if not column:
                continue
            self.count += len(column)
            if self.count > self.spec["max_keys"]:
                self.stop(None, "KEY_LIMIT")
            values, reasons = insert(original, column)
            if reasons:
                self.stop(None, reasons[0])
            self.changes[key] = values

    def verify(self):
        """以实际存储角度重算全部已探测时刻。补稀疏通道边界键造成的舍入另加上界。"""
        merged = {**self.target, **self.changes}
        chains = self.motion.chains[1]
        peaks = [dict(before=0., after=0.) for _ in chains]
        rounding = 0.
        for i, chain in enumerate(chains):
            self.index, self.chain, self.keys, self.side = i, chain, _keys(chain), None
            for t in checked(self.anchors):
                actual = [evaluate(merged[k], t) for k in self.keys]
                self.check_limits(t, actual)
                du, dv = [abs(x-y) for x, y in zip(actual, self.angles(t), strict=True)]
                if max(du, dv) > self.spec["max_angle"]:
                    self.stop(t, "VALUE_PRECISION")
                self.angle_peak = max(self.angle_peak, du, dv)
                rounding = max(rounding, (dist(chain.links[0][2], (0, 0, 0))*du +
                                          chain.tip[1]*(du+dv))*chain.scale)
        for t, (goals, before) in checked(self.cache.items()):
            for peak, goal, old, new in zip(peaks, goals, before, points(chains, merged, t), strict=True):
                peak["before"] = max(peak["before"], old)
                peak["after"] = max(peak["after"], dist(goal, new))
        error = max(p["after"] for p in peaks)
        if max(error, self.bound+rounding) > self.tol:
            self.stop(None, "VALUE_PRECISION")
        return merged, dict(error=error, linear_bound=self.bound+rounding, per_support=peaks)


def solve(spec, scale, root, chains, curves, current, *, settings):
    """每支单独插键，在同一组时间复查所有支撑。任一支受阻时整批无改动。"""
    anchors, _, blockers = schedule(*curves, spec["start"], spec["end"], 2)
    info = dict(anchor_total=len(anchors), sample_total=0, refinement_total=0, conflict_total=0,
                root_conflicts=0, conflicts=[], items=[], next_offset=None)
    if blockers:
        return info, {}, None, blockers
    motion = Motion(spec, scale, root, chains, curves)
    work = _Local(motion, settings, anchors)
    work.issues.extend(_issues(chains[1], curves[1], settings))
    try:
        for t in checked(anchors):
            for i, error in enumerate(work.read(t)[1]):
                if error > work.tol:
                    work.issues.append(dict(frame=t, support=i, reason="PROTECTED_ANCHOR", error=error))
        if not work.issues:
            for index, chain in enumerate(chains[1]):
                work.single(index, chain)
            merged, info["predicted"] = work.verify()
    except _Stop:
        pass
    offset, limit = spec["offset"], spec["limit"]
    info.update(sample_total=len(work.cache)-len(anchors), conflict_total=len(work.issues),
                root_conflicts=work.conflicts)
    if work.issues:
        info.update(conflicts=work.issues[offset:offset+limit],
                    next_offset=offset+limit if offset+limit < len(work.issues) else None)
        return info, {}, None, list(dict.fromkeys(r["reason"] for r in work.issues))
    rows = sorted(work.knots, key=lambda r: (r["frame"], r["support"]))
    info.update(refinement_total=len({r["frame"] for r in rows}), item_total=len(rows),
                items=rows[offset:offset+limit], next_offset=offset+limit if offset+limit < len(rows) else None,
                angle_peak=work.angle_peak, depth_used=max((r["depth"] for r in rows), default=0),
                before_peak=max(p["before"] for p in info["predicted"]["per_support"]))
    dst = chains[1][0]
    root_chain = replace(dst, links=dst.links[-1:], tip=(0., 0., 0.))
    check = dict(source=points(chains[0], curves[0], current), before=points(chains[1], curves[1], current),
                 after=points(chains[1], merged, current), root=points([root_chain], curves[1], current)[0],
                 tolerance=min(work.tol, 2e-5))
    return info, work.changes, check, []
