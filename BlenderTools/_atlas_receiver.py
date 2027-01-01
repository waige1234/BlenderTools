"""接收端离散子点，解析导数、2×2 邻点差分或同位置实测层级。"""

from math import acos, degrees, dist, floor, hypot, isfinite, log2

from ._atlas_projection import _lod
from ._atlas_footprint import Footprint
from ._core import QueryError, checked
from ._queries import _invalid


class Calibration:
    """独立标定与历史配对共享相同的局部偏差模型。"""

    def __init__(self, name, row, field="edge_sampling.receiver_baseline"):
        if (type(row) is not dict or set(row) != {"device", "pairs"} or row["device"] != name
                or type(row["pairs"]) not in (tuple, list) or not 1 <= len(row["pairs"]) <= 65536):
            _invalid(field, "需要同名设备和 1 至 65536 对层级")
        self.device = name
        self.bias = _bins(row["pairs"], field)

    def predict(self, q, last):
        key = round(q*64)
        for k in (key, key-1, key+1):
            if k in self.bias:
                return min(float(last), max(0., q+self.bias[k])), True
        return q, False


class History(Calibration):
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
        super().__init__(name, dict(device=name, pairs=row["pairs"]), field)


def _bins(pairs, field):
    bins = {}
    for pair in pairs:
        if (type(pair) not in (list, tuple) or len(pair) != 2
                or any(type(z) not in (int, float) or not 0 <= z <= 31 for z in pair)):
            _invalid(field, "每个样本需要差分层级和同位置实测层级")
        q, measured = pair
        if abs(measured-q) <= .5:
            bins.setdefault(round(q*64), []).append(measured-q)
    return {k: sum(v)/len(v) for k, v in bins.items() if len(v) >= 4}


def controls(options, out):
    groups = out.get("receiver_points", {})
    if "receiver_margin" not in options and any(getattr(p, "request_limit", 0)
                                                 for p in out.get("receiver_lod", {}).values()):
        _invalid("edge_sampling.receiver_margin", "请求临界响应需要 receiver_margin")
    if "receiver_kernel" in options:
        kernels = options["receiver_kernel"]
        if (type(kernels) is not dict or not kernels or kernels.keys()-groups.keys()
                or any(v != "FIXED8_XY" for v in kernels.values())):
            _invalid("edge_sampling.receiver_kernel", "按接收组指定已验证的 FIXED8_XY")
        if any(isinstance(out.get("receiver_lod", {}).get(k), Footprint) for k in kernels):
            _invalid("edge_sampling.receiver_kernel", "FOOTPRINT 不能与三线性定点模型叠加")
        out["receiver_kernel"] = dict(kernels)
    if "receiver_baseline" in options:
        values = options["receiver_baseline"]
        if (type(values) is not dict or not values or values.keys()-groups.keys()
                or any(not isinstance(out.get("receiver_lod", {}).get(k), History)
                       and out.get("receiver_lod", {}).get(k) != "QUAD" for k in values)):
            _invalid("edge_sampling.receiver_baseline", "独立标定只适用于 QUAD 或 HISTORY 接收组")
        out["receiver_baseline"] = {k: Calibration(k, v) for k, v in values.items()}
    if "history_motion" in options:
        rule = options["history_motion"]
        field = "edge_sampling.history_motion"
        if (not groups or type(rule) is not dict or set(rule)-{"distance", "degrees", "previous", "zoom_ratio", "previous_scale"}
                or any(type(rule.get(k)) not in (int, float) or not 0 < rule[k] <= limit
                       for k, limit in (("distance", 1e15), ("degrees", 180)))):
            _invalid(field, "需要正的距离阈值和 (0,180] 度角度阈值")
        if "zoom_ratio" in rule:
            if (type(rule["zoom_ratio"]) not in (int, float) or not 1 < rule["zoom_ratio"] <= 1e6
                    or ("previous" in rule) != ("previous_scale" in rule)):
                _invalid(field, "变焦倍率阈值须大于 1，上一位姿与水平投影比例须成对")
        if "previous_scale" in rule and ("zoom_ratio" not in rule
                or type(rule["previous_scale"]) not in (int, float) or not 1e-30 <= rule["previous_scale"] <= 1e30):
            _invalid(field, "需要变焦阈值与上一帧 projection_scale")
        out["history_motion"] = dict(rule)
        if "previous" in rule:
            pose = rule["previous"]
            if (type(pose) not in (list, tuple) or len(pose) != 7
                    or any(type(v) not in (int, float) or not -1e30 <= v <= 1e30 for v in pose)
                    or abs(hypot(*pose[3:])-1.) > 1e-5):
                _invalid(field, "请传回上一帧的 camera_pose")
            out["history_motion"]["previous"] = tuple(pose)


