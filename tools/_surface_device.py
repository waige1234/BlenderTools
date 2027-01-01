"""按接收端子点重放双平面着色，与独立射线和工具库逐通道对照。"""

from hashlib import sha256
from math import cos, radians, sin
from time import perf_counter

if __package__:
    from ._subpixel_device import _panel, ref, Sampler
    from .review_atlas_surface import CASES, TILTS, TARGETS, POINTS, MODES
else:
    from _subpixel_device import _panel, ref, Sampler
    from review_atlas_surface import CASES, TILTS, TARGETS, POINTS, MODES


def _projection(angle, scale, side, shift):
    a = 1./scale
    c = .5-.5*a
    return _panel(((a, 0., c), (0., a, c)), angle, side, shift)


def _intersect(x, y, angle, scale, side, shift):
    c, slope = cos(radians(angle)), sin(radians(angle))*side/128
    u = (x-.5+2*shift/side)/(c-(x-.5)*slope)
    v = (y-.5)*(1+u*slope)
    return u/scale+.5, v/scale+.5


def _levels(np, angle, side, x, y, shift, actual, included, gradient):
    # 从独立射线公式求连续 Jacobian，再对同一组射线做相邻差分。
    c, slope = cos(radians(angle)), sin(radians(angle))*side/128
    denominator = c-(x-.5)*slope
    du = (c+shift/side*slope)/(denominator**2)
    u, v = _intersect(x, y, angle, .76, side, shift/2)
    a = du*4.625
    b = (y-.5)*slope*du*.875
    d = (1+(u-.5)*.76*slope)*.875
    major = (np.hypot(a+d, b)+np.hypot(a-d, b))/2
    analytic = np.log2(major*128/(.76*side))
    cols = [(i*u+j*v+k)*128 for i, j, k in ref._ATLAS]
    widths, delta = [], []
    for axis in (0, 1):
        pair = [np.repeat(np.diff(z, axis=axis).take(range(0, side, 2), axis=axis), 2, axis)
                for z in cols]
        widths.append(np.hypot(*pair))
        for i, col in enumerate(pair):
            delta.append(abs(col-gradient[..., 2*(1-axis)+i]*128))
    quad = np.log2(np.maximum(*widths))
    dx, dy = [np.hypot(gradient[..., k], gradient[..., k+1])*128 for k in (0, 2)]
    shader = np.log2(np.maximum(dx, dy))
    return [(analytic-actual)[included], (quad-actual)[included], (shader-actual)[included],
            np.maximum.reduce(delta)[included]]


def _draw(np, device, item, levels, core, spec, mask, points, profile=None):
    label, angle, cross, threshold = spec
    side, shift = item["side"], item["offset"]
    shape = (side, side)
    ao, light, normal, weight = [np.zeros(shape) for _ in range(4)]
    valid = np.ones(shape, bool)
    if profile:
        target, panel, width, observed = profile
        errors = []
    else:
        target, panel = TARGETS[label], TILTS[label]
        width = 0.
    planes = (_projection(target, .76, side, shift/2), _projection(panel, .69, side, shift))
    ca, sa = cos(radians(angle)), sin(radians(angle))
    matrix = ((ca, -sa, -.65/128), (sa, ca, -.29/128))
    n = len(points)
    for k, (dx, dy) in enumerate(points):
        offset = dx-.5, dy-.5
        x, y = (np.arange(side)+dx)/side, (np.arange(side)[:, None]+dy)/side
        u, v = _intersect(x, y, target, .76, side, shift/2)
        inside = (u >= 0) & (u < 1) & (v >= 0) & (v < 1)
        i, j = [np.floor((a*u+b*v+c)*128).astype(int) % 128 for a, b, c in ref._ATLAS]
        labels = core[j, i]
        buf = np.concatenate([device.surface(level, side, ref._ATLAS, offset, planes)
                              for level in levels], axis=2).astype(float)
        raw, lit, isolated, alone, error, lod = ref._reference(np, buf, labels)
        frame = device.surface(levels[0], side, ref._ATLAS, offset, planes, [mask], matrix, threshold/100,
                               layer=(width, 4*shift/side))
        w = 1.-frame[..., 3]
        valid &= (w == 0) | (labels > 0)
        if (abs(frame[..., 0]-raw*w).max() > 2e-6 or abs(frame[..., 1]-lit*w).max() > 5e-6
                or not np.isin(w, [0., .625, 1.] if profile else [0., 1.]).all()):
            raise ValueError("着色读回异常")
        s, t = _intersect(x, y, panel, .69, side, shift)
        covered = (s >= 0) & (s < 1) & (t >= 0) & (t < 1)
        ax = np.minimum(1., abs(((ca*s-sa*t)*128-1.15+8) % 16-8))
        ay = np.minimum(1., abs(((sa*s+ca*t)*128-.79+8) % 16-8)) if cross else 1.
        gap = ax*ay-threshold/100
        near = np.minimum.reduce([np.minimum(abs(z), abs(z-1)) for z in np.broadcast_arrays(u, v, s, t)])
        expected = inside & (~covered | (gap <= 0))
        if profile:
            expected &= ~((u >= .625) & (v >= .5))
            sx, sy = abs(x-.5+4*shift/side), abs(y-.5)
            expected = expected*np.where((sx < width) & (sy < .31), .625, 1.)
            near = np.minimum.reduce(np.broadcast_arrays(near, abs(sx-width), abs(sy-.31),
                                                        abs(u-.625), abs(v-.5)))
            if abs(lod-observed[..., k]).max() > 1e-5:
                raise ValueError("设备实际过滤层级未复现")
            gradient = device.surface(levels[0], side, ref._ATLAS, offset, planes, gradient=True)
            errors.append(_levels(np, target, side, x, y, shift, lod, w > 0, gradient.astype(float)))
        if np.any((w != expected) & (abs(gap) > .01) & (near > 1e-5)):
            raise ValueError("独立射线与裁切不符")
        weight += w/n
        ao += (frame[..., 0]-isolated*w)*(255/n)
        light += (frame[..., 1]-alone*w)*(255/n)
        np.maximum(normal, error*(w > 0), out=normal)
    if profile:
        stats = {}
        for name, group in zip(("analytic", "quad", "shader", "gradient_texels"), zip(*errors)):
            diff = np.concatenate(group)
            stats[name] = dict(n=len(diff), mae=float(abs(diff).mean()), peak=float(abs(diff).max()),
                               bias=float(diff.mean()))
        return (valid, ao, light, normal, weight), stats
    return valid, ao, light, normal, weight


