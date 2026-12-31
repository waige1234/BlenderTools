"""在核心像素格或真实 UV 三角形上求连续过滤极值，并为固定布局搜索扩边。"""

from fractions import Fraction
from functools import lru_cache
from math import ceil, floor
from pathlib import Path

from ._atlas_edges import _scan
from ._atlas_margin import donors
from ._atlas_mipmaps import _tile_reader
from ._atlas_surface import contours, scan, validate_probes
from ._core import QueryError, check_time
from ._queries import _invalid


def _identity(mapping, tag):
    if not mapping:
        return dict(member=tag-1)
    member, island = mapping[tag-1]
    return dict(member=member-1, island=island)


def _axis(t, s, n, nearest):
    if nearest:
        return ((min(n-1, int(t//(2*s))), 2*s),)
    i, r = divmod(t-s, 2*s)
    if i < 0:
        return ((0, 2*s),)
    if i >= n-1 or not r:
        return ((min(i, n-1), 2*s),)
    return ((i, 2*s-r), (i+1, r))


def _tiles(tags, w, sx, sy, pixels):
    if pixels is not None:
        return _tile_reader(pixels, tags, w, sx, sy, False)

    @lru_cache(maxsize=2048)
    def tile(i, j):
        counts = {}
        for y in range(j*sy, (j+1)*sy):
            if not y % 256:
                check_time()
            start = y*w+i*sx
            for k in range(start, start+sx):
                if not k % 8192:
                    check_time()
                tag = tags[k]
                if tag not in counts:
                    counts[tag] = [0]
                counts[tag][0] += 1
        return counts

    return tile


def _kernel(tags, w, h, level, mode, pixels, mapping, uniform):
    nearest = mode == "NEAREST"
    factor, divisor = (level-floor(level)).as_integer_ratio()
    area = min(w, 1 << ceil(level))*min(h, 1 << ceil(level))
    denom = 4*area*area*divisor
    layers = []
    for lod, weight in ((floor(level), divisor-factor), (ceil(level), factor)):
        if weight:
            sx, sy = min(w, 1 << lod), min(h, 1 << lod)
            layers.append((sx, sy, weight*(area//(sx*sy))**2, _tiles(tags, w, sx, sy, pixels)))

    def value(tag, x, y):
        own = same = foreign = blank = 0
        rgb = [0, 0, 0]
        for sx, sy, mult, tile in layers:
            taps = _axis(x, sx, w//sx, nearest)
            for j, b in _axis(y, sy, h//sy, nearest):
                for i, a in taps:
                    colors = tile(i, j)
                    q = a*b*mult
                    if tag in colors:
                        own += q*colors[tag][0]
                    if pixels is not None:
                        for label, v in colors.items():
                            if not label:
                                blank += q*v[0]
                            elif tag != label:
                                if mapping and mapping[tag-1][0] == mapping[label-1][0]:
                                    same += q*v[0]
                                else:
                                    foreign += q*v[0]
                            if uniform is not None:
                                for k in range(3):
                                    rgb[k] += q*v[k+1]
        return denom-own, (same, foreign, blank), rgb

    def color(tag, x2, y2, detail=False):
        actual, kept = [0]*3, [0]*3
        own = same = blank = foreign = 0
        for sx, sy, mult, tile in layers:
            for j, b in _axis(y2, sy, h//sy, nearest):
                for i, a in _axis(x2, sx, w//sx, nearest):
                    for label, v in tile(i, j).items():
                        q = a*b*mult
                        if not label:
                            blank += q*v[0]
                        elif label == tag:
                            own += q*v[0]
                        elif mapping and mapping[tag-1][0] == mapping[label-1][0]:
                            same += q*v[0]
                        else:
                            foreign += q*v[0]
                        for k in range(3):
                            actual[k] += q*v[k+1]
                            if tag == label:
                                kept[k] += q*v[k+1]
        if detail:
            return own, actual, kept, same, blank, foreign
        return own, actual, kept

    def sample(tag, x, y, mapping):
        own, actual, kept, same, blank, foreign = color(tag, 2*Fraction(x), 2*Fraction(y), True)
        delta = max(abs(Fraction(a, denom)-Fraction(b, own)) for a, b in zip(actual, kept)) if own else None
        rgb = [float(v/denom) for v in actual]
        ref = [float(v/own) for v in kept] if own else None
        return dict(**_identity(mapping, tag), position=[float(x), float(y)], actual=rgb, owner_only=ref,
                    error=float(delta) if own else None, error_ceiling=ceil(delta) if own else None,
                    foreign_weight=float(foreign/denom), background_weight=float(blank/denom),
                    same_object_weight=float(same/denom))

    xs, ys = (tuple(dict.fromkeys(row[j] for row in layers)) for j in (0, 1))
    return value, sample, denom, xs, ys, color


def _uniform(labels, pixels):
    colors = {}
    for i, tag in enumerate(labels):
        if not i % 8192:
            check_time()
        if tag:
            rgb = pixels[3*i:3*i+3]
            if colors.setdefault(tag, rgb) != rgb:
                return None
    return colors


def _peak(labels, tags, w, h, mapping, level, mode, continuous, surfaces,
          *, pixels=None, uniform=None, probes=(), local=None, normal=None, support=False):
    value, sample, denom, xs, ys, color = _kernel(tags, w, h, level, mode, pixels, mapping, uniform)
    peaks = [0, 0, 0]
    highest = largest = -1
    point = worst = None
    count = 0

    def visit(tag, x, y):
        nonlocal highest, largest, point, worst, count
        count += 1
        if not count % 512:
            check_time()
        loss, parts, rgb = value(tag, x, y)
        if loss > highest:
            highest, point = loss, (tag, x, y)
        if pixels is None:
            return (loss,)
        for i, v in enumerate(parts):
            if v > peaks[i]:
                peaks[i] = v
        if uniform is None:
            return (loss, *parts)
        errors = tuple(v-c*denom for v, c in zip(rgb, uniform[tag]))
        delta = max(map(abs, errors))
        if delta > largest:
            largest, worst = delta, (tag, x, y)
        return (loss, *parts, *errors)

    scan(labels, w, h, surfaces, xs, ys, continuous, mode == "NEAREST", visit)
    tag, x2, y2 = point
    loss = Fraction(highest, denom)
    out = dict(level=level, filter=mode, max_weight=float(loss), error_bound=ceil(255*loss),
               missing_reference=highest == denom, evaluations=count,
               weight_worst=dict(**_identity(mapping, tag), position=[float(x2/2), float(y2/2)]))
    if pixels is not None:
        exact = uniform is not None and highest < denom
        out.update(exact_color_peak=exact, max_error=None, error_ceiling=None, worst=None,
                   max_same_object_weight=float(peaks[0]/denom), max_foreign_weight=float(peaks[1]/denom),
                   max_background_weight=float(peaks[2]/denom),
                   samples=[sample(labels[int(y)*w+int(x)], x, y, mapping) for x, y in probes])
        data = sample(tag, Fraction(x2, 2), Fraction(y2, 2), mapping)
        out["weight_worst"] = data
        if exact:
            v, i, j = worst
            out.update(max_error=float(Fraction(largest, denom)), error_ceiling=ceil(Fraction(largest, denom)),
                       worst=sample(v, Fraction(i, 2), Fraction(j, 2), mapping))
        elif local is not None and not out["missing_reference"]:
            from ._atlas_local import analyze
            initial = [point, *((labels[int(y)*w+int(x)], 2*Fraction(x), 2*Fraction(y)) for x, y in probes)]
            out["local"] = analyze(labels, w, h, surfaces, xs, ys, mode == "NEAREST", color,
                                   sample, denom, mapping, *local, 255*loss, initial)
        if normal:
            from ._atlas_angles import analyze as angles
            initial = [point, *((labels[int(y)*w+int(x)], 2*Fraction(x), 2*Fraction(y)) for x, y in probes)]
            angles(out, labels, w, h, surfaces, xs, ys, mode == "NEAREST", color,
                   sample, denom, mapping, *normal, initial)
    return (out, point, loss) if support else out


def _domain(continuous, surfaces):
    return "TRIANGLES" if surfaces is not None else "CORE_CELLS" if continuous else "CENTER"


def fixed(coverage, size, rows, continuous, budget, triangles):
    owners, w, h, margin, labels, mapping = coverage
    if size != [w, h] or not 2 <= max(owners) <= 16 or set(owners)-{0} != set(range(1, max(owners)+1)):
        _invalid("profile", "尺寸或实际归属不完整")
    surfaces = contours(triangles, labels, w, h)
    trials = {}

    def test(p):
        if p in trials:
            return trials[p]
        try:
            seeds = donors(labels, w, h, p, island_labels=bool(mapping))
        except QueryError as exc:
            if exc.code not in ("ATLAS_MARGIN_BORDER", "ATLAS_MARGIN_COLLISION"):
                raise
            trials[p] = dict(margin_px=p, available=False, reason=exc.code)
        else:
            expanded = bytearray(w*h)
            for i, seed in enumerate(seeds):
                if not i % 8192:
                    check_time()
                if seed >= 0:
                    expanded[i] = labels[seed]
            peaks = [_peak(labels, expanded, w, h, mapping, r["level"], r["filter"],
                           continuous, surfaces) for r in rows]
            peak = max(peaks, key=lambda v: (v["missing_reference"], v["error_bound"], v["max_weight"]))
            errors = max(v["error_bound"] for v in peaks)
            missing = any(v["missing_reference"] for v in peaks)
            trials[p] = dict(margin_px=p, available=True, within_budget=not missing and errors <= budget,
                             error_bound=errors, limiting=peak)
        return trials[p]

    # 在相同覆盖下，合法扩边只会把空白改为某一归属，不会撤掉旧供体。
    # 对每个采样点，本归属权重单调不减。先找合法上限，再找满足预算的最小整数。
    current = test(margin)
    lo, hi = 0, min(64, (min(w, h)-1)//2)
    if current.get("within_budget"):
        hi = margin
    else:
        while lo < hi:
            mid = (lo+hi+1)//2
            if test(mid)["available"]:
                lo = mid
            else:
                hi = mid-1
        lo = 0
    out = dict(ownership="ISLAND" if mapping else "OBJECT", domain=_domain(continuous, surfaces),
               current_margin_px=margin, current=current, minimum_margin_px=None)
    if not test(hi).get("within_budget"):
        out.update(status="REPACK", reason="ERROR_BUDGET", best_available=test(hi))
    else:
        while lo < hi:
            mid = (lo+hi)//2
            if test(mid).get("within_budget"):
                hi = mid
            else:
                lo = mid+1
        status = "COVERED" if current.get("within_budget") else "EXPAND" if margin < lo else "REDUCE"
        out.update(status=status, minimum_margin_px=lo, selected=test(lo), bake_args=dict(margin_px=lo))
        if lo:
            out["previous"] = test(lo-1)
    out["tested_radii"] = sorted(trials)
    return out


def prepare(path, owners, w, h, margin, labels, mapping, profile, levels, modes, probes, triangles, tolerance,
            local_depth, limit, normal=None, continuous_lod=False):
    if (type(probes) not in (list, tuple) or len(probes) > 64 or not continuous_lod and len(probes)*len(levels)*len(modes) > 256
            or any(type(p) not in (list, tuple) or len(p) != (3 if continuous_lod else 2) or
                   continuous_lod and (type(p[2]) not in (int, float) or not levels[0] <= p[2] <= levels[-1]) or
                   any(type(v) not in (int, float) or not 0 <= v < n for v, n in zip(p, (w, h))) or
                   not (continuous_lod and triangles is not None) and not labels[int(p[1])*w+int(p[0])]
                   for p in probes)):
        _invalid("probes", "请传最多 64 个检查域内的 [x, y, lod]，层级须在区间内" if continuous_lod
                 else "请传最多 64 个实际核心格内的 [x, y]，展开后最多 256 项")
    probes = tuple(map(tuple, probes))

    def read():
        surfaces = contours(triangles, labels, w, h)
        tags = validate_probes([p[:2] for p in probes], surfaces, labels, w, resolve=continuous_lod)
        buffers = dict(labels=labels)
        base = _scan(Path(path), owners, w, h, margin, 0, 1, buffers=buffers)
        changed = base["core_sha256"] != profile["core_sha256"]
        pixels = buffers["pixels"]
        uniform = None if continuous_lod else _uniform(labels, pixels)
        if base["contaminated_pixels"]:
            uniform = None
        rows = []
        if continuous_lod:
            from ._atlas_lod import intervals
            tagged = [(tag, *p) for tag, p in zip(tags, probes, strict=True)]
            rows.extend(intervals(labels, buffers["members"], w, h, mapping, surfaces, pixels, levels, tagged,
                                  3 if local_depth is None else local_depth, tolerance, limit, normal))
        for level in () if continuous_lod else levels:
            for mode in modes:
                row = _peak(labels, buffers["members"], w, h, mapping, level, mode, True, surfaces,
                            pixels=pixels, uniform=uniform, probes=probes,
                            normal=normal, local=None if normal or local_depth is None else (local_depth, tolerance, limit))
                if normal:
                    rows.append(row)
                    continue
                # 不同色的同一岛内，归一化后的参考是有理函数，不能用离散样本宣称全域达标。
                observed = [row["weight_worst"], *row["samples"]]
                failed = (row["missing_reference"] or
                          row["exact_color_peak"] and row["error_ceiling"] > tolerance or
                          any(v["error"] is None or v["error_ceiling"] > tolerance for v in observed))
                verified = row["exact_color_peak"] or row["error_bound"] <= tolerance
                if "local" in row:
                    failed |= row["local"]["status"] == "FAIL"
                    verified |= row["local"]["status"] == "PASS"
                row.update(status="FAIL" if failed else "PASS" if verified else "RISK")
                rows.append(row)
        failed = changed or base["status"] == "FAIL" or any(r["status"] == "FAIL" for r in rows)
        uncertain = any(r["status"] == "RISK" for r in rows)
        return dict(status="FAIL" if failed else "RISK" if uncertain else "PASS", complete=True,
                    size=[w, h], margin_px=margin,
                    **(dict(color_space="NORMAL", normal_reference="ISOLATED", normal_tolerance_degrees=normal[1],
                            normal_y=normal[3], receiver_y=normal[4], convention_mismatch=normal[3] != normal[4])
                       if normal else dict(tolerance=tolerance, color_space="RAW")),
                    sample_domain="CONTINUOUS", domain=_domain(True, surfaces),
                    **(dict(continuous_lod=True, breakpoints=levels) if continuous_lod else {}),
                    ownership="ISLAND" if mapping else "OBJECT", core_pixels=len(labels)-labels.count(0),
                    file_changed=profile["png_sha256"] != base["png_sha256"], core_changed=changed,
                    edge_errors=base["contaminated_pixels"], png_sha256=base["png_sha256"], results=rows)
    return read
