"""逐像素合成。只有存在连续透明规则时才保留片元链。"""

from array import array
from copy import copy
from math import fsum

from ._atlas_address import OffsetReview
from ._core import QueryError


class Layers:
    """紧凑片元链。按深度、再按场景请求顺序合成，等深时先到者在前。"""

    def __init__(self, count):
        self.head = array("i", [-1])*count
        self.next = array("i")
        self.index = array("i")
        self.z = array("d")
        self.alpha = array("d")

    def add(self, k, z, index, alpha):
        if len(self.z) >= 8_388_608:
            raise QueryError("LIMIT_EXCEEDED", "混合片元超过 8388608 个")
        self.next.append(self.head[k])
        self.head[k] = len(self.z)
        self.index.append(index)
        self.z.append(z)
        self.alpha.append(alpha)

    def resolve(self, k):
        """返回由近到远的目标贡献、完全遮挡者和不计外部遮挡时的目标贡献。"""
        row = []
        i = self.head[k]
        while i >= 0:
            if len(row) == 64:
                raise QueryError("LIMIT_EXCEEDED", "单像素透明合成超过 64 层", pixel_index=k)
            row.append(i)
            i = self.next[i]
        row.reverse()
        row.sort(key=self.z.__getitem__)
        own = through = 1.
        hidden = -1
        contributions, original = [], []
        for i in row:
            index, alpha = self.index[i], self.alpha[i]
            if index < -1:
                through *= 1.-alpha
                if through == 0 and hidden == -1:
                    hidden = index
                continue
            if index >= 0:
                original.append(own*alpha)
                weight = own*through*alpha
                if weight:
                    contributions.append((index, weight))
            own *= 1.-alpha
            if not own:
                break
        total = min(1., fsum(original))
        return contributions, hidden if total and not contributions else -1, total


class Composite:
    """仅汇总有隔离参照的可见目标。方向误差按各层实际法线取峰值。"""

    def __init__(self, checker):
        self.offsets = checker if isinstance(checker, OffsetReview) else None
        self.base = self.offsets.base if self.offsets else checker
        self.variants = {k: Composite(v) for k, v in self.offsets.variants.items()} if self.offsets else {}
        self.extra = 0
        self.other = copy(self.base)
        self.other._reset()
        self.checked = self.incomplete = self.failed = 0
        self.peaks = {}

    def measure(self, x, y, readings):
        if any(row["status"] not in ("PASS", "FAIL")
               or any(row[key]["error"] is None for key in self.base.readers)
               for weight, row in readings):
            self.incomplete += 1
            return dict(status="NO_REFERENCE")
        errors = {}
        if "ao" in self.base.readers:
            # 同一前景在混合图和隔离图中的贡献相消。先合成有符号差，再取绝对值。
            errors["ao"] = abs(fsum(weight*(row["ao"]["actual"][0]-row["ao"]["isolated"][0])
                                    for weight, row in readings))
        if "normal" in self.base.readers:
            errors["normal"] = max(row["normal"]["error"] for weight, row in readings)
        extra = {}
        count = getattr(self, "transmission_samples", None)
        if count and "normal" in errors:
            extra["raw_normal"] = errors["normal"]
            raw = any(v > self.base.limits[k]+1e-9 for k, v in errors.items())
            extra["raw_status"] = "FAIL" if raw else "PASS"
            # 接收端各子点等权，反推该子点的透射率，保留原始角度供保守复核。
            errors["normal"] = max(row["normal"]["error"]*min(1., weight*count)
                                   for weight, row in readings)
        self.checked += 1
        fail = False
        for key, error in errors.items():
            fail |= error > self.base.limits[key]+1e-9
            if key not in self.peaks or self.peaks[key]["error"] < error:
                self.peaks[key] = dict(error=error, pixel=[x, y])
        self.failed += fail
        return dict(status="FAIL" if fail else "PASS", **errors, **extra)

    def result(self):
        return dict(status="FAIL" if self.failed else "PASS" if self.checked else "NO_SAMPLES",
                    checked_pixels=self.checked, no_reference_pixels=self.incomplete,
                    failed_pixels=self.failed, peaks=self.peaks)

    def review(self, x, y, readings, extra):
        primary = self.measure(x, y, readings)
        if self.offsets:
            failed = []
            for bias, variant in self.variants.items():
                rows = [(readings[0][0], self.offsets.latest[bias])]
                for _, alpha, coords, lod in extra:
                    shifted = min(self.offsets.last, max(0., lod+bias))
                    rows.append((alpha, variant.other.measure(x, y, coords, shifted)))
                if variant.measure(x, y, rows)["status"] == "FAIL":
                    failed.append(bias)
            self.extra += bool(failed) and primary["status"] != "FAIL"
            primary["failed_offsets"] = failed
        return primary

    def summary(self):
        data = self.result()
        if self.offsets:
            data["offset_review"] = dict(
                extra_failed_pixels=self.extra, any_failed_pixels=self.failed+self.extra,
                samples=[dict(offset=k, **v.result()) for k, v in self.variants.items()])
        return data
