"""单块 UV 图集的确定性排布。只接收值快照，不操作宿主。"""

from copy import copy
from struct import pack, unpack

from ._core import checked
from ._uv_islands import analyze
from ._uv_overlap import _Exhausted, _charge, _cross_report


_MAX_WORK = 2_000_000
_PAD = 2**-21  # 预留单精度舍入空间，写入值仍按请求的实际间距逐对复核。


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


def _slot(rectangles, w, h, gap, budget):
    """从左边界及每个已有盒的右边界出发，沿 Y 轴寻找最低的空位。"""
    best = None
    obstacles = sorted(rectangles, key=lambda r: r[1])
    for x in checked(sorted({gap, *(r[2]+gap for r in rectangles)})):
        if x + w + gap > 1:
            break
        y = gap
        for a, b, c, d in checked(obstacles):
            _charge(budget)
            if x >= c+gap or x+w+gap <= a:
                continue
            if y+h+gap <= b:
                break
            y = max(y, d+gap)
        if y+h+gap <= 1 and (best is None or (y, x) < best):
            best = (y, x)
            if y == gap:
                break
    if best is not None:
        y, x = best
        return x, y, x+w, y+h


def _place(boxes, fixed, gap, budget):
    sizes = {key: (c-a, d-b) for key, (a, b, c, d) in boxes.items() if key not in fixed}
    order = sorted(sizes, key=lambda k: (-max(sizes[k]), -min(sizes[k]), k))
    max_size = max(max(size) for size in sizes.values())
    scale = min(1., (1-2*gap)/max_size)
    if scale <= 0:
        return None, None
    for _ in range(20):
        layout = {key: boxes[key] for key in sorted(fixed)}
        for key in checked(order):
            w, h = sizes[key]
            rect = _slot(layout.values(), w*scale, h*scale, gap, budget)
            if rect is None:
                break
            layout[key] = rect
        else:
            return layout, scale
        scale *= .85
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


def layout(geos, spec):
    """允许对的两个岛与所有带固定点的岛均原位保留，报告限制不改变实际范围。"""
    limit, margin, eps = spec["limit"], spec["margin"], spec["epsilon"]
    initial = overlaps(geos, spec)
    out = dict(overlap_before=initial, overlap_after=None, blockers=[], changed_loops=0,
               changed_objects=0, protected=[], placement_total=0, placements=[], scale=None)

    def blocked(reason):
        out["blockers"].append(reason)
        return out, {}

    if not initial["complete"]:
        return blocked("UV_INCOMPLETE")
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
        if _fits(boxes, fixed, margin, budget):
            if initial["unexpected"]:
                return blocked("PROTECTED_OVERLAP")
            out.update(scale=1., overlap_after=initial)
            return out, {}
        goal, scale = _place(boxes, fixed, max(margin, eps) + _PAD, budget)
        if goal is None:
            return blocked("NO_SPACE")
        proposed, updates = _moved(geos, goal, fixed, boxes, corners, scale)
        final = overlaps(proposed, spec)
        out.update(overlap_after=final, scale=scale)
        if not final["complete"]:
            return blocked("UV_INCOMPLETE")
        after, _, actual, _ = _collect(proposed, spec)
        if any(not _geometry_preserved(analyses[uid], after[uid], eps) for uid in checked(geos)):
            return blocked("ISLAND_OR_AREA_CHANGED")
        if final["unexpected"] or final["allowed"] != initial["allowed"]:
            return blocked("PROTECTED_OVERLAP")
        if not _fits(actual, fixed, margin, budget):
            return blocked("MARGIN_NOT_MET")
        movable = sorted(boxes.keys() - fixed)
        out.update(placement_total=len(movable), changed_objects=len(updates),
                   changed_loops=sum(map(len, updates.values())),
                   placements=[dict(island=list(k), before=list(boxes[k]), after=list(actual[k]))
                               for k in movable[:limit]])
        return out, updates
    except _Exhausted:
        return blocked("PACK_BUDGET_EXHAUSTED")
