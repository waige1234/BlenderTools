"""单块 UV 图集的确定性排布。只接收值快照，不操作宿主。"""

from copy import copy
from math import isfinite
from struct import pack, unpack

from ._core import checked
from ._uv_clearance import IncompleteProfile, IslandDistances
from ._uv_islands import analyze
from ._uv_overlap import _Exhausted, _charge, _cross_report


_MAX_WORK = 2_000_000
_PAD = 2**-21  # 预留单精度舍入空间，写入值仍按请求的实际间距逐对复核。


def pixel_clearance(boxes, allowed, size, margin_px, limit=10, *, fixed=frozenset(), budget=None,
                    profiles=None):
    """先比较包围盒。提供面轮廓时，对间距不足或位于临界值的岛对做精确复核。"""
    width, height = size
    budget = [_MAX_WORK] if budget is None else budget
    keys = sorted(boxes)
    distances = IslandDistances(profiles, size, budget) if profiles is not None and margin_px else None
    border = gap = box_gap = None
    refined = cleared = 0
    count = protected = 0
    anchors, movable = [], []

    def conflict(kind, endpoints, value, required):
        nonlocal count, protected
        if value >= required:
            return
        held = all(k in fixed for k in endpoints)
        count += 1
        protected += int(held)
        rows = anchors if held else movable
        if len(rows) < limit:
            rows.append(dict(kind=kind, islands=[list(k) for k in endpoints], actual_px=value,
                             required_px=required, protected=held))

    complete, exhausted = bool(keys), False
    try:
        for i, key in enumerate(checked(keys)):
            _charge(budget)
            a, b, c, d = boxes[key]
            if not all(isfinite(z) for z in (a, b, c, d)) or a >= c or b >= d:
                complete = False
                break
            value = min(a*width, (1-c)*width, b*height, (1-d)*height)
            border = value if border is None else min(border, value)
            conflict("BORDER", (key,), value, margin_px)
            for j in checked(range(i)):
                _charge(budget)
                other = keys[j]
                if (other, key) in allowed or (key, other) in allowed:
                    continue
                x, y, u, v = boxes[other]
                value = max(0., max(a-u, x-c)*width, max(b-v, y-d)*height)
                box_gap = value if box_gap is None else min(box_gap, value)
                if distances is not None and value <= 2*margin_px:
                    coarse = value
                    value = distances.distance(other, key)
                    refined += 1
                    cleared += int(coarse < 2*margin_px <= value)
                gap = value if gap is None else min(gap, value)
                conflict("GAP", (other, key), value, 2*margin_px)
    except _Exhausted:
        complete, exhausted = False, True
    except IncompleteProfile:
        complete = False
    return dict(complete=complete, budget_exhausted=exhausted,
                status="INCOMPLETE" if not complete else "FAIL" if count else "PASS",
                distance_metric="CHEBYSHEV", box_min_gap_px=box_gap if complete else None,
                refined_pairs=refined, cleared_pairs=cleared,
                min_border_px=border if complete else None, min_gap_px=gap if complete else None,
                conflict_total=count if complete else None, protected_conflicts=protected if complete else None,
                conflicts=(anchors+movable)[:limit], truncated=count > limit)


def _self_report(geos, epsilon, limit):
    from ._uv_self_overlap import inspect_self

    known, items, incomplete = 0, [], []
    for uid, geo in checked(sorted(geos.items())):
        result = inspect_self(geo, epsilon, limit)
        if not result["complete"]:
            incomplete.append(uid)
        known += result["known_total"]
        items.extend(dict(uid=uid, **item) for item in result["items"][:limit-len(items)])
    return dict(complete=not incomplete, total=known if not incomplete else None,
                known_total=known, items=items, truncated=known > limit, incomplete_uids=incomplete)


def overlaps(geos, spec):
    entries = ((dict(uid=uid, layer=spec["layer"] if geo is not None else None,
                     issues=[] if geo is not None else ["UV_LAYER_NOT_FOUND"]), geo)
               for uid, geo in sorted(geos.items()))
    allowed = {(tuple(a), tuple(b)) for a, b in spec["allow_pairs"]}
    context = dict(epsilon=spec["epsilon"], layer=spec["layer"])
    return _cross_report(entries, context, allowed, 0, spec["limit"], include_within=True)


def _inside(box, margin):
    a, b, c, d = box
    return min(a, b, 1-c, 1-d) >= margin


def _fits(boxes, fixed, margin, budget):
    for key, (a, b, c, d) in checked(boxes.items()):
        if key in fixed:
            continue
        if not _inside((a, b, c, d), margin):
            return False
        for other, (x, y, u, v) in checked(boxes.items()):
            _charge(budget)
            if other != key and max(x-c, y-d, a-u, b-v) < margin:
                return False
    return True


