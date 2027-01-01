"""先由屏幕几何和粗采样选点，再独立错位复核。保留原始联合检查。"""

from bisect import bisect_left
from math import ceil, floor, fsum, hypot

from ._atlas_blend import Composite
from ._atlas_joint_coverage import JointCoverage
from ._atlas_projection import spans
from . import _atlas_layers, _atlas_receiver, _atlas_stack
from . import _atlas_area, _atlas_surface_coverage, _atlas_strata as strata
from ._core import QueryError, checked
from ._queries import _invalid


_MAX = 262144
_SHIFT = ((.76, .72), (.24, .28))
_EMPTY = (0., 0., None)


def validate_edges(options, base):
    if options is None:
        return None
    fields = {"budget", "grid", "review_grid", "band", "pattern", "visibility_band", "receiver_samples",
              "receiver_points", "receiver_lod", "history_shot", "receiver_normal",
              "receiver_baseline", "history_motion", "receiver_margin", "receiver_kernel", "receiver_bands"}
    if type(options) is not dict or options.keys()-fields:
        _invalid("edge_sampling", "需要预算、网格与阈值邻域参数字典")
    grid = options.get("grid", 8)
    review = options.get("review_grid", 2)
    budget = options.get("budget")
    band = options.get("band", .25)
    if type(grid) is not int or grid not in (4, 8, 16) or not 1 < base < grid:
        _invalid("edge_sampling.grid", "加密需 4、8 或 16，且 1 < joint_grid < grid")
    if type(review) is not int or review not in (0, 2, 4, 8):
        _invalid("edge_sampling.review_grid", "错位网格须为 0、2、4 或 8")
    if type(budget) is not int or not 0 <= budget <= 16777216:
        _invalid("edge_sampling.budget", "补采子点预算须为 0 至 16777216 的整数")
    if type(band) not in (float, int) or not 0 <= band <= 1:
        _invalid("edge_sampling.band", "阈值邻域须在 0 至 1 内")
    pattern = options.get("pattern", "GRID")
    if type(pattern) is not str or pattern not in ("GRID", "STRATIFIED", "AREA", "SURFACE", "LAYERED", "STACK"):
        _invalid("edge_sampling.pattern", "请选择 GRID、STRATIFIED、AREA、SURFACE、LAYERED 或 STACK")
    if pattern != "GRID" and (grid != 8 or base != 2):
        _invalid("edge_sampling.pattern", "分层采样要求 joint_grid=2，grid=8")
    out = dict(grid=grid, review_grid=review, budget=budget, band=band)
    if pattern != "GRID":
        out["pattern"] = pattern
    if "receiver_samples" in options:
        n = options["receiver_samples"]
        if pattern not in ("AREA", "SURFACE", "LAYERED", "STACK") or type(n) is not int or not 1 <= n <= 16777216:
            _invalid("edge_sampling.receiver_samples", "AREA、SURFACE、LAYERED 或 STACK 接受每像素 1 至 16777216 个接收样本")
        out["receiver_samples"] = n
    if "receiver_points" in options:
        groups = options["receiver_points"]
        if pattern not in ("SURFACE", "LAYERED", "STACK") or type(groups) is not dict or not 1 <= len(groups) <= 4:
            _invalid("edge_sampling.receiver_points", "SURFACE、LAYERED 或 STACK 接受 1 至 4 组命名的像素内坐标")
        out["receiver_points"] = {}
        for name, points in groups.items():
            if (type(name) is not str or not name.strip() or len(name) > 64
                    or type(points) not in (tuple, list) or not 1 <= len(points) <= 64
                    or any(type(p) not in (tuple, list) or len(p) != 2
                           or any(type(v) not in (float, int) or not 0 <= v < 1 for v in p) for p in points)
                    or len(set(map(tuple, points))) != len(points)):
                _invalid("edge_sampling.receiver_points", "每组需要 1 至 64 个不重复的 [0,1) 坐标对")
            out["receiver_points"][name] = list(map(list, points))
    if "history_shot" in options:
        shot = options["history_shot"]
        if "receiver_points" not in out or type(shot) is not str or not shot.strip() or len(shot) > 128:
            _invalid("edge_sampling.history_shot", "需要接收点和非空镜头标识，最长 128 字符")
        out["history_shot"] = shot
    if "receiver_normal" in options:
        if "receiver_points" not in out or options["receiver_normal"] != "TRANSMITTANCE":
            _invalid("edge_sampling.receiver_normal", "需要接收点并指定 TRANSMITTANCE")
        out["receiver_normal"] = "TRANSMITTANCE"
    if "receiver_lod" in options:
        out["receiver_lod"] = _atlas_receiver.validate(options["receiver_lod"], out.get("receiver_points", {}))
    _atlas_receiver.controls(options, out)
    if "receiver_margin" in options:
        margin = options["receiver_margin"]
        if "receiver_points" not in out or type(margin) not in (float, int) or not 0 < margin < 1:
            _invalid("edge_sampling.receiver_margin", "需要接收点及 (0,1) 的临界宽度比例")
        out["receiver_margin"] = margin
    if "receiver_bands" in options:
        bands = options["receiver_bands"]
        if ("receiver_margin" not in out or type(bands) is not dict or not bands
                or bands.keys()-out["receiver_points"].keys()
                or any(type(row) is not dict or not row or row.keys()-{"BASELINE", "HISTORY"}
                       or any(type(v) not in (float, int) or not 0 < v < 1 for v in row.values())
                       for row in bands.values())):
            _invalid("edge_sampling.receiver_bands", "需要默认 receiver_margin 和设备组的 BASELINE 或 HISTORY 宽度")
        out["receiver_bands"] = {name: dict(row) for name, row in bands.items()}
    if "visibility_band" in options:
        pair = options["visibility_band"]
        if (type(pair) not in (tuple, list) or len(pair) != 2 or any(type(t) not in (int, float) for t in pair)
                or not 0 < pair[0] < pair[1] <= 1):
            _invalid("edge_sampling.visibility_band", "需要两个递增的 (0,1] 贡献阈值")
        out["visibility_band"] = list(pair)
    return out


