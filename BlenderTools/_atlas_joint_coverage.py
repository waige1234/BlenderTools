"""同步投影所有表面。只保留正在扫描的子行和当前像素的图集读数。"""

from copy import copy
from fractions import Fraction
from heapq import merge
from itertools import groupby
from math import fsum

from ._atlas_blend import Composite
from ._atlas_cutouts import _sample
from ._atlas_calibration import LocalProfile
from ._atlas_projection import _axes, _lod, interpolate, spans
from ._core import QueryError, check_time, checked


_VISITS = 67_108_864


def _scan(poly, size, grid, index):
    scaled = [(x*grid, y*grid) for x, y, *_ in poly]
    for row, start, end in spans(scaled, size):
        yield row//grid, index, row % grid, start, end


class _Risk:
    """每层、每个子点分别取图集与隔离参考。按完整像素归并有符号颜色误差。"""

    def __init__(self, composite, adaptive):
        self.primary = Composite(composite.base)
        self.variants = {bias: Composite(composite.base) for bias in composite.variants}
        self.fixed_extra = self.calibrated_extra = self.unsupported = 0
        self.device = adaptive.name if adaptive else None
        self.profile = adaptive.profile if adaptive else None
        if isinstance(self.profile, LocalProfile):
            self.profile = self.profile.fresh()
        self.adjusted = Composite(composite.base) if adaptive else None
        self.last = max(composite.base.size).bit_length()-1
        self.lookups = 0
        self.read = getattr(self.primary.other, "contribution", self.primary.other.measure)

    def _read(self, x, y, samples, offset):
        readings = []
        for weight, uv, lod, sx, sy in samples:
            bias = offset if offset is not None else self.profile.offset_at(sx, sy, lod)
            if bias is None:
                return None
            level = min(self.last, max(0., lod+bias))
            readings.append((weight, self.read(x, y, uv, level)))
            self.lookups += 1
            if readings[-1][1]["status"] not in ("PASS", "FAIL"):
                # 任一正贡献层没有核心参照时，完整像素无从比较。
                break
        return readings

    def measure(self, x, y, samples):
        row = self.primary.measure(x, y, self._read(x, y, samples, 0.))
        if row["status"] == "NO_REFERENCE":
            return row
        passed = row["status"] == "PASS"
        if self.variants:
            failed = []
            for bias, check in self.variants.items():
                if check.measure(x, y, self._read(x, y, samples, bias))["status"] == "FAIL":
                    failed.append(bias)
            self.fixed_extra += passed and bool(failed)
            row["failed_offsets"] = failed
        if self.adjusted:
            data = self._read(x, y, samples, None)
            if data is None:
                self.unsupported += 1
                row["adaptive"] = dict(status="NO_CALIBRATION")
            else:
                row["adaptive"] = self.adjusted.measure(x, y, data)
                self.calibrated_extra += passed and row["adaptive"]["status"] == "FAIL"
        return row

    def result(self):
        out = self.primary.result()
        out["lookups"] = self.lookups
        if self.variants:
            out["offset_review"] = dict(extra_failed_pixels=self.fixed_extra,
                                        any_failed_pixels=self.primary.failed+self.fixed_extra,
                                        samples=[dict(offset=k, **v.result()) for k, v in self.variants.items()])
        if self.adjusted:
            details = dict(local=self.profile.summary()) if isinstance(self.profile, LocalProfile) else {}
            out["adaptive_review"] = dict(self.adjusted.result(), **details, device=self.device,
                                          extra_failed_pixels=self.calibrated_extra,
                                          any_failed_pixels=self.primary.failed+self.calibrated_extra,
                                          uncalibrated_pixels=self.unsupported)
        return out


