"""窄峰接收副本。用局部常量的线性淡入还原相邻键间插值，不写大斜率截距。"""

from ._clip_timing import NEAR
from ._core import QueryError, checked
from ._source_window import boundary
from ._keyframe_values import _single
from ._source_local import timeline


def intervals(meta, grid, times, scale):
    """只连接相邻的格外源键或八倍原键，拒绝跨越已有中心、换值键或不完整的窗口。"""
    data = meta["adaptive"]
    info = data["stats"]["neighbors"]
    if info["mode"] != "WINDOW" or info["shifts"]:
        raise QueryError("ADAPTIVE_CHANNELS", "斜坡修正只支持没有换值的 WINDOW 交接")
    start = meta["start"]
    anchors = {start+i/8: i for i in range(grid["count"])}
    hints = set(data["stats"]["hints"]["keys"])
    samples = {s["frame"]: t for s, (t, _) in zip(data["samples"], times, strict=True)}
    centers = sorted(anchors.keys() | hints)
    ranges = []
    sides = set()
    for a, b in checked(zip(centers, centers[1:])):
        if not 4*NEAR < b-a <= 1/256 or a not in anchors and a not in samples or b not in anchors and b not in samples:
            continue
        if a in anchors and b in anchors:
            continue
        sides.update(((a, 1), (b, -1)))
        ranges.append((a, b))
    if (not ranges or len(ranges) > 16 or any((c, 1 if w > 0 else -1) not in sides
            or abs(w) not in (1., scale) for c, w in info["windows"])):
        raise QueryError("ADAPTIVE_CHANNELS", "窄峰端点、窗口或条带缩放与交接不符")
    dense = set(data["stats"]["local"]["regions"])
    strides = [data["stride"] if i in dense else 16 for i in range(grid["count"]-1)]
    _, mids = timeline(start, strides, data["stats"]["hints"]["frames"])
    ratio = grid["target_rate"]/(meta["fps"]/meta["fps_base"])
    protected = {}
    for a, b in ranges:
        times_in_range = [t*ratio for t in mids if a < t < b]
        protected[a] = [_single(int(x)+_single(x-int(x))) for x in times_in_range]
    return ranges, anchors, samples, protected


def schedule(context, rows, extras, ratio, width, threshold):
    """仅处理快速变化的标量。角度按四元数分量、位置按米、形态按权重筛选。"""
    ranges, anchors, samples, protected = context
    blends, holds = [], {}
    for a, b in ranges:
        def point(t):
            if t in anchors:
                row = rows[anchors[t]]
                return row["frame"], row["value"]
            return samples[t], extras[samples[t]]

        points = [point(a), *(point(t) for t in samples if a < t < b), point(b)]
        left, right = points[0][0], points[-1][0]
        values = [v for _, v in points]
        if max(values)-min(values) < threshold:
            continue
        low, high = boundary(a, width, ratio), boundary(b, -width, ratio)
        if (not left < low < high < right or any(not low < t < high for t, _ in points[1:-1])
                or any(y-x <= 2*NEAR for (x, _), (y, _) in zip(points, points[1:]))):
            raise QueryError("FRAME_PRECISION", "斜坡平台与补采键无法分离", start=a, end=b)
        # 复核时钟与存键时钟分别舍入。拒绝把原中点移入平台或使其跨过近键取值边界。
        if not protected[a] or any(not low < x < high or any(abs(x-t) <= NEAR for t, _ in points)
                                   for x in protected[a]):
            raise QueryError("FRAME_PRECISION", "接收端原中点过于接近平台或补采键", start=a, end=b)
        # 每个结点从上一个键开始淡入，在下一个键前保持。下一个修改器负责淡出。
        # 单段且两端自然平台已足够窄时，无需覆盖内部线性插值。
        if len(points) > 2 or min(low-left, right-high) <= NEAR:
            for i, (x, value) in enumerate(points):
                begin = points[i-1][0] if i else x
                end = points[i+1][0] if i+1 < len(points) else x
                if i == 0 and blends and blends[-1][1] == x and blends[-1][3] == value:
                    # 前一段的末值也是下一段的初值，淡入结束后可继续保持。
                    blends[-1] = (blends[-1][0], end, blends[-1][2], value)
                else:
                    blends.append((begin, end, x-begin, value))
        for (x, value), edge in ((points[0], low), (points[-1], high)):
            lo, hi, _, _ = holds.get(x, (x, x, 0., value))
            holds[x] = (min(lo, edge), max(hi, edge), 0., value)
    return blends+list(holds.values())


def state(curve, spans, create, require):
    if create:
        require(not curve.modifiers)
        for i, (left, right, blend, value) in enumerate(spans, 1):
            mod = curve.modifiers.new("GENERATOR")
            mod.name = f"BT Ramp {i:02d}"
            mod.use_restricted_range = True
            mod.frame_end = right
            mod.frame_start = left
            mod.blend_in = blend
            mod.poly_order = 1
            mod.coefficients = [value, 0.]
    require(len(curve.modifiers) == len(spans))
    settings = []
    for m, (left, right, blend, value) in zip(curve.modifiers, spans):
        require(m.type == "GENERATOR" and m.mode == "POLYNOMIAL" and m.poly_order == 1
                and not m.use_additive and tuple(m.coefficients) == (value, 0.)
                and m.is_valid and not m.mute and m.use_restricted_range and not m.use_influence
                and (m.frame_start, m.frame_end, m.blend_in, m.blend_out) == (left, right, blend, 0.))
        settings.append((m.name, m.active, m.show_expanded, m.influence))
    return settings