def _width(poly):
    # 凸裁剪面在各边法向上的最小投影宽度。
    sides = []
    for a, b in zip(poly, poly[1:]+poly[:1]):
        dx, dy = b[0]-a[0], b[1]-a[1]
        if dx or dy:
            sides.append(max(abs((p[0]-a[0])*dy-(p[1]-a[1])*dx) for p in poly)/hypot(dx, dy))
    return min(sides)


def _crossings(a, b, size):
    """按像素行找穿过内部的边。恰落在网格线上的边不产生部分覆盖。"""
    x, y = a[:2]
    u, v = b[:2]
    if (x == u and x == floor(x)) or (y == v and y == floor(y)):
        return
    if y > v:
        x, y, u, v = u, v, x, y
    for j in checked(range(max(0, floor(y)), min(size[1], ceil(v)))):
        left, right = x, u
        if y < v:
            left = x+(u-x)*((max(j, y)-y)/(v-y))
            right = x+(u-x)*((min(j+1, v)-y)/(v-y))
        if left > right:
            left, right = right, left
        for i in range(max(0, floor(left)), min(size[0], ceil(right))):
            yield i, j


def _scan(poly, order, size, grid, phase, selected, parity=None):
    shifted = [(x*grid+.5-phase[0], y*grid+.5-phase[1]) for x, y, *_ in poly]
    for row, start, end in checked(spans(shifted, size)):
        y, strip = divmod(row, grid)
        if selected is None:
            if strip % 2 == parity:
                yield y, order, strip, start, end
            continue
        # 只提交预算内的子行片段，未入选的区域不再执行遮罩和图集读取。
        cols = selected.get(y, ())
        for i in range(bisect_left(cols, start//grid), bisect_left(cols, (end-1)//grid+1)):
            x = cols[i]*grid
            yield y, order, strip, max(start, x), min(end, x+grid)


def _limit(count):
    if count > _MAX:
        raise QueryError("LIMIT_EXCEEDED", "轮廓候选或几何覆盖超过 262144 像素")


class _Rows:
    def __init__(self):
        self.rows = {}

    def record(self, pixel, geometry, weight, data, weights):
        self.rows[pixel] = (geometry, weight, data)
        _limit(len(self.rows))


def _describe(rows, probes, maps):
    peaks = {}
    covered = partial = edges = available = missing = failures = 0
    for p, (geometry, weight, data) in checked(rows.items()):
        covered += weight > 0
        partial += 0 < weight < 1.-1e-12
        edges += geometry < 1.
        if not data:
            continue
        if data["status"] == "NO_REFERENCE":
            missing += 1
            continue
        available += 1
        failures += data["status"] == "FAIL"
        for k in ("ao", "normal"):
            if k in data and (k not in peaks or peaks[k]["error"] < data[k]):
                peaks[k] = dict(error=data[k], pixel=list(p))
    samples = []
    for p in probes:
        g, w, data = rows.get(p, _EMPTY)
        sample = dict(pixel=list(p), geometry=g, weight=w, hit=w > 0)
        if data:
            sample["bleed"] = data
        samples.append(sample)
    risk = dict(checked_pixels=available, failed_pixels=failures,
                no_reference_pixels=missing, peaks=peaks) if maps else None
    return dict(covered_pixels=covered, partial_pixels=partial, geometry_pixels=len(rows),
                geometry_effective_pixels=fsum(v[0] for v in rows.values()), edge_pixels=edges,
                effective_pixels=fsum(v[1] for v in rows.values()), bleed=risk, samples=samples)


def _compare(rows, reference, selected):
    extra = absent = risk_extra = risk_absent = unknown = differences = outside = 0
    peak, where = 0., None
    for p in checked(sorted(rows.keys() | reference.keys())):
        _, a, first = rows.get(p, _EMPTY)
        _, b, other = reference.get(p, _EMPTY)
        extra += a == 0 < b
        absent += b == 0 < a
        gap = abs(a-b)
        if gap > peak:
            peak, where = gap, list(p)
        if gap > 1e-9:
            differences += 1
            outside += p not in selected
        left, right = (r["status"] if r else None for r in (first, other))
        if "NO_REFERENCE" in (left, right):
            unknown += 1
        else:
            risk_extra += left != "FAIL" and right == "FAIL"
            risk_absent += right != "FAIL" and left == "FAIL"
    return dict(weight_changes=differences, unrefined_changes=outside, max_weight_gap=peak,
                peak_pixel=where, review_only_hits=extra, primary_only_hits=absent,
                review_only_failures=risk_extra, primary_only_failures=risk_absent,
                no_reference_pixels=unknown)


class EdgeStudy(_Rows):
    def __init__(self, size, options):
        super().__init__()
        self.size, self.options = size, options
        self.polys, self.thin, self.boundary = [], [], {}
        self.priority = {}
        self.hints = {} if options.get("pattern") in ("STRATIFIED", "AREA", "SURFACE", "LAYERED", "STACK") else None
        self.area = None
        self.footprints = 0
        self.bounds = [size[0], 0, size[1], 0]
        self.thin_target = self.thin_other = 0

    def add(self, index, poly):
        order = len(self.polys)
        self.polys.append(poly)
        if index >= 0:
            for x, y, *_ in poly:
                a, b, c, d = self.bounds
                self.bounds = [min(a, floor(x)), max(b, ceil(x)), min(c, floor(y)), max(d, ceil(y))]
        width = _width(poly)
        thin = width < 1.
        if thin:
            self.thin_target += index >= 0
            self.thin_other += index < 0
            if len(self.thin) < 16:
                self.thin.append(dict(order=order, target=index >= 0, index=index, width=width,
                                      bounds=[[min(p[i] for p in poly), max(p[i] for p in poly)] for i in (0, 1)]))
        for a, b in zip(poly, poly[1:]+poly[:1]):
            # 只消去同组同深度、方向相反的内部边。细三角形保留所有边作保守提示。
            u, v = a[:3], b[:3]
            group = min(0, index)
            if not thin and (group, v, u) in self.boundary:
                del self.boundary[group, v, u]
            else:
                self.boundary[group, u, v] = thin or self.boundary.get((group, u, v), False)

    def _offer(self, p, rank):
        self.priority[p] = min(rank, self.priority.get(p, 9))
        _limit(len(self.priority))

    def record(self, pixel, geometry, weight, data, weights):
        # 保存原层级风险。固定偏移及设备校准仍在 joint 中独立统计。
        core = {k: data[k] for k in ("status", "ao", "normal") if k in data} if data else None
        super().record(pixel, geometry, weight, core, weights)
        if geometry < 1 or max(weights)-min(weights) > 1e-9:
            self._offer(pixel, 1)
        elif self.margin <= self.options["band"]:
            self._offer(pixel, 2+self.margin)
        elif self.hints and any(strata.crosses(cut, planes, *pixel) for cut, planes in self.hints.values()):
            self._offer(pixel, 4)
            self.footprints += 1

    def _select(self):
        visits = 0
        gap = .5/(64 if self.hints is not None else self.options["grid"])
        if self.options.get("pattern") in ("SURFACE", "LAYERED", "STACK"):
            gap = 0.
        for (_, a, b), thin in checked(self.boundary.items()):
            # 整条边都贴近同一条像素线时，加密网格也没有点落在这条缝中。
            # 细面仍保留提示。遮罩变化和粗网格命中差异可独立触发补采。
            if not thin and any(max(abs(a[i]-round(a[i])), abs(b[i]-round(a[i]))) < gap for i in (0, 1)):
                continue
            for p in _crossings(a, b, self.size):
                visits += 1
                if visits > 4194304:
                    raise QueryError("LIMIT_EXCEEDED", "轮廓边界访问超过预算")
                x, y = p
                a1, b1, c1, d1 = self.bounds
                if a1 <= x < b1 and c1 <= y < d1:
                    self._offer(p, 0 if thin else 1)
        # 同优先级按固定空间散列分散预算，最后按像素坐标打破平局。
        def rank(p):
            return self.priority[p], ((p[0]*73856093 ^ p[1]*19349663)*2654435761) & 0xffffffff, p

        if (self.options.get("budget", 0) >= 4 and self.options.get("pattern") == "STACK"
                and self.area and self.area.stats["blend_textures"]):
            for p in checked(self.rows):
                if p not in self.priority and self.area.varies(*p):
                    self._offer(p, 4)
                    self.footprints += 1
        order = sorted(self.priority, key=rank)
        budget = self.options["budget"]
        if self.hints is not None:
            if self.area:
                return _atlas_area.allocate(order, budget, self.area)
            return strata.allocate(order, budget)
        cost = self.options["grid"]**2
        return dict.fromkeys(order[:budget//cost], cost)

    def finish(self, base, probes, image_size, anisotropy, composite):
        def run(grid, cols):
            scan = JointCoverage(self.size, grid)
            scan.faces, scan.copies = base.faces, base.copies
            if cols is None:
                # 交替子行作互补位移。裁剪和着色必须使用完全相同的子位置。
                scan.phases = _SHIFT*(grid//2)
                scan.scans = [_scan(poly, i, scan.size, grid, offset, None, parity)
                              for i, poly in checked(enumerate(self.polys))
                              for parity, offset in enumerate(_SHIFT)]
            else:
                scan.scans = [_scan(poly, i, scan.size, grid, (.5, .5), cols)
                              for i, poly in checked(enumerate(self.polys))]
            scan.observer = _Rows()
            raw = Composite(composite.base) if composite else None
            stats = scan.summarize(probes, image_size, anisotropy, raw, None)
            return scan.observer.rows, stats

        if self.options.get("pattern") in ("AREA", "SURFACE", "LAYERED", "STACK"):
            if self.options["pattern"] == "STACK":
                self.area = _atlas_stack.prepare(base.faces, self.polys, image_size, anisotropy)
            elif self.options["pattern"] == "LAYERED":
                self.area = _atlas_layers.prepare(base.faces, self.polys, image_size, anisotropy)
            elif self.options["pattern"] == "SURFACE":
                self.area = _atlas_surface_coverage.prepare(base.faces, self.polys, image_size, anisotropy)
            else:
                self.area = _atlas_area.prepare(base.faces, self.polys)
            if self.area and "receiver_samples" in self.options:
                self.area.receiver_samples = self.options["receiver_samples"]
                self.area.stats.update(priority=0, review=0)
        plans = self._select()
        selected = set(plans)
        refined = self.rows.copy()
        grid = self.options["grid"]
        taps = visits = recovered = lost = 0
        if selected:
            if self.hints is not None:
                raw = Composite(composite.base) if composite else None
                dense, info = strata.sample(base, self.polys, self.size, plans, image_size, anisotropy, raw, self.area)
            else:
                cols = {}
                for x, y in sorted(selected):
                    cols.setdefault(y, []).append(x)
                dense, info = run(grid, cols)
            taps, visits = info["tap_count"], info["raster_visits"]
            for p in checked(sorted(selected)):
                recovered += p in dense and p not in self.rows
                lost += p not in dense and p in self.rows
                refined.pop(p, None)
            refined.update(dense)
            _limit(len(refined))
        primary = _describe(refined, probes, composite is not None)
        for sample in primary["samples"]:
            p = tuple(sample["pixel"])
            sample.update(candidate=p in self.priority, refined=p in selected)
        out = dict(**self.options, thin_targets=self.thin_target, thin_others=self.thin_other,
                   thin_faces=self.thin, candidates=len(self.priority), refined_pixels=len(selected),
                   used=sum(plans.values()), extra_taps=taps, extra_visits=visits,
                   recovered_geometry=recovered, lost_geometry=lost, refined=primary)
        if self.hints is not None:
            out["footprint_candidates"] = self.footprints
            out["allocation"] = [dict(points=n, pixels=sum(k == n for k in plans.values()))
                                 for n in ((4, 8, 16, 32, 48, 64) if self.area else (16, 32, 48, 64))]
            if self.options.get("pattern") in ("AREA", "SURFACE", "LAYERED", "STACK"):
                stats = self.area.stats if self.area else dict(pixels=0, cells=0, mixed_cells=0, shade_points=0,
                                                            confirmed=0, disputed=0)
                if not self.area and "receiver_samples" in self.options:
                    stats.update(priority=0, review=0)
                out["area"] = dict(**stats, projective=bool(self.area and self.area.projection),
                                   fallback_pixels=len(selected)-stats["pixels"])
                if self.options["pattern"] in ("SURFACE", "LAYERED", "STACK"):
                    out["area"]["surface"] = bool(self.area)
            for sample in primary["samples"]:
                sample["points"] = plans.get(tuple(sample["pixel"]), 0)
                if "area" in out:
                    sample["integrated"] = bool(sample["points"] and self.area and self.area.contains(*sample["pixel"]))
        if "visibility_band" in self.options:
            low, high = self.options["visibility_band"]

            def classify(weight):
                return "LOW" if weight < low else "HIGH" if weight >= high else "BORDERLINE"

            counts = dict(LOW=0, BORDERLINE=0, HIGH=0)
            for _, weight, _ in checked(refined.values()):
                counts[classify(weight)] += 1
            primary["visibility"] = counts
            for sample in primary["samples"]:
                sample["visibility"] = classify(sample["weight"])
        if "receiver_points" in self.options:
            profiles = out.pop("receiver_lod", None)
            out["receivers"] = {}
            if self.area:
                raw = Composite(composite.base) if composite else None
                for name, rows, info in self.area.receivers(self.options["receiver_points"], raw, profiles,
                                                              self.options.get("receiver_normal"),
                                                              self.options.get("receiver_margin"),
                                                              self.options.get("receiver_kernel"),
                                                              self.options.get("receiver_bands"), probes):
                    out["receivers"][name] = dict(**info, **_describe(rows, probes, composite is not None),
                                                  comparison=_compare(refined, rows, selected))
            else:
                out["receiver_status"] = "UNSUPPORTED_GEOMETRY"
        review = self.options["review_grid"]
        if review:
            # 独立分支扫描全屏，不依赖预算或候选集，也不向选点或结果回填数据。
            separate, stats = run(review, None)
            out.update(review=stats, review_phases=list(map(list, _SHIFT)),
                       comparison=_compare(refined, separate, selected))
        return out
