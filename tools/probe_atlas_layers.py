"""用逐级常量 mip 链测实际过滤层级。屏幕位置顺序与显式点位绑定。"""

import argparse
import json
from pathlib import Path

if __package__:
    from . import review_atlas_layers as spec
    from ._surface_device import Sampler, _projection, ref
else:
    import review_atlas_layers as spec
    from _surface_device import Sampler, _projection, ref


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    levels = [np.full((128 >> k, 128 >> k, 4), k, np.float32) for k in range(8)]
    readings = {}
    for driver in ("HARDWARE", "WARP"):
        frames = {}
        with Sampler(driver) as device:
            for label, angle in spec.TARGETS.items():
                for side in (64, 48, 32):
                    for shift in sorted(set(spec.STEPS)):
                        planes = (_projection(angle, .76, side, shift/2),
                                  _projection(spec.TILTS[label], .69, side, shift))
                        rows = [device.surface(levels, side, ref._ATLAS, (x-.5, y-.5), planes)[..., 0]
                                for x, y in spec.POINTS[driver]]
                        data = np.stack(rows, axis=2)
                        if not np.isfinite(data).all() or data.min() < 0 or data.max() > 7 or data.min() == 0:
                            raise ValueError("设备层级回读异常")
                        frames[f"{side}_{label}_{shift}"] = dict(
                            origin=[64-side//2]*2, size=[side]*2, points=spec.POINTS[driver],
                            levels=data.ravel().tolist())
        if not device.closed or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备验证失败")
        readings[driver] = dict(frames=frames, info=device.info, released=True)
    with args.output.open("x", encoding="utf8") as f:
        json.dump(readings, f, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
