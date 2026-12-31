"""按设备实测的图集层级校准合成风险。超限标签与实测颜色不参与拟合。"""

from bisect import bisect_left
from copy import copy
from functools import lru_cache
from statistics import median

from ._atlas_blend import Composite
from ._queries import _invalid


def select_device(name, devices, sources):
    if name is None:
        return None
    local = ()
    if type(name) is dict:
        if "device" not in name or name.keys()-{"device", "radius", "lod_radius"}:
            _invalid("adaptive_lod", "请选择 device，可选 radius 和 lod_radius")
        local = name.get("radius", 16.), name.get("lod_radius", .5)
        _window(*local)
        name = name["device"]
    if type(name) is not str or not sources or name not in dict(devices):
        _invalid("adaptive_lod", "请选择 device_samples 中的设备名，并提供 maps")
    return (name, dict(devices)[name], *local)


class BiasProfile:
    """相邻探针聚类取中位偏差。只在有足够近邻的位置插值，不跨大空档外推。"""

    def __init__(self, pairs):
        buckets = []
        for level, measured in sorted(pairs):
            if not buckets or level-buckets[-1][0][0] > 1/32:
                buckets.append([])
            buckets[-1].append((level, measured-level))
        self.knots = []
        for bucket in buckets:
            if len(bucket) >= 3:
                levels, biases = zip(*bucket)
                self.knots.append(dict(lod=median(levels), bias=median(biases),
                                       count=len(bucket), span=[min(biases), max(biases)]))
        self.levels = [k["lod"] for k in self.knots]

    def offset_at(self, x, y, lod):
        return self.offset(lod)

    def offset(self, lod):
        i = bisect_left(self.levels, lod)
        if 0 < i < len(self.knots):
            left, right = self.knots[i-1], self.knots[i]
            gap = right["lod"]-left["lod"]
            if gap <= .5:
                t = (lod-left["lod"])/gap
                return left["bias"]+t*(right["bias"]-left["bias"])
        for k in (i, i-1):
            if 0 <= k < len(self.knots) and abs(lod-self.levels[k]) <= 1/16:
                return self.knots[k]["bias"]
        return None


def _window(radius, lod_radius):
    if type(radius) not in (int, float) or not 1 <= radius <= 65536:
        _invalid("adaptive_lod.radius", "局部半径须在 1 至 65536 像素之间")
    if type(lod_radius) not in (int, float) or not 0 < lod_radius <= 1:
        _invalid("adaptive_lod.lod_radius", "层级半径须大于 0 且不超过 1")


class LocalProfile:
    """同一屏幕邻域内按模型 LOD 做局部线性回归。坐标以左下像素中心为 (0, 0)。"""

    def __init__(self, pairs, radius, lod_radius):
        _window(radius, lod_radius)
        self.radius, self.lod_radius = radius, lod_radius
        self._reset()
        points = tuple((x, y, level, obs-level) for (x, y), level, obs in sorted(pairs)
                       if abs(obs-level) <= 1.)
        scale = 1./(radius*radius)

        # 同一位置不同目标层共用空间权重。缓存仅在本次校准内有效。
        @lru_cache(maxsize=256)
        def neighborhood(x, y):
            near = []
            for px, py, level, bias in points:
                dx, dy = x-px, y-py
                w = 1.-(dx*dx+dy*dy)*scale
                if w > 0:
                    near.append((level, bias, w*w))
            return near

        self._near = neighborhood

    def _reset(self):
        self.knots = []
        self.supported = self.flat = self.trimmed = 0
        self.sparse = self.outside = 0
        self.bias_range = self.support_range = None

    def fresh(self):
        """共用只读探针和空间权重缓存，中心与联合覆盖分别计数。"""
        other = copy(self)
        other._reset()
        return other

    def offset_at(self, x, y, lod):
        radius = self.lod_radius
        rows = []
        for level, bias, weight in self._near(x, y):
            delta = level-lod
            if abs(delta) < radius:
                w = 1.-(delta/radius)**2
                if weight*w*w > 1e-12:
                    rows.append((delta, bias, weight*w*w))
        if len(rows) >= 3:
            biases = [b for _, b, _ in rows]
            # 仅在局部偏差分散时计算绝对中位差，避免单点拉偏。
            if max(biases)-min(biases) > .125:
                mid = median(biases)
                limit = max(.125, 4*median(abs(b-mid) for b in biases))
                rows = [r for r in rows if abs(r[1]-mid) <= limit]
                self.trimmed += len(rows) < len(biases)
        if len(rows) < 3:
            self.sparse += 1
            return None
        margin = min(1/16, radius/4)
        if min(rows)[0] > margin or max(rows)[0] < -margin:
            self.outside += 1
            return None
        # 带截距的一元加权拟合。在当前层级居中，层间距过小时退化成加权均值。
        total = sx = sy = sxx = sxy = 0.
        low = high = rows[0][1]
        for delta, bias, weight in rows:
            total += weight
            sx += weight*delta
            sy += weight*bias
            sxx += weight*delta*delta
            sxy += weight*delta*bias
            low, high = min(low, bias), max(high, bias)
        avg = sy/total
        spread = sxx-sx*sx/total
        if spread > total/65536:
            avg -= sx/total*(sxy-sx*avg)/spread
        else:
            self.flat += 1
        value = min(high, max(low, avg))
        self.supported += 1
        if self.bias_range is None:
            self.bias_range = [value, value]
            self.support_range = [len(rows), len(rows)]
        else:
            self.bias_range[0] = min(self.bias_range[0], value)
            self.bias_range[1] = max(self.bias_range[1], value)
            self.support_range[0] = min(self.support_range[0], len(rows))
            self.support_range[1] = max(self.support_range[1], len(rows))
        return value

    def summary(self):
        return dict(radius=self.radius, lod_radius=self.lod_radius, supported_layers=self.supported,
                    sparse_layers=self.sparse, outside_lod_layers=self.outside, flat_layers=self.flat,
                    trimmed_layers=self.trimmed, bias_range=self.bias_range, support_range=self.support_range)


