"""对指定屏幕中心位置复用线性纹素响应，公开接口只回传分布摘要。"""

from math import atan2, degrees, floor, fsum, hypot, isfinite
from typing import NamedTuple

from ._core import QueryError, checked
from ._queries import _invalid


_FIELD = "edge_sampling.receiver_lod.response"


class Measured(NamedTuple):
    center: tuple
    taps: tuple


def _taps(values, size):
    if type(values) not in (tuple, list) or not 1 <= len(values) <= 128:
        _invalid(_FIELD, "每点需要 1 至 128 个非零贡献")
    used = set()
    for row in values:
        if (type(row) not in (list, tuple) or len(row) != 4
                or any(type(v) is not int for v in row[:3])
                or type(row[3]) not in (int, float) or not 0 < row[3] <= 1):
            _invalid(_FIELD, "需要层级、整数纹素坐标和正权重")
        k, x, y, _ = row
        if (not 0 <= k < max(size).bit_length() or not 0 <= x < max(1, size[0] >> k)
                or not 0 <= y < max(1, size[1] >> k) or (k, x, y) in used):
            _invalid(_FIELD, "层级或纹素坐标重复或越界")
        used.add((k, x, y))
    total = fsum(r[-1] for r in values)
    if abs(total-1.) > 2e-5:
        _invalid(_FIELD, "纹素权重和偏离 1")
    return tuple((k, x, y, w/total, False) for k, x, y, w in values)


class Response:
    def __init__(self, spec, name, limit):
        if (type(spec) is not dict or set(spec) != {"device", "max_anisotropy", "image_size", "extension", "samples"}
                or spec["device"] != name or type(spec["max_anisotropy"]) is not int
                or spec["max_anisotropy"] != limit or spec["extension"] != "REPEAT"):
            _invalid(_FIELD, "响应需要同一设备组、过滤上限与 REPEAT 寻址")
        size, samples = spec["image_size"], spec["samples"]
        if (type(size) not in (list, tuple) or len(size) != 2
                or any(type(v) is not int or not 1 <= v <= 65536 or v & (v-1) for v in size)
                or type(samples) not in (list, tuple) or not 1 <= len(samples) <= 16384):
            _invalid(_FIELD, "需要二次幂纹理尺寸和 1 至 16384 个屏幕中心位置")
        self.size, self.rows = tuple(size), {}
        count = 0
        for row in checked(samples):
            if (type(row) not in (list, tuple) or len(row) != 4
                    or any(type(v) is not int or v < 0 for v in row[:2])):
                _invalid(_FIELD, "每行需要屏幕 x、y、UV 与导数、纹素响应")
            x, y, coords, weights = row
            if ((x, y) in self.rows or type(coords) not in (list, tuple) or len(coords) != 6
                    or any(type(v) not in (int, float) or not -1e10 <= v <= 1e10 for v in coords)):
                _invalid(_FIELD, "重复位置或 UV 与导数错误")
            taps = _taps(weights, self.size)
            count += len(taps)
            if count > 262144:
                _invalid(_FIELD, "单组纹素响应超过 262144 项")
            self.rows[x, y] = tuple(coords), taps

    def match(self, x, y, uv, dx, dy):
        entry = self.rows.get((floor(x), floor(y)))
        if entry is None:
            return None
        coords, taps = entry
        if any(not isfinite(v) or abs(v-w)*self.size[i % 2] > .002
               for i, (v, w) in enumerate(zip((*uv, *dx, *dy), coords, strict=True))):
            _invalid(_FIELD, "当前 UV 或相邻差分与响应不符，请重新测量")
        return Measured(tuple(uv), taps)


def distribution(sample, size):
    # 在中心附近展开周期坐标。统计已合并的纹素中心，不推断厂商内部采样次数。
    points = []
    levels = {}
    for level, x, y, weight, _ in sample.taps:
        levels[level] = levels.get(level, 0.)+weight
        dx, dy = ((((i+.5)/max(1, n >> level)-u+.5) % 1.-.5)*n
                  for i, u, n in zip((x, y), sample.center, size))
        points.append((dx, dy, weight))
    cx = fsum(x*w for x, y, w in points)
    cy = fsum(y*w for x, y, w in points)
    diff = fsum(((x-cx)**2-(y-cy)**2)*w for x, y, w in points)
    cross = 2*fsum((x-cx)*(y-cy)*w for x, y, w in points)
    axis = degrees(atan2(cross, diff)/2) % 180 if hypot(diff, cross) > 1e-10 else None
    return dict(count=len(points), centroid=[cx, cy], axis_degrees=axis, max_weight=max(w for _, _, w in points),
                effective_count=1/fsum(w*w for _, _, w in points), levels=sorted(levels.items()))


def quad_gradients(q, gx, gy, x, y, uv):
    # 这组 D3D11 探针的 ddx/ddy 共享偶行偶列的基点。先回到齐次坐标，
    # 不能在透视除法后直接平移导数。坐标原点与设备窗口的奇偶相位须一致。
    i, j = floor(x) % 2, floor(y) % 2
    base = q-i*gx[3]-j*gy[3]
    if base <= 0:
        raise QueryError("INVALID_RESULT", "片元组越过投影奇点")
    anchor = tuple((q*uv[k]-i*gx[4+k]-j*gy[4+k])/base for k in range(2))
    return _difference(base, gx, anchor), _difference(base, gy, anchor)


def _difference(q, step, uv):
    divisor = q+step[3]
    if divisor <= 0:
        raise QueryError("INVALID_RESULT", "像素邻点越过投影奇点")
    return (step[4]-uv[0]*step[3])/divisor, (step[5]-uv[1]*step[3])/divisor


def requests(rows, profile, info, limits):
    """按距报警线的相对距离排列候选，已复核位置不重复请求。"""
    from heapq import nsmallest
    measured = profile.response.rows if profile.response else {}
    info["request_count"] = 0

    def candidates():
        for (x, y), (_, _, row) in checked(rows.items()):
            if (x, y) in measured or not row or not (row.get("critical") or row["status"] == "FAIL"):
                continue
            info["request_count"] += 1
            peak = max((row[k]/limit for k, limit in limits.items() if limit > 0 and k in row), default=1.)
            yield abs(peak-1.), y, x

    info["response_requests"] = [[x, y] for _, y, x in nsmallest(profile.request_limit, candidates())]