def _compare(np, item, readings, modes=MODES):
    side = item["side"]
    start = 64-side//2
    predictions = {mode: item["runs"][mode]["readings"] for mode in modes}
    predictions.update(item["receiver"]["receivers"])
    valid = np.ones((side, side), bool)
    for known, *_ in readings.values():
        valid &= known
    available = valid.copy()
    models = {}
    for name, rows in predictions.items():
        a, n, values = [np.zeros_like(valid, float) for _ in range(3)]
        for x, y, w, status, ao, normal in rows:
            p = y-start, x-start
            values[p] = w
            if status == "NO_REFERENCE":
                available[p] = False
            else:
                a[p], n[p] = ao, normal
        failed_ao, failed_normal = a > 8+1e-9, n > 5+1e-9
        models[name] = (failed_ao, failed_normal, values)
        receiver = item["receiver"]
        if name in receiver.get("critical", {}):
            data = receiver["data"]
            factor = 1.-data["receivers"][name].get("applied_margin", data["receiver_margin"])
            flagged = np.zeros_like(valid)
            for x, y in receiver["critical"][name]:
                flagged[y-start, x-start] = True
            models[name+"_review"] = (failed_ao | (flagged & (a >= 8*factor)),
                                      failed_normal | (flagged & (n >= 5*factor)), values)
    out = {}
    for name, (_, ao, light, normal, weight) in readings.items():
        actual = abs(ao) > 8., normal > 5.
        entries = {}
        for mode, (a, n, w) in models.items():
            entries[mode] = dict(ao=ref._classify(np, actual[0], a, available),
                                 normal=ref._classify(np, actual[1], n, available),
                                 joint=ref._classify(np, actual[0] | actual[1], a | n, available),
                                 weight_mae=float(abs(w-weight).mean()))
        out[name] = dict(ao=float(abs(ao[available]).max()), light=float(abs(light[available]).max()),
                         normal=float(normal[available].max()), models=entries)
    return dict(name=item["name"], positions=side**2, common=int(available.sum()),
                unknown_device=int((~valid).sum()), unknown_model=int((valid & ~available).sum()), results=out)


def devices(source, receipt, layers=None, profiles=None):
    import numpy as np
    files = {k+"_4"+ext for k in ("ao", "normal") for ext in (".png", ".profile.json")}
    if receipt["sources"] != {k: sha256((source/k).read_bytes()).hexdigest() for k in files}:
        raise ValueError("需要与 Blender 一致的图集与归属记录")
    pixels, tags, core = ref.atlas._load(source, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    specs = {s[0]: s for s in (layers.CASES if layers else CASES)}
    report = {}
    for driver in ("HARDWARE", "WARP"):
        groups = []
        with Sampler(driver) as device:
            start = perf_counter()
            for item in receipt["cases"]:
                spec = specs[item["label"]]
                mask = np.zeros((128, 128, 4), np.float32)
                y, x = np.indices((128, 128))
                mask[..., 3] = (x % 16 != 0) & ((y % 16 != 0) if spec[2] else True)
                if layers:
                    side, label = item["side"], item["label"]
                    key = f"{side}_{label}_{item['offset']}"
                    frame = profiles[driver]["frames"][key]
                    points = layers.POINTS[driver]
                    if (profiles[driver]["info"] != device.info or frame["points"] != points
                            or frame["size"] != [side]*2 or frame["origin"] != [64-side//2]*2):
                        raise ValueError("设备或子点不匹配")
                    observed = np.array(frame["levels"]).reshape(side, side, len(points))
                    data, stats = _draw(np, device, item, levels, core, spec, mask, points,
                                        (layers.TARGETS[label], layers.TILTS[label], layers.WIDTH[label], observed))
                    groups.append(dict(_compare(np, item, {"rotated": data}, layers.MODES), lod=stats))
                    continue
                readings = {key: _draw(np, device, item, levels, core, spec, mask, points)
                            for key, points in POINTS.items()}
                groups.append(_compare(np, item, readings))
        if not device.closed or device.info["software"] != (driver == "WARP"):
            raise ValueError("设备标识或释放异常")
        report[driver] = dict(info=device.info, seconds=perf_counter()-start, released=True, groups=groups)
    return report
