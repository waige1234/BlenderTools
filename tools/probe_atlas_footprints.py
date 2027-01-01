"""生成独立方向标定板。无需读取动画、图集或渲染结果。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .probe_atlas_filters import matrix, ref
else:
    from probe_atlas_filters import matrix, ref


def train(np, device):
    # 与最终序列不同的位置、梯度、角度和宽高比，四通道均记录层级。
    levels = [np.full((128 >> k, 128 >> k, 4), k, np.float32) for k in range(8)]
    profiles = {}
    for af in (2, 4, 8, 16):
        samples = []
        for angle in range(0, 180, 15):
            for aspect in (3, 4, 5, 6, 7):
                for i in range(16, 45):
                    q = i/8
                    gradient = matrix(4, angle, aspect, q, .311)
                    values = device.sample(levels, 4, gradient, f"AF{af}")
                    samples.append([angle, aspect, q, float(values[..., 0].mean())])
        profiles[str(af)] = dict(device=device.info["driver"], max_anisotropy=af, samples=samples)
    return dict(profiles=profiles, info=device.info)


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = {}
    for driver in ref._DEVICES:
        with ref.Sampler(driver) as device:
            result[driver] = train(np, device)
        if not device.closed or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备或释放状态异常")
        result[driver]["released"] = True
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, allow_nan=False)


if __name__ == "__main__":
    main()
