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


def _panel(matrix, tilt, side, shift):
    """在相机射线上解与绕 Y 轴旋转的前景平面的交点。目标的映射保持不变。"""
    c, k = cos(radians(tilt)), sin(radians(tilt))*side/128
    d = c+.5*k
    cam = 2*shift/side
    sy = c+cam*k
    rows = []
    for a, b, offset in matrix:
        center = (a+b)*.5+offset
        rows.append(((a-center*k)/d, b*sy/d, center+(a*(cam-.5)-.5*b*sy)/d))
    return tuple(rows), -k/d


def _measure(np, device, side, levels, core, cases=None, shift=0., tilts=None):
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
        tilt = tilts[label] if tilts else 0
        if tilt:
            matrix, warp = _panel(matrix, tilt, side, shift)
        else:
            matrix = tuple((a, b, c+a*2*shift/side) for a, b, c in matrix)
            warp = 0.
        inputs[label] = mask, matrix, threshold/100, warp
    # 横移相机。遮罩到相机的距离恰为目标的一半。
    atlas = tuple((a, b, c+a*shift/side) for a, b, c in ref._ATLAS)
    independent = {}
    if tilts:
        for label, angle, cross, threshold in specs:
            tilt = radians(tilts[label])
            independent[label] = (cos(tilt), sin(tilt)*side/128, cos(radians(angle)), sin(radians(angle)), cross)
    valid = np.ones(shape, bool)
    for j in range(n):
        for i in range(n):
            # 坐标既不落在模型网格，也不落在错位复核网格。
            offset = ((i+.31)/n-.5, (j+.63)/n-.5)
            x = (np.arange(side)+.5+offset[0])/side
            y = (np.arange(side)[:, None]+.5+offset[1])/side
            u, v = [np.floor((a*x+b*y+c)*128).astype(int) % 128 for a, b, c in atlas]
            labels = core[v, u]
            valid &= labels > 0
            buf = np.concatenate([device.sample(m, side, atlas, offset=offset)
                                  for m in levels], axis=2).astype(float)
            raw, lit, isolated, alone, angle, _ = ref._reference(np, buf, labels)
            for k, (ao, light, normal, weight) in total.items():
                mask, matrix, threshold, warp = inputs[k]
                frame = device.blend(levels[0], side, atlas, [mask], matrix, 1.,
                                     mask_mode="BASE", threshold=threshold, shade=True, offset=offset, mask_warp=warp)
                w = 1.-frame[..., 3]
                if (abs(frame[..., 0]-raw*w).max() > 2e-6 or abs(frame[..., 1]-lit*w).max() > 5e-6
                        or not np.isin(w, [0., 1.]).all()):
                    raise ValueError("着色或遮罩读回不一致")
                if tilts:
                    # 独立用射线交点与周期图案计算可见性。容许设备双线性过滤在阈值附近量化。
                    c, slope, ca, sa, cross = independent[k]
                    ray = x-.5
                    local = (ray+2*shift/side)/(c-ray*slope)
                    u, v = local+.5, (y-.5)*(1+local*slope)+.5
                    ax = np.minimum(1., abs(((ca*u-sa*v)*128-1.15+8) % 16-8))
                    ay = np.minimum(1., abs(((sa*u+ca*v)*128-.79+8) % 16-8)) if cross else 1.
                    if np.any((w != (ax*ay <= threshold)) & (abs(ax*ay-threshold) > .01)):
                        raise ValueError("设备遮罩与独立射线不符")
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
    if "step" in item:
        def crop(values):
            return [row for row in values if start <= row[0] < start+side-3 and start <= row[1] < start+side]

        item = dict(item, review=crop(item["review"]),
                    runs={k: dict(r, readings=crop(r["readings"])) for k, r in item["runs"].items()})
        valid = valid.copy()
        valid[:, -3:] = False
        active = valid & (weight > 0)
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
    predictions = []
    for samples in buffers+[item["review"]]:
        flags = np.zeros_like(valid)
        available = common.copy()
        for x, y, w, status, *_ in samples:
            p = y-start, x-start
            if status == "NO_REFERENCE":
                available[p] = False
            flags[p] = status == "FAIL"
        if "step" in item:
            predictions.append(flags)
        rows.append(dict(unknown=int((valid & ~available).sum()),
                         **ref._classify(np, actual, flags, available)))
    details = {}
    if "step" in item:
        # 保留独立错位分支。只比较同预算两次主查询，不把单方提示自动改判为通过。
        modes = tuple(item["runs"])
        confirmation = {}
        for budget in ("4", "12"):
            left, right = (predictions[modes.index(mode+budget)] for mode in ("STRATIFIED", "AREA"))
            confirmation[budget] = dict(
                both=ref._classify(np, actual, left & right, common),
                disputed=ref._classify(np, actual, left ^ right, common),
                either=ref._classify(np, actual, left | right, common))
        details["confirmation"] = confirmation
    if "tilt" in item:
        details["channels"] = _channels(np, item, common, ao, normal, start)
    return dict(**details, name=item["name"], core=int(valid.sum()), visible=int(active.sum()),
                ao=float(abs(ao[active]).max()), light=float(abs(light[active]).max()),
                normal=float(normal[active].max()), risks=rows)


def _channels(np, item, common, ao, normal, start):
    # 两组复核只分流已积分像素的报警。轮廓回退和未加密像素保留原判定。
    results = {}
    truth = dict(ao=abs(ao) > 8., normal=normal > 5.)
    truth["joint"] = truth["ao"] | truth["normal"]
    for mode, run in item["runs"].items():
        markers = {(x, y): channels for x, y, channels in run.get("confirmation", [])}
        priority = {(x, y): channels for x, y, channels in run.get("priority", [])}
        raw = {k: np.zeros_like(common) for k in ("ao", "normal")}
        supported = {k: np.zeros_like(common) for k in raw}
        selected = {k: np.zeros_like(common) for k in raw}
        for x, y, w, status, a, n in run["readings"]:
            if status != "FAIL":
                continue
            for k, flag in (("ao", a > 8+1e-9), ("normal", n > 5+1e-9)):
                if flag:
                    raw[k][y-start, x-start] = True
                    selected[k][y-start, x-start] = k in priority.get((x, y), raw)
                    supported[k][y-start, x-start] = k in markers.get((x, y), raw)
        results[mode] = {}
        for variant, predicted in (("raw", raw), ("supported", supported), ("priority", selected)):
            predicted["joint"] = predicted["ao"] | predicted["normal"]
            results[mode][variant] = {k: ref._classify(np, truth[k], predicted[k], common) for k in truth}
    return results


def devices(source, receipt, cases=None, steps=None, tilts=None, scope=None):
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
                for shift in dict.fromkeys(steps or [0.]):
                    valid, total = _measure(np, device, side, levels, core, cases, shift, tilts)
                    for item in receipt["cases"]:
                        if side != item["side"] or item.get("offset", 0.) != shift:
                            continue
                        key = item.get("label") or (item["name"].split("_", 1)[1] if cases else item["threshold"])
                        if cases or key:
                            selected = valid
                            if scope:
                                selected = np.zeros_like(valid)
                                for x, y in scope(side, key):
                                    selected[y+side//2-64, x+side//2-64] = True
                                selected &= valid
                            groups.append(_compare(np, item, selected, total[key]))
        expected = len(cases)*3*len(steps or [0.]) if cases else 9
        if not device.closed or len(groups) != expected or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备释放、路径或组数异常")
        reports[driver] = dict(info=device.info, seconds=perf_counter()-start, released=True, groups=groups)
    return reports
