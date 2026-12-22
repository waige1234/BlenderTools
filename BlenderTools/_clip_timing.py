"""交接前的时钟风险。只读原键，按源场景帧比较两端的时间尺度。"""

from math import frexp, isclose

from ._dense_export import MIN_BASE
from ._keyframe_values import _EPS, _MAX_FRAME, _single


# 本机构建的近键求值现象，与接收写键时保护相邻键的 _EPS 是两个独立判断。
NEAR = 1e-4
NEAR_FRACTION = .01
ROUNDING_FRACTION = 1e-4


def valid_clock(fps, base):
    return (type(fps) is int and 1 <= fps <= 32767
            and type(base) in (int, float) and MIN_BASE <= base <= 1e6)


def grid_safe(end, source, target, divisions):
    """与接收端共用网格检查。导入器实际采用的帧率留待复读时核准。"""
    last = end/source*target
    return last <= _MAX_FRAME and target/(source*divisions) > max(_EPS, last*2e-6)


def half_ulp(frame):
    """单精度最近舍入的局部半间距。二次幂边界取较宽的一侧。"""
    return 2.**max(-150, frexp(frame)[1]-25) if frame else 2.**-150


class _Segments:
    def __init__(self, source, target, scale, bounds, warnings):
        self.source, self.target, self.scale = source, target, scale
        self.low, self.high = sorted(bounds)
        self.warnings = warnings
        self.data = dict(source_radius=NEAR*scale, target_radius=NEAR*source/target, segments=0,
                         narrow_segments=0, mismatched_segments=0, rounding_segments=0,
                         max_rounding=0., max_half_ulp=0., examples=[])

    def observe(self, path, index, first, last, scene_time):
        # 按完整键距估计斜坡的敏感程度。只在片段内估计时钟分辨率，
        # 投影偏移也只统计范围内的真实原键，避免把裁切点误当作原键。
        span = (last-first)*self.scale
        a, b = max(self.low, first), min(self.high, last)
        x, y = scene_time(a), scene_time(b)
        drift = 0.
        for key, frame in ((first, x), (last, y)):
            if self.low <= key <= self.high:
                projected = frame/self.source*self.target
                drift = max(drift, abs(_single(projected)-projected)*self.source/self.target)
        far = max(abs(x), abs(y))
        half = max(half_ulp(max(abs(a), abs(b)))*self.scale, half_ulp(far),
                   half_ulp(far/self.source*self.target)*self.source/self.target)
        data = self.data
        data["segments"] += 1
        data["max_rounding"] = max(drift, data["max_rounding"])
        data["max_half_ulp"] = max(half, data["max_half_ulp"])
        src, dst = data["source_radius"], data["target_radius"]
        narrow = max(src, dst) >= NEAR_FRACTION*span
        rounding = half >= min(ROUNDING_FRACTION*span, src, dst)
        if narrow:
            data["narrow_segments"] += 1
            self.warnings.add("KEY_NEIGHBORHOOD")
            if not isclose(src, dst, rel_tol=1e-6):
                data["mismatched_segments"] += 1
                self.warnings.add("KEY_CLOCK_MISMATCH")
        if rounding:
            data["rounding_segments"] += 1
            self.warnings.add("FRAME_ROUNDING_RISK")
        if narrow or rounding:
            examples = data["examples"]
            examples.append(dict(path=path, index=index, scene_range=sorted((x, y)), span=span,
                                 narrow=narrow, rounding=rounding, max_rounding=drift, half_ulp=half))
            examples.sort(key=lambda e: e["span"])
            del examples[4:]


def prepare(plan, clip, warnings):
    """与原来的逐槽检查共用一次扫描。形态只接受独立活动动作。"""
    request = plan.get("request", {})
    if "receiver_fps" not in request:
        return None, None
    source = plan["original"]["sampling"]["fps_effective"]
    target = request["receiver_fps"]/request["receiver_fps_base"]
    safe = grid_safe(clip["scene_range"][1], source, target, plan.get("subdivisions", 1))
    if not safe:
        warnings.add("RECEIVER_GRID_RISK")
    pose = _Segments(source, target, clip.get("scale", 1.), clip["action_range"], warnings)
    shape = None
    if plan["shape"]["action"]:
        shape = _Segments(source, target, 1., clip["scene_range"], warnings)
    clip["timing_risk"] = dict(source_rate=source, target_rate=target, grid_safe=safe,
                               pose=pose.data, shape=shape.data if shape else None)
    return pose, shape
