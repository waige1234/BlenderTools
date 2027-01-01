"""用多通道脉冲板读回有效纹素贡献。输入不含待验收图集或任何风险标签。"""

import argparse
import gzip
import json
from math import cos, radians, sin
from pathlib import Path
from time import perf_counter

if __package__:
    from .probe_atlas_footprints import ref
else:
    from probe_atlas_footprints import ref


SIDE = 20
ORIGIN = 64-SIDE//2
MODES = (2, 4, 8, 16)


def shots():
    # 前七帧沿用变焦反转，后七帧倾斜，长轴转向纵向。
    for tilt in (False, True):
        for i, (lens, angle, ratio, pitch) in enumerate(zip(
                (37., 41.75, 43.25, 39.25, 34.5, 33.25, 36.75),
                (107, 84, 54, 38, 11, -17, -33), (4.78, 5.32, 5.67, 6.12, 6.44, 5.18, 4.18),
                (-34, -41, -48, -46, -37, -31, -43), strict=True)):
            yield dict(lens=lens, x=(-1)**i*.018, angle=angle, ratio=ratio, pitch=pitch if tilt else 0)


def geometry(np, item):
    c, s = cos(radians(item["pitch"])), sin(radians(item["pitch"]))
    k = SIDE*36/(128*item["lens"])
    # 在当前窗口左下角把透视分母归一为 1。相机距平面中心 6.4。
    d = c+.5*k*s
    warp = -k*s/d
    u = 3.2*k/d
    v = .5*k*(6.4*c+item["x"]*s)/d
    plane = ((u+.5*warp, 0., .5+.5*item["x"]/d-.5*u), (.5*warp, v, .5-.5*v))
    a, b = (4.2/item["ratio"], 4.2) if item["pitch"] else (4.2, 4.2/item["ratio"])
    co, si = cos(radians(item["angle"])), sin(radians(item["angle"]))
    matrix = ((a*co, -b*si, .271), (a*si, b*co, -.193))
    y, x = (np.indices((SIDE, SIDE))+.5)/SIDE
    base = np.stack([(h*x+j*y+t)/(1+warp*x) for h, j, t in plane], axis=-1)
    if base.min() <= 0 or base.max() >= 1:
        raise ValueError("目标未覆盖窗口")
    m = np.array(matrix)
    uv = base@m[:, :2].T+m[:, 2]
    return matrix, [(plane, warp)]*2, uv


def patterns(np, period):
    # 两个层级奇偶桶，实测层号由独立的矩图恢复。每次 RGBA 覆盖四个位置。
    ids, moments = [], []
    for k in range(8):
        n = 128 >> k
        y, x = np.indices((n, n))
        ids.append((y % period)*period+x % period+(k % 2)*period**2)
        m = np.zeros((n, n, 4), np.float32)
        m[..., (k % 2)*2:(k % 2)*2+2] = (1., k)
        moments.append(m)
    return ids, moments


def measure(np, draw, uv, noise, period):
    ids, moments = patterns(np, period)
    m = draw(moments).reshape(-1, 2, 2).astype(float)
    layers = np.rint(m[..., 1]/np.where(m[..., 0] > 0, m[..., 0], 1.)).astype(int)
    centers = uv.reshape(-1, 2)
    taps = [[] for _ in centers]
    totals = np.zeros_like(m[..., 0])
    prediction = np.zeros((len(taps), 4))
    for first in range(0, 2*period**2, 4):
        lanes = np.arange(first, first+4)
        buf = draw([(a[..., None] == lanes).astype(np.float32) for a in ids]).reshape(-1, 4)
        rows, channels = np.nonzero(buf > 0.)
        codes = first+channels
        parity = codes//period**2
        levels = layers[rows, parity]
        if np.any(levels % 2 != parity) or levels.max(initial=0) > 7:
            raise ValueError("层号奇偶冲突")
        pos = np.stack((codes % period, codes//period % period), axis=1)
        sizes = (128 >> levels)[:, None]
        target = centers[rows]*sizes-.5
        ij = (pos+period*np.rint((target-pos)/period).astype(int)) % sizes
        weights = buf[rows, channels].astype(float)
        np.add.at(totals, (rows, parity), weights)
        for r, level, (x, y), w in zip(rows.tolist(), levels.tolist(), ij.tolist(), weights.tolist(), strict=True):
            taps[r].append([level, x, y, w])
            prediction[r] += noise[level][y, x]*w
    error = float(abs(prediction-draw(noise).reshape(-1, 4)).max())
    if (abs(totals-m[..., 0]).max() > 2e-5 or abs(totals.sum(1)-1).max() > 2e-5
            or abs(totals*layers-m[..., 1]).max() > 2e-5 or error > 2e-5):
        raise ValueError(f"脉冲位置混叠或验证图重建不符 {error}")
    return taps, error


def probe(np, dev, item, af):
    matrix, planes, uv = geometry(np, item)
    start = perf_counter()

    def draw(levels):
        return dev.surface(levels, SIDE, matrix, (0., 0.), planes, mode=f"AF{af}")

    rng = np.random.default_rng(719)
    noise = [rng.random((128 >> k, 128 >> k, 4), dtype=np.float32) for k in range(8)]
    period = 16
    try:
        taps, error = measure(np, draw, uv, noise, period)
    except ValueError:
        period = 32
        taps, error = measure(np, draw, uv, noise, period)
    gradient = dev.surface(noise, SIDE, matrix, (0., 0.), planes, gradient=True)
    values = np.concatenate((uv, gradient), axis=2).reshape(-1, 6)
    samples = [[ORIGIN+i % SIDE, ORIGIN+i//SIDE, v, t]
               for i, (v, t) in enumerate(zip(values.tolist(), taps, strict=True))]
    response = dict(device=dev.info["driver"], max_anisotropy=af, image_size=[128, 128],
                    extension="REPEAT", samples=samples)
    return dict(response=response, period=period, error=error, seconds=perf_counter()-start)


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = {}
    for driver in ref._DEVICES:
        with ref.Sampler(driver) as dev:
            frames = [{str(af): probe(np, dev, item, af) for af in MODES} for item in shots()]
        if not dev.closed or dev.info["software"] != (driver == "WARP"):
            raise ValueError("设备或释放异常")
        result[driver] = dict(info=dev.info, frames=frames, released=True)
    with gzip.open(args.output, "xt", encoding="utf8", compresslevel=2) as out:
        json.dump(result, out, allow_nan=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
