"""按当前投影求接收端椭圆长轴。标定只修正有效层级，不改变采样方向。"""

from bisect import bisect_right
from functools import lru_cache
from math import atan2, ceil, cos, degrees, floor, fsum, log2, sin
from typing import NamedTuple

from ._atlas_projection import _axes
from ._atlas_taps import Response, distribution, quad_gradients
from ._queries import _invalid


class Line(NamedTuple):
    center: tuple
    step: tuple
    count: int

    def points(self):
        for i in range(self.count):
            t = i-(self.count-1)*.5
            yield self.center[0]+t*self.step[0], self.center[1]+t*self.step[1]


_FIELD = "edge_sampling.receiver_lod"


def _bracket(values, x, circular=False):
    if not circular and not values[0]-1e-5 <= x <= values[-1]+1e-5:
        return ()
    if circular:
        x = (x-values[0]) % 180+values[0]
    else:
        x = min(values[-1], max(values[0], x))
    j = bisect_right(values, x)
    lo = values[j-1]
    if lo == x:
        return ((lo, 1.),)
    hi = values[j] if j < len(values) else values[0]+180
    t = (x-lo)/(hi-lo)
    return ((lo, 1-t), (values[j % len(values)], t))


class Footprint:
    def __init__(self, name, row):
        limit = row.get("max_anisotropy")
        if (set(row)-{"method", "max_anisotropy", "calibration", "response", "derivatives", "request_limit"} or type(limit) is not int
                or limit not in (2, 4, 8, 16)):
            _invalid(_FIELD, "FOOTPRINT 需要 max_anisotropy 为 2、4、8 或 16")
        self.derivatives = row.get("derivatives", "ANALYTIC")
        if self.derivatives not in ("ANALYTIC", "QUAD"):
            _invalid(_FIELD, "导数需为 ANALYTIC 或 QUAD")
        self.response = Response(row["response"], name, limit) if "response" in row else None
        self.request_limit = row.get("request_limit", 0)
        if "request_limit" in row and (type(self.request_limit) is not int or not 1 <= self.request_limit <= 1024):
            _invalid(_FIELD, "request_limit 需要 1 至 1024 的整数")
        self.limit = limit
        self.device = name
        self.table = {}
        if "calibration" not in row:
            return
        spec = row["calibration"]
        if (type(spec) is not dict or set(spec) != {"device", "max_anisotropy", "samples"}
                or spec["device"] != name or type(spec["max_anisotropy"]) is not int
                or spec["max_anisotropy"] != limit or type(spec["samples"]) not in (list, tuple)
                or not 1 <= len(spec["samples"]) <= 8192):
            _invalid(_FIELD, "标定需匹配设备组、过滤上限及 1 至 8192 个样本")
        for sample in spec["samples"]:
            if (type(sample) not in (list, tuple) or len(sample) != 4
                    or any(type(v) not in (int, float) for v in sample)):
                _invalid(_FIELD, "每行需方向角、长短轴比、长轴 log2 宽度和有效层级")
            angle, ratio, q, level = sample
            key = angle, ratio, q
            bias = level-max(0., q-log2(min(limit, ratio))) if 1 <= ratio <= 256 else None
            if (not 0 <= angle < 180 or not 0 <= q <= 31 or not 0 <= level <= 31 or bias is None
                    or abs(bias) > 1 or key in self.table):
                _invalid(_FIELD, "标定坐标无效、重复或偏差超过一层")
            self.table[key] = bias
        self.axes = [sorted(set(v)) for v in zip(*self.table)]
        a, r, q = self.axes
        if (len(a)*len(r)*len(q) != len(self.table)
                or max(y-x for x, y in zip(a, a[1:]+[a[0]+180])) > 45):
            _invalid(_FIELD, "需要完整标定网格，方向循环间隔不超过 45 度")

    def correction(self, angle, aspect, q):
        if not self.table:
            return None
        a, r, levels = self.axes
        ratios = _bracket(r, aspect)
        if not ratios or not _bracket(levels, q):
            return None
        # 按同一短轴过滤宽度对齐相邻轴比，避免将整层平台和过渡区混合。
        effective = q-log2(min(self.limit, aspect))
        directions = _bracket(a, angle, True)
        correction = 0.
        for ratio, wr in ratios:
            widths = _bracket(levels, effective+log2(min(self.limit, ratio)))
            if not widths:
                return None
            correction += wr*sum(wa*wq*self.table[i, ratio, k]
                                 for i, wa in directions for k, wq in widths)
        return correction

    def predictor(self, size, last, info, probes=()):
        # 仿射三角形整片共用导数。透视变化时仍按原始浮点导数逐点求值。
        @lru_cache(maxsize=256)
        def solve(dx, dy):
            major, minor, diff, cross = _axes(dx, dy, size)
            theta = atan2(cross, diff)/2 if diff or cross else 0.
            angle = degrees(theta) % 180
            aspect = major/minor if minor else float("inf")
            width = max(1., minor, major/self.limit)
            count = min(self.limit, max(1, ceil(major/width-1e-5)))
            bias = self.correction(angle, aspect, log2(major)) if major > 1 and minor else None
            level = min(float(last), max(0., log2(width)+(bias or 0.)))
            step = cos(theta)*major/(size[0]*count), sin(theta)*major/(size[1]*count)
            return level, angle, step, count, bias is not None

        info.update(method="FOOTPRINT", device=self.device, max_anisotropy=self.limit,
                    calibration_samples=len(self.table), calibrated=0, fallback=0, line_samples=0)

        local = set(probes)
        if self.response:
            if size != self.response.size:
                _invalid(_FIELD, "响应与实际图集尺寸不符")
            info.update(response_samples=len(self.response.rows), measured=0, texel_contributions=0)
        info.update(derivatives=self.derivatives, local_axes=[])

        def predict(target, x, y, uv):
            a, gx, gy = target
            q = a[3]+gx[3]*(x-a[0])+gy[3]*(y-a[1])
            measured = None
            if self.derivatives == "QUAD" or self.response:
                dx, dy = quad_gradients(q, gx, gy, x, y, uv)
                if self.response:
                    measured = self.response.match(x, y, uv, dx, dy)
            if self.derivatives == "ANALYTIC":
                dx = (gx[4]-uv[0]*gx[3])/q, (gx[5]-uv[1]*gx[3])/q
                dy = (gy[4]-uv[0]*gy[3])/q, (gy[5]-uv[1]*gy[3])/q
            level, angle, step, count, matched = solve(dx, dy)
            pixel = floor(x), floor(y)
            if pixel in local:
                detail = dict(pixel=list(pixel), position=[x, y], axis_degrees=angle, predicted_lod=level)
                if measured:
                    detail["distribution"] = distribution(measured, size)
                info["local_axes"].append(detail)
            bounds = info.get("axis_degrees")
            if bounds is None:
                info["axis_degrees"] = [angle, angle]
            else:
                bounds[0], bounds[1] = min(bounds[0], angle), max(bounds[1], angle)
            if measured:
                info["measured"] += 1
                info["texel_contributions"] += len(measured.taps)
                return fsum(k*w for k, _, _, w, _ in measured.taps), measured
            info["line_samples"] += count
            info["calibrated" if matched else "fallback"] += 1
            bounds = info.get("line_count")
            if bounds is None:
                info["line_count"] = [count, count]
            else:
                bounds[0], bounds[1] = min(bounds[0], count), max(bounds[1], count)
            return level, Line(tuple(uv), step, count)

        return predict
