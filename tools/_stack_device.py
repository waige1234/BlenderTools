"""独立 D3D11 逐点复核，校准数据只用运动段内上一帧。"""

from hashlib import sha256
from math import cos, radians, sin
from time import perf_counter

if __package__:
    from .probe_atlas_stack import geometry, spec
    from ._surface_device import Sampler, ref, _projection, _intersect, _compare
else:
    from probe_atlas_stack import geometry, spec
    from _surface_device import Sampler, ref, _projection, _intersect, _compare


def _profile(row):
    bins = {}
    for estimate, actual in row["pairs"]:
        if abs(estimate-actual) <= .5:
            bins.setdefault(round(estimate*64), []).append(actual-estimate)
    return {k: sum(v)/len(v) for k, v in bins.items() if len(v) >= 4}


def _predict(q, table):
    key = round(float(q)*64)
    for k in (key, key-1, key+1):
        if k in table:
            return min(7., max(0., q+table[k]))
    return q


def _draw(np, device, item, levels, core, config, mask, previous):
    label, angle, cross, threshold = config
    side, shift = item["side"], item["offset"]
    target, panel, width = spec.TARGETS[label], spec.TILTS[label], spec.WIDTH[label]
    planes = (_projection(target, .76, side, shift/2), _projection(panel, .69, side, shift))
    layer = width, 4*shift/side
    ca, sa = cos(radians(angle)), sin(radians(angle))
    matrix = ((ca, -sa, -.65/128), (sa, ca, -.29/128))
    shape = side, side
    ao, light, normal, weight = [np.zeros(shape) for _ in range(4)]
    valid = np.ones(shape, bool)
    points = spec.POINTS["quad"]
    n = len(points)
    table = _profile(previous) if previous else {}
    pairs, errors = [], []
    for dx, dy in points:
        offset = dx-.5, dy-.5
        u, v, inside, both, quad, analytic, x, y = geometry(np, side, label, shift, dx, dy)
        i, j = [np.floor((a*u+b*v+c)*128).astype(int) % 128 for a, b, c in ref._ATLAS]
        labels = core[j, i]
        buf = np.concatenate([device.surface(level, side, ref._ATLAS, offset, planes,
                                             layer=layer, stack_masks=True) for level in levels],
                             axis=2).astype(float)
        raw, lit, isolated, alone, error, lod = ref._reference(np, buf, labels)
        frame = device.surface(levels[0], side, ref._ATLAS, offset, planes, [mask], matrix, threshold/100,
                               layer=layer, stack_masks=True)
        w = 1.-frame[..., 3]
        valid &= (w == 0) | (labels > 0)
        if (abs(frame[..., 0]-raw*w).max() > 2e-6 or abs(frame[..., 1]-lit*w).max() > 5e-6
                or not np.isin(w, [0., 1.]).all()):
            raise ValueError("着色回读异常")
        s, t = _intersect(x, y, panel, .69, side, shift)
        covered = (s >= 0) & (s < 1) & (t >= 0) & (t < 1)
        ax = np.minimum(1., abs(((ca*s-sa*t)*128-1.15+8) % 16-8))
        ay = np.minimum(1., abs(((sa*s+ca*t)*128-.79+8) % 16-8)) if cross else 1.
        gap = ax*ay-threshold/100
        sx, sy = abs(x-.5+4*shift/side), abs(y-.5)
        alpha = np.maximum(0., 1.-abs(((y-.5)/.62*16+8-1.5+2) % 4-2))
        expected = inside & (~covered | (gap <= 0)) & ~((sx < width) & (sy < .31) & (alpha > .45))
        near = np.minimum.reduce(np.broadcast_arrays(abs(sx-width), abs(sy-.31), abs(s), abs(t),
                                                    abs(s-1), abs(t-1), abs(u), abs(v), abs(u-1), abs(v-1)))
        if np.any((w != expected) & (abs(gap) > .01) & (abs(alpha-.45) > .01) & (near > 1e-5)):
            raise ValueError("独立射线与双遮罩不符")
        pairs.extend(np.stack([quad[inside], lod[inside]], axis=1).tolist())
        seen = w > 0
        prediction = np.array([_predict(q, table) for q in quad[seen]])
        errors.append((analytic[seen]-lod[seen], quad[seen]-lod[seen], prediction-lod[seen]))
        weight += w/n
        ao += (frame[..., 0]-isolated*w)*(255/n)
        light += (frame[..., 1]-alone*w)*(255/n)
        np.maximum(normal, error*w, out=normal)
    stats = {}
    for name, group in zip(("analytic", "quad", "history"), zip(*errors)):
        diff = np.concatenate(group)
        stats[name] = dict(n=len(diff), mae=float(abs(diff).mean()), peak=float(abs(diff).max()),
                           bias=float(diff.mean()))
    return (valid, ao, light, normal, weight), stats, pairs


def devices(source, receipt, profiles):
    import numpy as np
    files = {k+"_4"+ext for k in ("ao", "normal") for ext in (".png", ".profile.json")}
    if receipt["sources"] != {k: sha256((source/k).read_bytes()).hexdigest() for k in files}:
        raise ValueError("图集或归属变化")
    pixels, tags, core = ref.atlas._load(source, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    specs = {s[0]: s for s in spec.CASES}
    report = {}
    for driver in ("HARDWARE", "WARP"):
        groups = []
        with Sampler(driver) as device:
            start = perf_counter()
            if device.info != profiles[driver]["info"] or not profiles[driver]["released"]:
                raise ValueError("校准设备变化")
            for item in receipt["cases"]:
                config = specs[item["label"]]
                mask = np.zeros((128, 128, 4), np.float32)
                y, x = np.indices((128, 128))
                mask[..., 3] = (x % 16 != 0) & ((y % 16 != 0) if config[2] else True)
                mask[..., 0] = y % 4 == 1
                step = item["step"]
                if not step % 3:
                    previous = None
                data, stats, pairs = _draw(np, device, item, levels, core, config, mask, previous)
                groups.append(dict(_compare(np, item, {"rotated": data}, spec.MODES),
                                   lod=stats, warm=bool(step % 3)))
                if step % 3 != 2:
                    previous = profiles[driver]["frames"][item["name"]]
                    if previous != dict(device=driver, previous_frame=step+1, points=spec.POINTS[driver],
                                        method="HISTORY", pairs=pairs):
                        raise ValueError("历史读数与重新采集不符")
        if not device.closed or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备标识或释放异常")
        report[driver] = dict(info=device.info, seconds=perf_counter()-start, released=True, groups=groups)
    return report