class AdaptiveReview:
    """每层至多再读一次，原始读数与固定偏移复核均保持不变。"""

    def __init__(self, checker, calibration, probe_lod):
        self.name, samples, *local = calibration
        pairs = []
        self.unmatched = self.outliers = 0
        for sample in samples:
            level = probe_lod(sample.pixel)
            if not sample.weight or level is None:
                self.unmatched += 1
            elif abs(sample.lod-level) > 1.:
                self.outliers += 1
            else:
                pairs.append((sample.pixel, level, sample.lod) if local else (level, sample.lod))
        self.profile = LocalProfile(pairs, *local) if local else BiasProfile(pairs)
        self.eligible = len(pairs)
        self.last = max(checker.size).bit_length()-1
        self.stats = Composite(checker)
        self.added = self.cleared = self.original = 0
        self.missing = self.unavailable = self.resampled = self.reused = 0

    def review(self, x, y, original, readings, uv, lod, extra):
        failed = original["status"] == "FAIL"
        self.original += failed
        if original["status"] not in ("PASS", "FAIL"):
            self.missing += 1
            original["adaptive"] = dict(status="NO_REFERENCE")
            return
        layers = [(uv, lod)] + [(coords, level) for _, _, coords, level in extra]
        biases = [self.profile.offset_at(x, y, level) for coords, level in layers]
        if None in biases:
            self.unavailable += 1
            original["adaptive"] = dict(status="NO_CALIBRATION")
            return
        updated = []
        for (weight, row), (coords, level), bias in zip(readings, layers, biases):
            shifted = min(self.last, max(0., level+bias))
            if abs(shifted-level) <= 1e-9:
                self.reused += 1
            else:
                row = self.stats.other.measure(x, y, coords, shifted)
                self.resampled += 1
            updated.append((weight, row))
        final = self.stats.measure(x, y, updated)
        self.added += final["status"] == "FAIL" and not failed
        self.cleared += final["status"] == "PASS" and failed
        original["adaptive"] = dict(final, offsets=biases)

    def summary(self):
        details = dict(local=self.profile.summary()) if isinstance(self.profile, LocalProfile) else {}
        return dict(self.stats.result(), device=self.name, knots=self.profile.knots, **details,
                    eligible_probes=self.eligible, unmatched_probes=self.unmatched,
                    outlier_probes=self.outliers, uncalibrated_pixels=self.unavailable,
                    original_no_reference_pixels=self.missing, resampled_layers=self.resampled,
                    reused_layers=self.reused, extra_failed_pixels=self.added,
                    cleared_pixels=self.cleared, any_failed_pixels=self.original+self.added)
