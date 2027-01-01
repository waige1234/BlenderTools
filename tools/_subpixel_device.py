"""对齐 Blender 窄孔样例，在 D3D11 以独立 12×12 子位置复测 AO 与法线。"""

from hashlib import sha256
from math import cos, radians, sin
from time import perf_counter

if __package__:
    from . import probe_atlas_devices as ref
    from ._d3d_sampler import Sampler
else:
    import probe_atlas_devices as ref
    from _d3d_sampler import Sampler


def _measure(np, device, side, levels, core, cases=None):
    n = 12
    shape = (side, side)
    specs = cases or [(k, 0, False, k) for k in (24, 56, 88)]
    total = {k: [np.zeros(shape) for _ in range(4)] for k, *_ in specs}
    inputs = {}
    for label, angle, cross, threshold in specs:
        mask = np.zeros((128, 128, 4), np.float32)
        y, x = np.indices((128, 128))
        mask[..., 3] = (x % 16 != 0) & ((y % 16 != 0) if cross else True)
        a, b = cos(radians(angle)), sin(radians(angle))
        matrix = ((a, -b, -.65/128), (b, a, -.29/128 if cases else 0.))
        inputs[label] = mask, matrix, threshold/100
    valid = np.ones(shape, bool)
    for j in range(n):
        for i in range(n):
            # 坐标既不落在模型网格，也不落在错位复核网格。
            offset = ((i+.31)/n-.5, (j+.63)/n-.5)
            x = (np.arange(side)+.5+offset[0])/side
            y = (np.arange(side)[:, None]+.5+offset[1])/side
            u, v = [np.floor((a*x+b*y+c)*128).astype(int) % 128 for a, b, c in ref._ATLAS]
            labels = core[v, u]
            valid &= labels > 0
            buf = np.concatenate([device.sample(m, side, ref._ATLAS, offset=offset)
                                  for m in levels], axis=2).astype(float)
            raw, lit, isolated, alone, angle, _ = ref._reference(np, buf, labels)
            for k, (ao, light, normal, weight) in total.items():
                mask, matrix, threshold = inputs[k]
                frame = device.blend(levels[0], side, ref._ATLAS, [mask], matrix, 1.,
                                     mask_mode="BASE", threshold=threshold, shade=True, offset=offset)
                w = 1.-frame[..., 3]
                if (abs(frame[..., 0]-raw*w).max() > 2e-6 or abs(frame[..., 1]-lit*w).max() > 5e-6
                        or not np.isin(w, [0., 1.]).all()):
                    raise ValueError("着色或遮罩读回不一致")
                weight += w/n**2
                ao += (frame[..., 0]-isolated*w)*(255/n**2)
                light += (frame[..., 1]-alone*w)*(255/n**2)
                np.maximum(normal, angle*w, out=normal)
    return valid, total


def _compare(np, item, valid, readings):
    ao, light, normal, weight = readings
    active = valid & (weight > 0)
    actual = (abs(ao) > 8.) | (normal > 5.)
    side = item["side"]
    start = 64-side//2
    rows = []
    if isinstance(item["runs"], dict):
        buffers = [r["readings"] for r in item["runs"].values()]
    else:
        buffers = [run["readings"] for run in item["runs"]]+[item["uniform"]["readings"]]
    common = valid.copy()
    if isinstance(item["runs"], dict):
        # 第十九轮沿用原口径。跨方向比较使用所有方案都具备参照的共同范围。
        for values in buffers+[item["review"]]:
            for x, y, _, status, *_ in values:
                if status == "NO_REFERENCE":
                    common[y-start, x-start] = False
    for samples in buffers+[item["review"]]:
        flags = np.zeros_like(valid)
        available = common.copy()
        for x, y, w, status, *_ in samples:
            p = y-start, x-start
            if status == "NO_REFERENCE":
                available[p] = False
            flags[p] = status == "FAIL"
        rows.append(dict(unknown=int((valid & ~available).sum()),
                         **ref._classify(np, actual, flags, available)))
    return dict(name=item["name"], core=int(valid.sum()), visible=int(active.sum()),
                ao=float(abs(ao[active]).max()), light=float(abs(light[active]).max()),
                normal=float(normal[active].max()), risks=rows)


def devices(source, receipt, cases=None):
    import numpy as np
    files = {k+"_4"+ext for k in ("ao", "normal") for ext in (".png", ".profile.json")}
    if receipt["sources"] != {k: sha256((source/k).read_bytes()).hexdigest() for k in files}:
        raise ValueError("需要与 Blender 采样时相同的第十二轮图集和归属记录")
    pixels, tags, core = ref.atlas._load(source, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    reports = {}
    for driver in ("HARDWARE", "WARP"):
        groups = []
        with Sampler(driver) as device:
            start = perf_counter()
            for side in (64, 48, 32):
                valid, total = _measure(np, device, side, levels, core, cases)
                for item in receipt["cases"]:
                    if side == item["side"] and cases:
                        groups.append(_compare(np, item, valid, total[item["name"].split("_", 1)[1]]))
                    elif side == item["side"] and item["threshold"]:
                        groups.append(_compare(np, item, valid, total[item["threshold"]]))
        if not device.closed or len(groups) != (len(cases)*3 if cases else 9) or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备释放、路径或组数异常")
        reports[driver] = dict(info=device.info, seconds=perf_counter()-start, released=True, groups=groups)
    return reports
