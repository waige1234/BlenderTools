"""接收端离散子点，解析导数、2×2 邻点差分或同位置实测层级。"""

from math import floor, hypot

from ._atlas_projection import _lod
from ._core import QueryError, checked
from ._queries import _invalid


class History:
    """只存上一帧同一设备、同一子点分布的局部选层偏差。"""

    def __init__(self, name, row, points):
        field = "edge_sampling.receiver_lod"
        self.context = row.get("context")
        if "context" in row and (type(self.context) is not str or len(self.context) != 64):
            _invalid(field, "需要上次返回的 history_context")
        if (set(row)-{"context"} != {"method", "previous_frame", "points", "pairs", "device"}
                or row["device"] != name or row["points"] != points
                or type(row["previous_frame"]) is not int or type(row["pairs"]) not in (tuple, list)
                or not 1 <= len(row["pairs"]) <= 65536):
            _invalid(field, "HISTORY 需要同名设备、上一整数帧、相同点位和 1 至 65536 对层级")
        self.frame = row["previous_frame"]
        self.device = name
        bins = {}
        for pair in row["pairs"]:
            if (type(pair) not in (list, tuple) or len(pair) != 2
                    or any(type(z) not in (int, float) or not 0 <= z <= 31 for z in pair)):
                _invalid(field, "每个历史样本需要差分层级和同位置实测层级")
            q, measured = pair
            if abs(measured-q) <= .5:
                bins.setdefault(round(q*64), []).append(measured-q)
        self.bias = {k: sum(v)/len(v) for k, v in bins.items() if len(v) >= 4}

    def predict(self, q, last):
        key = round(q*64)
        for k in (key, key-1, key+1):
            if k in self.bias:
                return min(float(last), max(0., q+self.bias[k])), True
        return q, False


def check_frame(options, frame, subframe):
    for value in (options or {}).get("receiver_lod", {}).values():
        if isinstance(value, History) and (subframe or frame != value.frame+1):
            _invalid("edge_sampling.receiver_lod", "历史读数必须来自上一整数帧")


def guard(options, identity):
    """显式镜头段允许同一相机跳切。相机平移、旋转不改变标识。"""
    if not options or "receiver_points" not in options:
        return options, {}
    import hashlib
    shot = options.get("history_shot")
    token = hashlib.sha256(repr((shot, identity)).encode("utf8")).hexdigest()
    states = {}
    profiles = dict(options.get("receiver_lod", {}))
    for name, value in profiles.items():
        if isinstance(value, History):
            if value.context is None and shot is None:
                states[name] = "UNGUARDED"
            elif value.context == token:
                states[name] = "MATCHED"
            else:
                profiles[name] = "QUAD"
                states[name] = "RESET"
    effective = dict(options, receiver_lod=profiles) if profiles else options
    return effective, dict(history_context=token, history_states=states)


def validate(profiles, groups):
    if type(profiles) is not dict or not profiles or profiles.keys()-groups.keys():
        _invalid("edge_sampling.receiver_lod", "请按 receiver_points 的组名提供层级")
    result = {}
    count = 0
    for name, row in profiles.items():
        if type(row) is dict and row.get("method") == "HISTORY":
            result[name] = History(name, row, groups[name])
            continue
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
        if isinstance(profile, History):
            info.update(method="HISTORY", previous_frame=profile.frame, device=profile.device,
                        supported_bins=len(profile.bias), predicted=0, uncalibrated=0)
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
        if self.profile == "QUAD" or isinstance(self.profile, History):
            level = quad(surface.target, surface.size, surface.last, x, y, uv)
            if isinstance(self.profile, History):
                level, matched = self.profile.predict(level, surface.last)
                self.info["predicted" if matched else "uncalibrated"] += 1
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
