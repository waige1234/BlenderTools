"""把恒值淡入链封装为受限包络。保留全部插值结点，不修改动作键。"""

from ._core import QueryError


def pack(spans):
    result = []
    for left, right, fade, value in spans:
        if not fade:
            result.append([left, right, [[left, value]]])
            continue
        # 后一段自前一结点开始淡入。只允许与上一层的保持区间精确衔接。
        start, end, points = result[-1]
        t = left+fade
        if not (left == points[-1][0] and left < t == end <= right):
            raise QueryError("FRAME_PRECISION", "不能无损合并不连续的淡入链")
        points.append([t, value])
        result[-1][1] = right
    return result


def state(curve, spans, create, require):
    if create:
        require(not curve.modifiers)
        for i, (left, right, points) in enumerate(spans, 1):
            mod = curve.modifiers.new("ENVELOPE")
            mod.name = f"BT Envelope {i:02d}"
            mod.use_restricted_range = True
            mod.frame_end = right
            mod.frame_start = left
            mod.reference_value = 0.
            mod.default_min, mod.default_max = (0. if len(points[0]) == 3 else -1.), 1.
            # 先按宽间距建点，再按严格递增的实际浮点时刻赋值，避免相邻点被 add 合并。
            for j in range(len(points)):
                mod.control_points.add(j)
            require(len(mod.control_points) == len(points))
            # Blender 5.1.2 单个控制点的 RNA 更新可能使宿主崩溃。只走集合批写，禁止逐点回退。
            values = [p[1] for p in points]
            mod.control_points.foreach_set("frame", [p[0] for p in points])
            mod.control_points.foreach_set("min", values)
            mod.control_points.foreach_set("max", [p[-1] for p in points])
    require(len(curve.modifiers) == len(spans))
    settings = []
    for m, (left, right, points) in zip(curve.modifiers, spans):
        require(m.type == "ENVELOPE" and m.is_valid and not m.mute and m.use_restricted_range
                and not m.use_influence and (m.reference_value, m.default_min, m.default_max) == (0., 0. if len(points[0]) == 3 else -1., 1.)
                and (m.frame_start, m.frame_end, m.blend_in, m.blend_out) == (left, right, 0., 0.)
                and [(p.frame, p.min, p.max) for p in m.control_points] == [(p[0], p[1], p[-1]) for p in points])
        settings.append((m.name, m.active, m.show_expanded, m.influence))
    return settings