def _slot(rectangles, w, h, edge, gap, budget):
    """从左边界及每个已有盒的右边界出发，沿 Y 轴寻找最低的空位。"""
    best = None
    mx, my = edge
    gx, gy = gap
    obstacles = sorted(rectangles, key=lambda r: r[1])
    for x in checked(sorted({mx, *(r[2]+gx for r in rectangles)})):
        if x + w + mx > 1:
            break
        y = my
        for a, b, c, d in checked(obstacles):
            _charge(budget)
            if x >= c+gx or x+w+gx <= a:
                continue
            if y+h+gy <= b:
                break
            y = max(y, d+gy)
        if y+h+my <= 1 and (best is None or (y, x) < best):
            best = (y, x)
            if y == my:
                break
    if best is not None:
        y, x = best
        return x, y, x+w, y+h


def _place(boxes, fixed, edge, gap, budget, refinement=None):
    sizes = {key: (c-a, d-b) for key, (a, b, c, d) in boxes.items() if key not in fixed}
    order = sorted(sizes, key=lambda k: (-max(sizes[k]), -min(sizes[k]), k))
    scale = min(1., *((1-2*edge[i])/max(size[i] for size in sizes.values()) for i in range(2)))
    if scale <= 0:
        return None, None
    def attempt(scale):
        layout = {key: boxes[key] for key in sorted(fixed)}
        for key in checked(order):
            w, h = sizes[key]
            rect = _slot(layout.values(), w*scale, h*scale, edge, gap, budget)
            if rect is None:
                return None
            layout[key] = rect
        return layout

    upper = scale
    for _ in range(20):
        goal = attempt(scale)
        if goal is not None:
            if refinement is not None:
                # 只保留排布成功的候选。启发式装箱非全局单调，不宣称找到了全局最优。
                initial = scale
                steps = 0
                while steps < 12 and upper-scale > _PAD:
                    steps += 1
                    mid = (scale+upper)/2
                    trial = attempt(mid)
                    if trial is None:
                        upper = mid
                    else:
                        goal, scale = trial, mid
                refinement.update(baseline_scale=initial, steps=steps,
                                  movable_area_ratio=(scale/initial)**2)
            return goal, scale
        upper, scale = scale, scale*.85
    return None, None


def _collect(geos, spec):
    analyses, corners, boxes, pinned = {}, {}, {}, set()
    for uid, geo in checked(geos.items()):
        analysis = analyses[uid] = analyze(geo, spec["epsilon"], spec["limit"])
        for island, faces in checked(analysis.groups.items()):
            key = (uid, island)
            loops = corners[key] = [i for f in faces for i in checked(analysis.corners(f))]
            if any(geo.pins[i] for i in checked(loops)):
                pinned.add(key)
            us, vs = zip(*(geo.uv[i] for i in checked(loops)))
            boxes[key] = min(us), min(vs), max(us), max(vs)
    return analyses, corners, boxes, pinned


def _moved(geos, layout, fixed, boxes, corners, scale):
    proposed, updates = {}, {}
    for uid, geo in checked(geos.items()):
        proposed[uid] = copy(geo)
        proposed[uid].uv = geo.uv.copy()
    for key, (x, y, _, _) in checked(layout.items()):
        if key in fixed:
            continue
        uid, island = key
        a, b = boxes[key][:2]
        for i in checked(corners[key]):
            u, v = geos[uid].uv[i]
            point = unpack("!ff", pack("!ff", x+(u-a)*scale, y+(v-b)*scale))
            if point != (u, v):
                proposed[uid].uv[i] = updates.setdefault(uid, {})[i] = point
    return proposed, updates


def _geometry_preserved(before, after, epsilon):
    if before.groups != after.groups or before.split_ids != after.split_ids:
        return False
    for f, area in enumerate(checked(before.areas)):
        new = after.areas[f]
        if min(abs(area), abs(new)) <= epsilon**2 or (area < 0) != (new < 0):
            return False
    return True


def _pixels(boxes, fixed, spec, budget, analyses):
    pairs = {(tuple(a), tuple(b)) for a, b in spec["allow_pairs"]}
    profiles = {(uid, key): (info.geo.uv, info.starts, faces)
                for uid, info in analyses.items() for key, faces in checked(info.groups.items())}
    return pixel_clearance(boxes, pairs, spec["image_size"], spec["margin_px"],
                           spec["limit"], fixed=fixed, budget=budget, profiles=profiles)


def read_checks(geos, spec):
    """从本次实际坐标重新测量，避免把预检数值当作写入后的读数。"""
    report = dict(self_overlap=_self_report(geos, spec["epsilon"], spec["limit"]))
    if "image_size" in spec:
        analyses, _, boxes, pinned = _collect(geos, spec)
        fixed = pinned | {tuple(end) for pair in spec["allow_pairs"] for end in pair}
        report["pixel"] = _pixels(boxes, fixed, spec, None, analyses)
    return report


