"""只输出运动段的前两帧观测。每次预测只取紧邻的上一帧。"""

import argparse
import json
from math import cos, radians, sin
from pathlib import Path

if __package__:
    from . import review_atlas_stack as spec
    from ._surface_device import Sampler, _projection, _intersect, ref
else:
    import review_atlas_stack as spec
    from _surface_device import Sampler, _projection, _intersect, ref


def geometry(np, side, label, shift, dx, dy):
    angle = spec.TARGETS[label]
    x, y = (np.arange(side)+dx)/side, (np.arange(side)[:, None]+dy)/side
    u, v = _intersect(x, y, angle, .76, side, shift/2)
    inside = (u >= 0) & (u < 1) & (v >= 0) & (v < 1)
    s = ((x-.5)*.78+shift/side-.21)/.25+.5
    t = (y-.5)*.78/.25+.5
    front = (s >= 0) & (s < 1) & (t >= 0) & (t < 1)
    # 分别求导，重叠区仅保留前片。避免对不连续的两个 UV 岛直接作差。
    cols = [(a*u+b*v+c)*128 for a, b, c in ref._ATLAS]
    width = []
    for axis in (0, 1):
        diffs = [np.repeat(np.diff(z, axis=axis).take(range(0, side, 2), axis=axis), 2, axis)
                 for z in cols]
        width.append(np.hypot(*diffs))
    quad = np.log2(np.where(front, 128*4.625*.78/(side*.25), np.maximum(*width)))
    c, slope = cos(radians(angle)), sin(radians(angle))*side/128
    du = (c+shift/side*slope)/(c-(x-.5)*slope)**2
    a, b, d = du*4.625, (y-.5)*slope*du*.875, (1+(u-.5)*.76*slope)*.875
    major = (np.hypot(a+d, b)+np.hypot(a-d, b))/2
    analytic = np.where(front, quad, np.log2(major*128/(.76*side)))
    return (np.where(front, s, u), np.where(front, t, v), inside | front, front & inside,
            quad, analytic, x, y)


def frame(np, device, levels, side, label, shift, points):
    planes = (_projection(spec.TARGETS[label], .76, side, shift/2),
              _projection(spec.TILTS[label], .69, side, shift))
    layer = spec.WIDTH[label], 4*shift/side
    pairs = []
    for dx, dy in points:
        buf = device.surface(levels, side, ref._ATLAS, (dx-.5, dy-.5), planes,
                             layer=layer, stack_masks=True)
        _, _, inside, _, quad, *_ = geometry(np, side, label, shift, dx, dy)
        pairs.extend(np.stack([quad[inside], buf[..., 0][inside]], axis=1).tolist())
    return pairs


def calibration(np, device, levels):
    # 与场景无关的恒定导数。纵轴短于横轴，使用斜向 UV 和 2×2 片元组。
    c, s = cos(radians(15)), sin(radians(15))
    pairs = []
    for i in range(449):
        q = i/64
        a = 2**q*2/128
        matrix = ((a*c, -a*s/4, 0.), (a*s, a*c/4, 0.))
        values = device.sample(levels, 2, matrix)[..., 0]
        pairs.extend([q, float(v)] for v in values.flat)
    return dict(device=device.info["driver"], pairs=pairs)


def shift_at(label, i):
    return spec.STEPS[i]+(3. if label == "forward" and i % 3 else 0.)


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--guarded", action="store_true", help="独立标定并加入同机跳切")
    args = parser.parse_args()
    levels = [np.full((128 >> k, 128 >> k, 4), k, np.float32) for k in range(8)]
    readings = {}
    for driver in ("HARDWARE", "WARP"):
        frames = {}
        with Sampler(driver) as device:
            if args.guarded:
                baseline = calibration(np, device, levels)
            for label, *_ in spec.CASES:
                for side in (64, 48, 32):
                    for i in (0, 1, 3, 4):
                        points = spec.POINTS[driver]
                        shift = shift_at(label, i) if args.guarded else spec.STEPS[i]
                        pairs = frame(np, device, levels, side, label, shift, points)
                        frames[f"{side}_{label}_{i}"] = dict(method="HISTORY", previous_frame=i+1,
                                                             device=driver, points=points, pairs=pairs)
        if not device.closed or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备验证失败")
        readings[driver] = dict(frames=frames, info=device.info, released=True)
        if args.guarded:
            readings[driver]["baseline"] = baseline
    with args.output.open("x", encoding="utf8") as f:
        json.dump(readings, f, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