def movement(rule, pose, scale=None):
    if not pose or not all(map(isfinite, pose)):
        raise QueryError("INVALID_RESULT", "无法读取相机位姿")
    extra = {}
    if "zoom_ratio" in rule:
        if scale is None or not 1e-30 <= scale <= 1e30:
            raise QueryError("INVALID_RESULT", "无法读取相机投影比例")
        extra["projection_scale"] = scale
    before = rule.get("previous")
    if before is None:
        return dict(camera_pose=pose, motion_status="NO_PREVIOUS", **extra)
    length = dist(before[:3], pose[:3])
    dot = abs(sum(a*b for a, b in zip(pose[3:], before[3:])))
    angle = degrees(2*acos(min(1., dot/(hypot(*pose[3:])*hypot(*before[3:])))))
    causes = []
    if length >= rule["distance"]:
        causes.append("TRANSLATION")
    if angle >= rule["degrees"]:
        causes.append("ROTATION")
    if extra:
        previous = rule["previous_scale"]
        extra["motion_zoom"] = max(previous/scale, scale/previous)
        extra["zoom_lod_delta"] = log2(previous/scale)
        extra["zoom_direction"] = "IN" if scale > previous else "OUT" if scale < previous else "HOLD"
        if extra["motion_zoom"] >= rule["zoom_ratio"]:
            causes.append("ZOOM")
    return dict(camera_pose=pose, motion_status="JUMP" if causes else "TRACK", motion_causes=causes,
                motion_distance=length, motion_degrees=angle, **extra)


def check_frame(options, frame, subframe):
    for value in (options or {}).get("receiver_lod", {}).values():
        if isinstance(value, History) and (subframe or frame != value.frame+1):
            _invalid("edge_sampling.receiver_lod", "历史读数必须来自上一整数帧")


def guard(options, identity, pose=None, scale=None):
    """显式镜头段允许同一相机跳切。相机平移、旋转不改变标识。"""
    if not options or "receiver_points" not in options:
        return options, {}
    import hashlib
    shot = options.get("history_shot")
    if "receiver_kernel" in options:
        identity = identity, sorted(options["receiver_kernel"].items())
    token = hashlib.sha256(repr((shot, identity)).encode("utf8")).hexdigest()
    states = {}
    motion = movement(options["history_motion"], pose, scale) if "history_motion" in options else {}
    baselines = options.get("receiver_baseline", {})
    profiles = dict(options.get("receiver_lod", {}))
    for name, value in profiles.items():
        if isinstance(value, History):
            if motion and (motion["motion_status"] != "TRACK" or value.context is None):
                profiles[name] = "QUAD"
                states[name] = "RESET"
            elif value.context is None and shot is None:
                states[name] = "UNGUARDED"
            elif value.context == token:
                states[name] = "MATCHED"
            else:
                profiles[name] = "QUAD"
                states[name] = "RESET"
        if name in baselines and profiles[name] == "QUAD":
            profiles[name] = baselines[name]
    effective = dict(options)
    effective.pop("receiver_baseline", None)
    effective.pop("history_motion", None)
    if profiles:
        effective["receiver_lod"] = profiles
    return effective, dict(history_context=token, history_states=states, **motion)


def validate(profiles, groups):
    if type(profiles) is not dict or not profiles or profiles.keys()-groups.keys():
        _invalid("edge_sampling.receiver_lod", "请按 receiver_points 的组名提供层级")
    result = {}
    count = 0
    for name, row in profiles.items():
        if type(row) is dict and row.get("method") == "FOOTPRINT":
            if ("response" in row or "request_limit" in row) and groups[name] != [[.5, .5]]:
                _invalid("edge_sampling.receiver_lod", "纹素响应需要单个像素中心")
            result[name] = Footprint(name, row)
            continue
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
    def __init__(self, surface, profile, n, info, probes=()):
        self.profile, self.n, self.info = profile, n, info
        self.total = self.peak = self.bias = 0.
        info["method"] = "MEASURED" if isinstance(profile, dict) else profile or "ANALYTIC"
        if isinstance(profile, Footprint):
            self.predict = profile.predictor(tuple(surface.size), surface.last, info, probes)
        if isinstance(profile, Calibration):
            info.update(method="BASELINE", device=profile.device, supported_bins=len(profile.bias),
                        predicted=0, uncalibrated=0)
            if isinstance(profile, History):
                info.update(method="HISTORY", previous_frame=profile.frame)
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
        if isinstance(self.profile, Footprint):
            level, uv = self.predict(surface.target, x, y, uv)
        elif self.profile == "QUAD" or isinstance(self.profile, Calibration):
            level = quad(surface.target, surface.size, surface.last, x, y, uv)
            if isinstance(self.profile, Calibration):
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
        if self.info.get("measured") != self.info.get("response_samples"):
            _invalid("edge_sampling.receiver_lod", "响应含目标外或当前不可见的位置")
        n = self.info["shade_points"]
        if self.profile and n:
            self.info.update(mean_abs_shift=self.total/n, peak_shift=self.peak, mean_shift=self.bias/n)
