"""按动作归属定位两侧相邻源浮点时刻映射到同一接收时刻的近键平台。"""

from ._clip_timing import valid_clock
from ._component_corners import _next
from ._pulse_clock import project
from ._source_window import boundary


def inspect(report, fps, base, target):
    native = fps/base
    groups = {}
    for owner in ("pose", "shape"):
        scale = report["scale"] if owner == "pose" else 1.
        for channel in (report[owner] or {"channels": []})["channels"]:
            for frame in channel["holds"]:
                for sign in (-1, 1):
                    a = boundary(frame, sign*scale, 1.)
                    b = _next(a, sign)
                    key = (owner, frame, sign, a, b)
                    groups.setdefault(key, []).append([channel["path"], channel["index"]])

    def hits(ratio):
        for (owner, frame, sign, a, b), channels in sorted(groups.items()):
            tick = project(a, ratio)
            if tick == project(b, ratio):
                yield dict(owner=owner, frame=frame, side=sign, inside=a, outside=b,
                           tick=tick, channels=channels)

    collisions = list(hits(target/native))
    alternate = None
    if collisions and valid_clock(2*fps, base) and not any(hits((2*fps/base)/native)):
        alternate = dict(receiver_fps=2*fps, receiver_fps_base=base)
    return dict(boundaries=len(groups), collisions=collisions,
                distinct_clock=alternate, target_rate=target)