def layout(geos, spec):
    """允许对的两个岛与所有带固定点的岛均原位保留，报告限制不改变实际范围。"""
    limit, margin, eps = spec["limit"], spec["margin"], spec["epsilon"]
    initial = overlaps(geos, spec)
    initial_self = _self_report(geos, eps, limit)
    out = dict(overlap_before=initial, overlap_after=None, blockers=[], changed_loops=0,
               self_before=initial_self, self_after=None, changed_objects=0, protected=[],
               placement_total=0, placements=[], scale=None)
    pixels = "image_size" in spec
    if pixels:
        size, p = spec["image_size"], spec["margin_px"]
        out.update(image_size=size, margin_px=p, border_uv=[p/n for n in size], gap_uv=[2*p/n for n in size],
                   pixel_before=None, pixel_after=None)

    def blocked(reason):
        out["blockers"].append(reason)
        return out, {}

    if not initial["complete"]:
        return blocked("UV_INCOMPLETE")
    if not initial_self["complete"]:
        return blocked("SELF_OVERLAP_INCOMPLETE")
    if initial_self["known_total"]:
        return blocked("SELF_OVERLAP")
    if any(not row["island_count"] for row in initial["objects"]):
        return blocked("EMPTY_UV")
    if initial["allowed"] != len(spec["allow_pairs"]):
        return blocked("ALLOW_PAIR_NOT_OVERLAPPING")
    analyses, corners, boxes, pinned = _collect(geos, spec)
    allowed = {tuple(end) for pair in spec["allow_pairs"] for end in pair}
    fixed = allowed | pinned
    out.update(protected_total=len(fixed), pinned_islands=len(pinned), allowed_islands=len(allowed),
               protected=[dict(island=list(k), pinned=k in pinned, allowed=k in allowed)
                          for k in sorted(fixed)[:limit]])
    if any(not _inside(boxes[key], 0) for key in checked(fixed)):
        return blocked("PROTECTED_OUTSIDE_TILE")
    if any(abs(a) <= eps**2 for info in analyses.values() for a in checked(info.areas)):
        return blocked("DEGENERATE_FACE")
    budget = [_MAX_WORK]
    try:
        if pixels:
            current = out["pixel_before"] = _pixels(boxes, fixed, spec, budget, analyses)
            if not current["complete"]:
                return blocked("PACK_BUDGET_EXHAUSTED" if current["budget_exhausted"] else "UV_INCOMPLETE")
            if current["protected_conflicts"]:
                return blocked("PROTECTED_MARGIN")
            fits = not current["conflict_total"] and not initial["unexpected"]
            edge = tuple(v + _PAD for v in out["border_uv"])
            gap = tuple(max(v, eps) + _PAD for v in out["gap_uv"])
        else:
            fits = _fits(boxes, fixed, margin, budget)
            gap = edge = (max(margin, eps) + _PAD,) * 2
        if fits or len(fixed) == len(boxes):
            if initial["unexpected"]:
                return blocked("PROTECTED_OVERLAP")
            if pixels:
                out["pixel_after"] = current
            out.update(scale=1., overlap_after=initial, self_after=initial_self)
            return out, {}
        refinement = out.setdefault("optimization", {}) if spec.get("optimize") else None
        goal, scale = _place(boxes, fixed, edge, gap, budget, refinement)
        if goal is None:
            return blocked("NO_SPACE")
        proposed, updates = _moved(geos, goal, fixed, boxes, corners, scale)
        final = overlaps(proposed, spec)
        final_self = _self_report(proposed, eps, limit)
        out.update(overlap_after=final, self_after=final_self, scale=scale)
        if not final["complete"]:
            return blocked("UV_INCOMPLETE")
        if not final_self["complete"]:
            return blocked("SELF_OVERLAP_INCOMPLETE")
        if final_self["known_total"]:
            return blocked("SELF_OVERLAP")
        after, _, actual, _ = _collect(proposed, spec)
        if any(not _geometry_preserved(analyses[uid], after[uid], eps) for uid in checked(geos)):
            return blocked("ISLAND_OR_AREA_CHANGED")
        if final["unexpected"] or final["allowed"] != initial["allowed"]:
            return blocked("PROTECTED_OVERLAP")
        if pixels:
            proposed_margin = out["pixel_after"] = _pixels(actual, fixed, spec, budget, after)
            if not proposed_margin["complete"]:
                return blocked("PACK_BUDGET_EXHAUSTED" if proposed_margin["budget_exhausted"] else "UV_INCOMPLETE")
            fits = not proposed_margin["conflict_total"]
        else:
            fits = _fits(actual, fixed, margin, budget)
        if not fits:
            return blocked("MARGIN_NOT_MET")
        movable = sorted(boxes.keys() - fixed)
        out.update(placement_total=len(movable), changed_objects=len(updates),
                   changed_loops=sum(map(len, updates.values())),
                   placements=[dict(island=list(k), before=list(boxes[k]), after=list(actual[k]))
                               for k in movable[:limit]])
        return out, updates
    except _Exhausted:
        return blocked("PACK_BUDGET_EXHAUSTED")
