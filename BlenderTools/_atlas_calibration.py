"""按设备实测的图集层级校准合成风险。超限标签与实测颜色不参与拟合。"""

from bisect import bisect_left
from statistics import median

from ._atlas_blend import Composite
from ._queries import _invalid


def select_device(name, devices, sources):
    if name is None:
        return None
    if type(name) is not str or not sources or name not in dict(devices):
        _invalid("adaptive_lod", "请选择 device_samples 中的设备名，并提供 maps")
    return name, dict(devices)[name]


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


class AdaptiveReview:
    """每层至多再读一次，原始读数与固定偏移复核均保持不变。"""

    def __init__(self, checker, calibration, probe_lod):
        self.name, samples = calibration
        pairs = []
        self.unmatched = self.outliers = 0
        for sample in samples:
            level = probe_lod(sample.pixel)
            if not sample.weight or level is None:
                self.unmatched += 1
            elif abs(sample.lod-level) > 1.:
                self.outliers += 1
            else:
                pairs.append((level, sample.lod))
        self.profile = BiasProfile(pairs)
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
        biases = [self.profile.offset(level) for coords, level in layers]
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
        return dict(self.stats.result(), device=self.name, knots=self.profile.knots,
                    eligible_probes=self.eligible, unmatched_probes=self.unmatched,
                    outlier_probes=self.outliers, uncalibrated_pixels=self.unavailable,
                    original_no_reference_pixels=self.missing, resampled_layers=self.resampled,
                    reused_layers=self.reused, extra_failed_pixels=self.added,
                    cleared_pixels=self.cleared, any_failed_pixels=self.original+self.added)