class JointCoverage:
    """先在共同的样点上排序和合成，再对像素积分。保留原屏幕坐标系中的 UV 导数。"""

    observer = None
    sample_count = None
    hints = None
    phases = None

    def __init__(self, size, grid, *, optimize=True):
        self.grid = grid
        self.size = tuple(n*grid for n in size)
        self.faces, self.scans, self.copies = [], [], {}
        self.visits = self.skipped = self.reused = self.samples = self.taps = 0
        self.optimize = optimize
        self.affine = {}
        self.pairs = {}

    def add(self, index, poly, planes, cut):
        if cut:
            if cut not in self.copies:
                other = copy(cut)
                other.record = dict(cut.record, lod_range=None, taps_range=None, tap_count=0)
                self.copies[cut] = other
            cut = self.copies[cut]
        target = tuple(row[:9] for row in planes) if index >= 0 else None
        self.scans.append(_scan(poly, self.size, self.grid, len(self.faces)))
        if self.observer:
            self.observer.add(index, poly)
        self.faces.append((index, planes, target, cut))

    def _columns(self, entries):
        # 一条横跨画面的边只需一对事件。每个子行独立维护半开区间。
        events = []
        for _, order, strip, start, end in checked(entries):
            self.visits += end-start
            if self.visits > _VISITS:
                raise QueryError("LIMIT_EXCEEDED", "联合覆盖的子样本访问超过预算", visits=self.visits)
            events.append((start, strip, order, True))
            events.append((end, strip, order, False))
        active = [{} for _ in range(self.grid)]
        left = targets = 0
        for right, strip, order, enter in checked(sorted(events)):
            if targets:
                for i in range(left, right):
                    if not i % 512:
                        check_time()
                    yield i, active
            left = right
            face = self.faces[order]
            if enter:
                active[strip][order] = face
                targets += face[0] >= 0
            else:
                del active[strip][order]
                targets -= face[0] >= 0

    @staticmethod
    def _pair(active, varying=False):
        # 目标恒深，前方仅一层 BASE 裁切。倾斜遮罩仍须逐点比较深度。
        left, right = active.items()
        if left[1][0] >= 0:
            left, right = right, left
        order, (index, planes, _, cut) = left
        target = right[1][2]
        if (index >= 0 or target is None or right[1][3] or not cut or not cut.trace or cut.blend
                or cut.filter != "BASE" or planes[0][2] >= target[0][2]):
            return None
        if isinstance(planes[0][0], Fraction) or planes[0][3] <= 0:
            return None
        for a, gx, gy in ((target,) if varying else (planes, target)):
            if isinstance(a[0], Fraction) or gx[2] or gy[2] or gx[3] or gy[3] or a[3] <= 0:
                return None
        return order, planes, cut, target

    def _flat(self, pair, x, y, readings, image_size, anisotropy, last):
        order, planes, cut, target = pair
        a, gx, gy = planes
        s, t = x-a[0], y-a[1]
        q = a[3]+s*gx[3]+t*gy[3]
        if q <= 0:
            raise QueryError("INVALID_RESULT", "遮罩采样位置的倒数深度无效")
        u = (a[9]+s*gx[9]+t*gy[9])/q
        v = (a[10]+s*gx[10]+t*gy[10])/q
        value = _sample(cut.alpha, cut.w, cut.h, u, v, cut.mode, cut.linear)
        if not 0 <= value <= 1:
            raise QueryError("INVALID_RESULT", "裁切 Alpha 超出 0 至 1")
        self.samples += 1
        self.taps += 1
        alpha = value*cut.opacity
        if self.hints is not None:
            self.hints[order] = (cut, planes)
        if self.observer and 0 < alpha < cut.opacity:
            self.observer.margin = min(self.observer.margin, abs(alpha-cut.threshold))
        if alpha > cut.threshold:
            self.skipped += 1
            return 0.
        if readings is not None:
            a, gx, gy = target
            s, t = x-a[0], y-a[1]
            level = self._level(target, image_size, anisotropy, last)
            uv = [(a[j]+gx[j]*s+gy[j]*t)/a[3] for j in (4, 5)]
            readings.append((1./(self.sample_count or self.grid**2), uv, level, x-.5, y-.5))
        return 1.

    def _level(self, target, image_size, anisotropy, last):
        level = self.affine.get(id(target))
        if level is None:
            a, gx, gy = target
            dx = gx[4]/a[3], gx[5]/a[3]
            dy = gy[4]/a[3], gy[5]/a[3]
            major, minor, _, _ = _axes(dx, dy, image_size)
            level = self.affine[id(target)] = _lod(max(minor, major/anisotropy), last)
        return level

    def _shade(self, active, x, y, readings, image_size, anisotropy, last):
        if self.optimize and len(active) == 2:
            key = tuple(active)
            if key not in self.pairs:
                if len(self.pairs) >= 4096:
                    self.pairs.clear()
                self.pairs[key] = self._pair(active, varying=True)
            pair = self.pairs[key]
            if pair:
                a, gx, gy = pair[1]
                if not (gx[2] or gy[2]) or a[2]+(x-a[0])*gx[2]+(y-a[1])*gy[2] < pair[3][0][2]:
                    return self._flat(pair, x, y, readings, image_size, anisotropy, last)
        if not active or not any(f[0] >= 0 for f in active.values()):
            return None
        if len(active) > 64:
            raise QueryError("LIMIT_EXCEEDED", "单个联合子样本超过 64 层")
        ordered = []
        for order, (index, planes, target, cut) in active.items():
            a, gx, gy = planes
            if isinstance(a[0], Fraction):
                s, t = Fraction(x)-a[0], Fraction(y)-a[1]
            else:
                s, t = x-a[0], y-a[1]
            depth = float(a[2]+gx[2]*s+gy[2]*t)
            ordered.append((depth, order, index, s, t, planes, target, cut))
        ordered.sort()
        weight, through = 0., 1.
        cache = {} if self.shared_mask and len(ordered) > 1 else None
        for i, (_, order, index, s, t, planes, target, cut) in enumerate(ordered):
            alpha = 1.
            if cut:
                alpha = cut.opacity
                if cut.trace:
                    before = cut.record["tap_count"]
                    alpha = cut._alpha(planes, s, t, cache)
                    taps = cut.record["tap_count"]-before
                    self.samples += 1
                    self.taps += taps
                    self.reused += taps == 0
                if not cut.blend:
                    if self.hints is not None and cut.trace:
                        self.hints[order] = (cut, planes)
                    if self.observer and cut.trace and 0 < alpha < cut.opacity:
                        self.observer.margin = min(self.observer.margin, abs(alpha-cut.threshold))
                    alpha = float(alpha > cut.threshold)
            if index >= 0 and through and alpha:
                w = through*alpha
                weight += w
                if readings is not None:
                    a, gx, gy = target
                    if self.optimize and gx[3] == gy[3] == 0 and not isinstance(a[0], Fraction) and a[3] > 0:
                        # 平行于像面的仿射面具有恒定 UV 导数。只在当前查询内复用层级。
                        level = self._level(target, image_size, anisotropy, last)
                        uv = [(a[j]+gx[j]*s+gy[j]*t)/a[3] for j in (4, 5)]
                    else:
                        pos = interpolate(target, x, y)
                        major, minor, _, _ = _axes(pos["dx"], pos["dy"], image_size)
                        level, uv = _lod(max(minor, major/anisotropy), last), pos["uv"]
                    readings.append((w/(self.sample_count or self.grid**2), uv, level, x-.5, y-.5))
            through *= 1.-alpha
            if self.optimize and not through:
                self.skipped += len(ordered)-i-1
                break
        return min(weight, 1.)

    def summarize(self, probes, image_size, anisotropy, composite, adaptive):
        # 不同图像或不同节点变换很少命中。仅在有相同配置的规则时建立子点缓存。
        # 真正复用仍逐项比较该子点的 UV、导数和过滤参数。
        keys = [(id(c.chain), c.filter, c.mode, c.anisotropy, c.bias,
                 tuple(map(tuple, c.trace.get("matrix", ())))) for c in self.copies.values() if c.trace]
        self.shared_mask = self.optimize and len(set(keys)) < len(keys)
        grid = self.grid
        area = grid**2
        last = max(image_size).bit_length()-1
        risk = _Risk(composite, adaptive) if composite else None
        samples = {p: dict(pixel=list(p), hit=False, weight=0., geometry=0.) for p in probes}
        covered = partial = edges = geometry = geometric_samples = 0
        effective = 0.
        phases = self.phases or ((.5, .5),)*grid
        for y, entries in groupby(merge(*self.scans), key=lambda e: e[0]):
            check_time()
            for x, columns in groupby(self._columns(entries), key=lambda e: e[0]//grid):
                if self.observer:
                    self.observer.margin = 2.
                    if self.hints is not None:
                        self.hints.clear()
                weights = []
                readings = [] if risk else None
                for sx, lines in columns:
                    for j, active in enumerate(lines):
                        ox, oy = phases[j]
                        weight = self._shade(active, (sx+ox)/grid, y+(j+oy)/grid, readings,
                                             image_size, anisotropy, last)
                        if weight is not None:
                            weights.append(weight)
                if not weights:
                    continue
                geometry += 1
                geometric_samples += len(weights)
                edges += len(weights) < area
                value = fsum(weights)/area
                effective += value
                covered += value > 0
                partial += 0 < value < 1.-1e-12
                data = risk.measure(x, y, readings) if value and risk else None
                if self.observer:
                    self.observer.record((x, y), len(weights)/area, value, data, weights)
                if (x, y) in samples:
                    item = samples[x, y]
                    item.update(hit=value > 0, weight=value, geometry=len(weights)/area)
                    if data:
                        item["bleed"] = data
        return dict(grid=grid, geometry_pixels=geometry, edge_pixels=edges,
                    geometry_effective_pixels=geometric_samples/area, covered_pixels=covered,
                    effective_pixels=effective, partial_pixels=partial, raster_visits=self.visits,
                    skipped_fragments=self.skipped, mask_samples=self.samples, reused_samples=self.reused,
                    tap_count=self.taps, samples=[samples[p] for p in probes], bleed=risk.result() if risk else None)
