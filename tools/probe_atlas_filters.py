"""用独立导数板交叉检查设备标定。AF 只读实测，禁止将三线性权重模型外推。"""

import argparse
import json
from math import cos, log2, radians, sin
from pathlib import Path
import sys
from time import perf_counter

if __package__:
    from . import probe_atlas_devices as ref
    from .probe_atlas_stack import calibration
else:
    import probe_atlas_devices as ref
    from probe_atlas_stack import calibration


def matrix(side, angle, aspect, q, origin):
    c, s = cos(radians(angle)), sin(radians(angle))
    a = 2**q*side/128
    return ((a*c, -a*s/aspect, origin), (a*s, a*c/aspect, -origin))


def _fixed(np, levels, uv, lod, taps):
    values = np.zeros(lod.shape+(16,))
    for index in np.ndindex(lod.shape):
        for level, x, y, weight, _ in taps(uv[index], (128, 128), float(lod[index]), "REPEAT"):
            values[index] += levels[level][y, x]*weight
    return values


def audit(np, device, source, predict, taps):
    start = perf_counter()
    pixels, tags, core = ref.atlas._load(source, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    joined = [np.concatenate(layer, axis=2) for layer in zip(*levels)]
    ramp = [np.full((128 >> k, 128 >> k, 4), k, np.float32) for k in range(8)]
    driver = device.info["driver"]
    baseline = predict(driver, calibration(np, device, ramp))
    side = 24
    y, x = (np.indices((side, side))+.5)/side
    records = []
    for aspect in (4, 8):
        for angle in (0, 15, 45, 75, 90):
            reference = {}
            for af in (1, 2, 4, 8, 16):
                mode = "TRILINEAR" if af == 1 else f"AF{af}"
                for q in (3.25, 4.5625, 5.90625):
                    # 同一方向另画 2×2 标定板，留出不同位置和尺寸的复核板。
                    training = device.sample(ramp, 2, matrix(2, angle, aspect, q, 0.), mode)[..., 0]
                    params = matrix(side, angle, aspect, q, .173)
                    uv = np.stack([(a*x+b*y+c) % 1. for a, b, c in params], axis=-1)
                    label = core[(uv[..., 1]*128).astype(int), (uv[..., 0]*128).astype(int)]
                    measured = np.concatenate([device.sample(level, side, params, mode)
                                               for level in levels], axis=2).astype(float)
                    ao, light, iso, alone, normal, lod = ref._reference(np, measured, label)
                    scope = label > 0
                    estimate, supported = baseline.predict(q, 7)
                    if not supported or not scope.any():
                        raise ValueError("缺少标定或核心位置")
                    row = dict(angle=angle, aspect=aspect, mode=mode, major_lod=q, core=int(scope.sum()),
                               transfer_mae=float(abs(lod-estimate).mean()),
                               matched_mae=float(abs(lod-float(training.mean())).mean()),
                               analytic_mae=float(abs(lod-(q-log2(min(af, aspect)))).mean()),
                               ao=float(abs(ao-iso)[scope].max()*255), normal=float(normal[scope].max()),
                               light=float(abs(light-alone)[scope].max()*255))
                    # 保持位置不变，只切换实际过滤方式。对比错误沿用三线性风险的代价。
                    failures = (abs(ao-iso)*255 > 8) | (normal > 5)
                    if af == 1:
                        reference[q] = failures
                    row["reuse_joint"] = ref._classify(np, failures, reference[q], scope)
                    if af == 1:
                        # 固定实测层级，单独考察插值权重，避免把层级误差归给纹素。
                        model = _fixed(np, joined, uv, lod, taps)
                        a, _, b, _, n, _ = ref._reference(np, model, label)
                        row.update(fixed_normal_mae=float(abs(n-normal)[scope].mean()),
                                   fixed_ao_mae=float(abs(abs(a-b)-abs(ao-iso))[scope].mean()*255),
                                   fixed_joint=ref._classify(np, (abs(ao-iso)*255 > 8) | (normal > 5),
                                                             (abs(a-b)*255 > 8) | (n > 5), scope))
                    records.append(row)
    # 单个档位偏差超过 1/32 层即提示复标。AF 无论有效层级如何，都需要另验采样核。
    transfer = []
    for mode, angle, aspect in sorted({(r["mode"], r["angle"], r["aspect"]) for r in records}):
        rows = [r for r in records if (r["mode"], r["angle"], r["aspect"]) == (mode, angle, aspect)]
        peak = max(r["transfer_mae"] for r in rows)
        status = ("FILTER_MISMATCH" if mode != "TRILINEAR" else
                  "RECALIBRATE" if peak > 1/32 else "WITHIN_PROBE")
        transfer.append(dict(mode=mode, angle=angle, aspect=aspect, peak_mae=peak, status=status))
    return dict(info=device.info, records=records, transfer=transfer, seconds=perf_counter()-start)


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("maps", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from BlenderTools._atlas_address import _fixed_taps
    from BlenderTools._atlas_receiver import Calibration
    out = {}
    for name in ("HARDWARE", "WARP"):
        with ref.Sampler(name) as device:
            out[name] = audit(np, device, args.maps, Calibration, _fixed_taps)
        if not device.closed or device.info["software"] != (name == "WARP"):
            raise ValueError("设备标识或释放异常")
        out[name]["released"] = True
    print(json.dumps(out, allow_nan=False))


if __name__ == "__main__":
    main()
