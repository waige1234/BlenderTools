"""线性键之间的世界空间支撑误差，按目标根的局部位置通道生成增量。"""

from math import dist, hypot

from ._core import checked
from ._retarget_motion import _sub
from ._support_fk import map_offset, position, root_offset
from ._support_keys import evaluate, insert, schedule


def _pose(chain, curves, frame):
    location, rotations = [0.] * 3, {}
    for (bone, prop, i), points in checked(curves.items()):
        vector = location if prop == "location" else rotations.setdefault(bone, [0.] * 3)
        vector[i] = evaluate(points, frame)
    return location, position(chain, location, rotations)


def _sample(spec, chains, curves, origins, scale, frame):
    src, dst = chains
    _, a = _pose(src, curves[0], frame)
    location, b = _pose(dst, curves[1], frame)
    source, target = _sub(a, origins[0]), _sub(b, origins[1])
    expected = map_offset(src, dst, scale, source)
    extra = _sub(target, expected)
    error = target if spec["mode"] == "PLANT" else extra
    return dict(frame=frame, source_delta=source, expected_delta=expected, target_delta=target,
                extra_delta=extra, source_drift=hypot(*source), expected_drift=hypot(*expected),
                target_drift=hypot(*target), extra=hypot(*extra), error=hypot(*error)), location, error


def _peaks(rows):
    return {k: max(r[k] for r in rows)
            for k in ("source_drift", "expected_drift", "target_drift", "extra", "error")}


def solve(spec, scale, root, chains, curves, current):
    """首时刻为固定参照。已有关联键时刻全部保护，不能用移动旧键来满足目标。"""
    a, b = curves
    anchors, samples, blockers = schedule(a, b, spec["start"], spec["end"], spec["subdivisions"])
    info = dict(anchor_total=len(anchors), sample_total=len(samples), items=[], next_offset=None)
    if blockers:
        return info, {}, None, blockers
    origins = [_pose(chain, values, anchors[0])[1] for chain, values in zip(chains, curves, strict=True)]
    before, after = [], []
    tol = spec["tolerance"]
    protected = [_sample(spec, chains, curves, origins, scale, f)[0] for f in checked(anchors)]
    conflicts = [r for r in protected if r["error"] > tol]
    info.update(anchor_peaks=_peaks(protected), conflict_total=len(conflicts),
                anchor_conflicts=conflicts[:spec["limit"]])
    if conflicts:
        blockers.append("PROTECTED_ANCHOR")
    # 每个分量独立决定是否要加键。其他分量的半途原键也必须保持当时的根位置。
    axes = {(root, "location", i): {} for i in range(3)}
    active = set()
    for frame in checked(samples):
        row, location, error = _sample(spec, chains, curves, origins, scale, frame)
        before.append(row)
        needs = row["error"] > tol
        if needs and row["error"] > spec["max_correction"]:
            blockers.append("CORRECTION_LIMIT")
        correction = root_offset(chains[1], [-v for v in error]) if needs else [0.] * 3
        for key, values in axes.items():
            i = key[2]
            if key in b:
                values[frame] = location[i] + correction[i]
                if correction[i]:
                    active.add(key)
    info.update(before_peaks=_peaks(before))
    merged = b.copy()
    changes = {}
    for key, additions in axes.items():
        if key not in active:
            continue
        original = b[key]
        existing = {p["frame"] for p in original}
        for t in checked(anchors):
            if t not in existing:
                additions[t] = evaluate(original, t)
        result, reasons = insert(original, additions)
        blockers.extend(reasons)
        if not reasons:
            changes[key] = merged[key] = result
    for frame in checked(anchors):
        if dist(_pose(chains[1], b, frame)[1], _pose(chains[1], merged, frame)[1]) > tol:
            blockers.append("ANCHOR_PRECISION")
    for row in checked(before):
        new = _sample(spec, chains, (a, merged), origins, scale, row["frame"])[0]
        after.append(new)
        displacement = dist(new["target_delta"], row["target_delta"])
        row.update(correction=displacement, predicted_drift=new["target_drift"],
                   predicted_extra=new["extra"], predicted_error=new["error"])
        if new["error"] > tol:
            blockers.append("MISSING_TARGET_CHANNEL" if any(k not in b for k in axes) else "VALUE_PRECISION")
        if displacement > spec["max_correction"]:
            blockers.append("CORRECTION_LIMIT")
    offset, limit = spec["offset"], spec["limit"]
    info.update(items=before[offset:offset+limit], predicted=_peaks(after),
                correction_peak=max(r["correction"] for r in before),
                next_offset=offset+limit if offset+limit < len(before) else None)
    if blockers:
        return info, {}, None, list(dict.fromkeys(blockers))
    check = dict(source=[_pose(chains[0], a, current)[1]], before=[_pose(chains[1], b, current)[1]],
                 after=[_pose(chains[1], merged, current)[1]], tolerance=tol)
    return info, changes, check, []
