"""接收端离散子点，解析导数、2×2 邻点差分或同位置实测层级。"""

from math import floor, hypot

from ._atlas_projection import _lod
from ._core import QueryError, checked
from ._queries import _invalid


def validate(profiles, groups):
    if type(profiles) is not dict or not profiles or profiles.keys()-groups.keys():
        _invalid("edge_sampling.receiver_lod", "请按 receiver_points 的组名提供层级")
    result = {}
    count = 0
    for name, row in profiles.items():
        if row == "QUAD":
            result[name] = row
            continue
        field = "edge_sampling.receiver_lod"
        if type(row) is not dict or set(row) != {"origin", "size", "points", "levels"}:
            _invalid(field, "需要 QUAD 或包含 origin、size、points、levels 的读回")
        start, size = row["origin"], row["size"]
        if (not all(type(p) in (tuple, list) and len(p) == 2 and all(type(v) is int for v in p)
                    for p in (start, size)) or min(start) < 0 or min(size) < 1
                or row["points"] != groups[name]):
            _invalid(field, "读回坐标、尺寸或子点顺序错误")
        levels = row["levels"]
        n = size[0]*size[1]*len(groups[name])
        count += n
        if (count > 1048576 or type(levels) not in (tuple, list) or len(levels) != n
                or any(type(z) not in (int, float) or not 0 <= z <= 31 for z in levels)):
            _invalid(field, "层级读数错误或超过 1048576 项")
        result[name] = dict(origin=tuple(start), size=tuple(size), levels=tuple(levels))
    return result


def quad(target, size, last, x, y, uv):
    # 同一个子点偏移，向相邻的偶/奇像素取差。纹理寻址在导数之后。
    a, gx, gy = target
    sx, sy = x-a[0], y-a[1]
    q = a[3]+gx[3]*sx+gy[3]*sy
    lengths = []
    for coord, step in ((x, gx), (y, gy)):
        divisor = q+(-step[3] if floor(coord) % 2 else step[3])
        if divisor <= 0:
            raise QueryError("INVALID_RESULT", "像素邻点越过投影奇点")
        lengths.append(hypot((step[4]-uv[0]*step[3])*size[0], (step[5]-uv[1]*step[3])*size[1])/divisor)
    return _lod(max(lengths), last)


class Receiver:
    def __init__(self, surface, profile, n, info):
        self.profile, self.n, self.info = profile, n, info
        self.total = self.peak = self.bias = 0.
        info["method"] = "MEASURED" if isinstance(profile, dict) else profile or "ANALYTIC"
        if isinstance(profile, dict):
            x, y = self.origin = profile["origin"]
            w, h = profile["size"]
            self.width = w
            x0, x1, y0, y1 = surface.bounds
            if (x > x0 or y > y0 or x+w < x1 or y+h < y1 or
                    any(v > surface.last for v in checked(profile["levels"]))):
                _invalid("edge_sampling.receiver_lod", "层级越界或读回未覆盖目标包围框")

    def adjust(self, surface, k, reading):
        weight, uv, lod, u, v = reading
        x, y = u+.5, v+.5
        if self.profile == "QUAD":
            level = quad(surface.target, surface.size, surface.last, x, y, uv)
        else:
            i = (floor(y)-self.origin[1])*self.width+floor(x)-self.origin[0]
            level = self.profile["levels"][i*self.n+k]
        self.total += abs(level-lod)
        self.bias += level-lod
        self.peak = max(self.peak, abs(level-lod))
        limits = self.info.get("applied_range")
        self.info["applied_range"] = ([min(limits[0], level), max(limits[1], level)]
                                      if limits else [level, level])
        return weight, uv, level, u, v

    def finish(self):
        n = self.info["shade_points"]
        if self.profile and n:
            self.info.update(mean_abs_shift=self.total/n, peak_shift=self.peak, mean_shift=self.bias/n)
