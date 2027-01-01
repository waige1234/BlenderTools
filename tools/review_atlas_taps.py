"""同屏比较解析足迹、仅临界位置复核及整窗实测响应。"""

import argparse
import gzip
from hashlib import sha256
import json
from math import atan2, degrees
from pathlib import Path
from time import perf_counter

if __package__:
    from .probe_atlas_taps import MODES, ORIGIN, SIDE, geometry, ref, shots
    from .review_atlas_motion import _png, require
else:
    from probe_atlas_taps import MODES, ORIGIN, SIDE, geometry, ref, shots
    from review_atlas_motion import _png, require


def direction(dx, dy):
    a, c = dx
    b, d = dy
    return degrees(atan2(2*(a*c+b*d), a*a+b*b-c*c-d*d))/2 % 180


def gap(a, b):
    return abs((a-b+90) % 180-90)


def draw(np, dev, levels, core, item, key, packet):
    matrix, planes, uv = geometry(np, item)
    mode = "AF"+key

    def sample(chain, **options):
        return dev.surface(chain, SIDE, matrix, (0., 0.), planes, mode=mode, **options)

    buf = np.concatenate([sample(m) for m in levels], axis=2).astype(float)
    x, y = np.moveaxis((uv % 1*128).astype(int), -1, 0)
    labels = core[y, x]
    raw, light, own, alone, angle, lod = ref._reference(np, buf, labels)
    frame = sample(levels[0], mask=levels[0], mask_matrix=matrix, opacity=(0., 0.))
    require(abs(frame[..., 0]-raw).max() < 1e-5 and abs(frame[..., 1]-light).max() < 1e-5, "着色异常")
    grad = sample(levels[0], gradient=True)
    slopes = np.concatenate((uv, grad), axis=2).reshape(-1, 6)
    response = packet["response"]
    require(response["device"] == dev.info["driver"] and response["max_anisotropy"] == int(key)
            and len(response["samples"]) == SIDE**2 and packet["error"] <= 2e-5, "响应不符")
    counts, squared, maximum = [], [], []
    for i, (px, py, coords, taps) in enumerate(response["samples"]):
        require((px, py) == (ORIGIN+i % SIDE, ORIGIN+i//SIDE)
                and np.max(abs(slopes[i]-coords)) < 1e-6, "响应位置异常")
        counts.append(len(taps))
        squared.append(1/sum(t[3]**2 for t in taps))
        maximum.append(max(t[3] for t in taps))
    stats = dict(count=float(np.mean(counts)), peak=max(counts), effective=float(np.mean(squared)),
                 max_weight=float(np.mean(maximum)), reconstruction=packet["error"], seconds=packet["seconds"])
    return labels > 0, abs(raw-own)*255, angle, light*255, abs(light-alone)*255, lod, grad, stats


def values(np, rows):
    known = np.zeros((SIDE, SIDE), bool)
    ao, normal, light, lod = np.zeros((4, SIDE, SIDE))
    require(len({(x, y) for x, y, *_ in rows}) == len(rows) == SIDE**2, "窗口异常")
    lamp = np.array((.25, .6, 1.))
    lamp /= np.linalg.norm(lamp)
    for x, y, status, a, n, color in rows:
        p = y-ORIGIN, x-ORIGIN
        require(min(p) >= 0 and max(p) < SIDE, "越界")
        if status == "NO_REFERENCE":
            continue
        require(0 <= a <= 255 and 0 <= n <= 180 and status == ("FAIL" if a > 8+1e-9 or n > 5+1e-9 else "PASS"),
                "风险与读数不符")
        known[p] = True
        ao[p], normal[p] = a, n
        vector = np.array(color[1:4])-127.5
        light[p] = color[0]*max(0., float(vector@lamp)/np.linalg.norm(vector))
        lod[p] = color[-1]
    return known, ao, normal, light, lod


def compare(np, item, key, driver, dev, levels, core, packet, previous):
    raw, ao, angle, light, bleed, lod, grad, stats = draw(np, dev, levels, core, item, key, packet)
    runs = item["runs"][key]
    info = {k: v["data"]["receivers"][driver] for k, v in runs.items()}
    rows = {k: v["rows"][driver] for k, v in runs.items()}
    require(info["corrected"]["measured"] == SIDE**2 and info["corrected"]["derivatives"] == "QUAD",
            "实测窗口不符")
    if "sparse" in runs:
        requested = set(map(tuple, info["baseline"]["response_requests"]))
        selected = 0
        for before, revised, measured in zip(rows["baseline"], rows["sparse"], rows["corrected"], strict=True):
            use = tuple(before[:2]) in requested
            require(revised == (measured if use else before), "非目标值变化或复核不符")
            selected += use
        require(selected == info["sparse"].get("measured", 0), "复核数量不符")
        stats["selected"] = selected
    models = {k: values(np, v) for k, v in rows.items()}
    scope = raw.copy()
    for support, *_ in models.values():
        scope &= support
    require(scope.any(), "无共同参考")
    stats.update(frame=item["frame"], common=int(scope.sum()), excluded=int((~scope).sum()),
                 ao_peak=float(ao[scope].max()), normal_peak=float(angle[scope].max()),
                 light_peak=float(bleed[scope].max()), models={})
    truth = (ao > 8) | (angle > 5)
    for name, (_, a, n, predicted, applied) in models.items():
        risk = (a > 8+1e-9) | (n > 5+1e-9)
        errors = predicted-light
        result = dict(lod_mae=float(abs(lod-applied)[scope].mean()), seconds=runs[name]["seconds"],
                      ao_mae=float(abs(ao-a)[scope].mean()), normal_mae=float(abs(angle-n)[scope].mean()),
                      light_mae=float(abs(errors)[scope].mean()), ao=ref._classify(np, ao > 8, a > 8+1e-9, scope),
                      normal=ref._classify(np, angle > 5, n > 5+1e-9, scope),
                      joint=ref._classify(np, truth, risk, scope))
        if name in previous:
            before, ref_light, old, ref_risk, prior = previous[name]
            pair = scope & prior
            delta = abs(errors-before)[pair]
            result.update(delta=float(delta.mean()), spikes=int((delta >= 16).sum()),
                          device_delta=float(abs(light-ref_light)[pair].mean()), paired=int(pair.sum()),
                          switches=int((((old != risk) != (truth != ref_risk)) & pair).sum()))
        previous[name] = errors, light, risk, truth, scope
        stats["models"][name] = result
    analytic, quad, axes, spread = [], [], [], []
    for initial, corrected in zip(info["baseline"]["local_axes"], info["corrected"]["local_axes"], strict=True):
        require(initial["pixel"] == corrected["pixel"], "探针不匹配")
        x, y = corrected["pixel"]
        gradient = grad[y-ORIGIN, x-ORIGIN].astype(float)
        axis = direction(gradient[:2], gradient[2:])
        axes.append(axis)
        quad.append(gap(axis, corrected["axis_degrees"]))
        analytic.append(gap(axis, initial["axis_degrees"]))
        observed = corrected["distribution"]["axis_degrees"]
        if observed is not None:
            spread.append(gap(axis, observed))
    require(len(axes) == 9 and max(quad) < .02, "局部轴方向异常")
    stats.update(quad_peak=max(quad), analytic_peak=max(analytic), response_gap=float(np.mean(spread)),
                 turn=max(gap(x, y) for x in axes for y in axes))
    return stats


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("maps", type=Path)
    parser.add_argument("training", type=Path)
    parser.add_argument("taps", type=Path)
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    require(receipt["restored"] and len(receipt["cases"]) == 14 and receipt["device"] == "CPU"
            and receipt["samples"] == 128, "恢复或环境异常")
    sources = [args.training, args.taps]+[args.maps/(k+"_4"+ext)
                                         for k in ("ao", "normal") for ext in (".png", ".profile.json")]
    require({p.name: sha256(p.read_bytes()).hexdigest() for p in sources} == receipt["sources"], "输入已变")
    tables = json.loads(args.training.read_bytes())
    with gzip.open(args.taps, "rt", encoding="utf8") as stream:
        responses = json.load(stream)
    images = []
    for i, (item, target) in enumerate(zip(receipt["cases"], shots(), strict=True), 1):
        require(item["frame"] == i and item["restored"] and all(item[k] == v for k, v in target.items()),
                "轨迹或帧不符")
        rgb = _png(args.folder/f"taps_{i:02}"/"main.png", 128, item["sha256"])
        require(rgb[::3] == rgb[1::3] == rgb[2::3], "需要 AO 灰度")
        window = np.frombuffer(rgb[::3], np.uint8).reshape(128, 128)[ORIGIN:ORIGIN+SIDE, ORIGIN:ORIGIN+SIDE].astype(float)
        require(window.std() > 1., "成图空白")
        image = dict(mean=float(window.mean()), std=float(window.std()))
        if i not in (1, 8):
            image.update(delta=float(abs(window-last).mean()))
        images.append(image)
        last = window
        matrix = geometry(np, item)[0]
        for runs in item["runs"].values():
            require(set(runs) == {"baseline", "corrected", "sparse"}, "缺失对照")
            for row in runs.values():
                data = row["data"]
                require(np.max(abs(np.array(matrix)-row["matrix"])) < 2e-5 and row["seconds"] > 0
                        and data["used"] == 0 and "receiver_lod" not in data, "查询或 Mapping 异常")
    pixels, tags, core = ref.atlas._load(args.maps, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    devices = {}
    for driver in ref._DEVICES:
        start = perf_counter()
        groups = {}
        response = responses[driver]
        with ref.Sampler(driver) as dev:
            require(response["released"] and response["info"] == tables[driver]["info"] == dev.info, "设备变化")
            for af in MODES:
                key = str(af)
                groups[key] = []
                for item, packets in zip(receipt["cases"], response["frames"], strict=True):
                    if item["frame"] in (1, 8):
                        previous = {}
                    groups[key].append(compare(np, item, key, driver, dev, levels, core, packets[key], previous))
        require(dev.closed, "设备未释放")
        devices[driver] = dict(groups=groups, seconds=perf_counter()-start, released=True)
    print(json.dumps(dict(devices=devices, images=images, restored=True), allow_nan=False))


if __name__ == "__main__":
    main()
