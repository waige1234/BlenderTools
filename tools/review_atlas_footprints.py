"""独立复读变焦动画与两端 D3D11 着色，不使用当前帧实测修正预测。"""

import argparse
from hashlib import sha256
import json
from math import cos, log2, radians, sin
from pathlib import Path
from time import perf_counter

if __package__:
    from .probe_atlas_footprints import ref, train
    from .review_atlas_motion import _png, require
else:
    from probe_atlas_footprints import ref, train
    from review_atlas_motion import _png, require


def transform(np, item):
    # 独立按相机、投影面和材质动画的名义参数重建窗口。
    frame = item["frame"]
    i = (frame-1) % 7
    angle, ratio, offset = ((4+11*i, 3.35+.21*i, .009*i) if frame <= 7
                            else (166+19*i, 6.65-.23*i, .11-.032*i))
    lens = (32., 34., 36.5, 39., 42., 45., 48., 47., 44., 41., 38., 36., 33., 31.,
            37., 41.75, 43.25, 39.25, 34.5, 33.25, 36.75)[frame-1]
    if frame > 14:
        angle = (107, 84, 54, 38, 11, -17, -33)[i]
        ratio = (4.78, 5.32, 5.67, 6.12, 6.44, 5.18, 4.18)[i]
        offset = (-1)**i*.018
    require((item["angle"], item["ratio"], item["x"], item["lens"]) == (angle, ratio, offset, lens),
            "动画参数变化")
    c, s = 4.2*cos(radians(angle)), 4.2*sin(radians(angle))
    original = ((c, -s/ratio, .271), (s, c/ratio, -.193))
    width = 40*lens/36
    k = 32/width
    p = .5-.5*k
    for row in item["runs"].values():
        require(np.max(abs(np.array(original)-row["matrix"])) < 2e-5, "Mapping 求值不符")
    return tuple((a*k, b*k, (a+b)*p+a*offset/2+t) for a, b, t in original)


def uv_grid(np, matrix):
    y, x = (np.indices((32, 32))+.5)/32
    return np.stack([(a*x+b*y+c) % 1. for a, b, c in matrix], axis=-1)


def prediction(np, rows):
    known = np.zeros((32, 32), bool)
    ao, normal = np.zeros((2, 32, 32))
    require(len({(x, y) for x, y, *_ in rows}) == len(rows) == 1024, "位置重复或缺失")
    for x, y, status, a, n in rows:
        require(48 <= x < 80 and 48 <= y < 80, "窗口越界")
        if status == "NO_REFERENCE":
            continue
        require(0 <= a <= 255 and 0 <= n <= 180 and status == ("FAIL" if a > 8+1e-9 or n > 5+1e-9 else "PASS"),
                "风险与读数不符")
        known[y-48, x-48] = True
        ao[y-48, x-48], normal[y-48, x-48] = a, n
    return known, ao, normal


def shading(np, mips, uv, matrix, info):
    # 仅对这块仿射测试板，按工具返回的方向、层级和抽头数复算实际颜色。
    lo, hi = info["applied_range"]
    require(abs(hi-lo) < 1e-4, "仿射板层级不一致")
    count = 1
    step = np.zeros(2)
    if info["method"] == "FOOTPRINT":
        count, other = info["line_count"]
        require(count == other and info["line_samples"] == count*info["shade_points"], "抽头统计不符")
        theta = radians(info["axis_degrees"][0])
        step = np.array((cos(theta), sin(theta)))*np.linalg.norm(np.array(matrix)[:, 0])/(32*count)
    value = np.zeros((32, 32, 4))
    for i in range(count):
        coords = uv+step*(i-(count-1)/2)
        for level, weight in ((int(lo), 1-lo % 1), (int(lo)+1, lo % 1)):
            if weight <= 0:
                continue
            image = mips[level]
            z = coords*len(image)-.5
            x, y = np.moveaxis(np.floor(z).astype(int), -1, 0)
            u, v = np.moveaxis(z % 1, -1, 0)
            for col, a in ((x, 1-u), (x+1, u)):
                for row, b in ((y, 1-v), (y+1, v)):
                    value += image[row % len(image), col % len(image)]*(a*b*weight/count)[..., None]
    return ref._lighting(np, value)[1]*255


def draw(np, dev, levels, core, matrix, mode):
    uv = uv_grid(np, matrix)
    x, y = np.moveaxis((uv*128).astype(int), -1, 0)
    labels = core[y, x]
    buf = np.concatenate([dev.sample(m, 32, matrix, mode) for m in levels], axis=2).astype(float)
    raw, light, isolated, alone, angle, lod = ref._reference(np, buf, labels)
    frame = dev.blend(levels[0], 32, matrix, levels[0], matrix, 0., mode=mode, shade=True)
    require(np.max(abs(frame[..., 1]-light)) < 1e-5 and np.max(abs(frame[..., 0]-raw)) < 1e-5,
            "实际着色回读不符")
    return labels > 0, abs(raw-isolated)*255, angle, light*255, abs(light-alone)*255, lod


def compare(np, item, key, driver, device, levels, core, previous):
    row = item["runs"][key]
    matrix = transform(np, item)
    known, ao, angle, light, bleed, lod = draw(np, device, levels, core, matrix, "AF"+key)
    uv = uv_grid(np, matrix)
    models = {k: prediction(np, v) for k, v in row["rows"].items()}
    scope = known.copy()
    for support, *_ in models.values():
        scope &= support
    require(scope.any(), "无共同参考")
    stats = dict(frame=item["frame"], common=int(scope.sum()), actual_lod=float(lod.mean()),
                 ao_peak=float(ao[scope].max()), normal_peak=float(angle[scope].max()),
                 light_peak=float(bleed[scope].max()), models={})
    truth = (ao > 8) | (angle > 5)
    for name in ("trilinear", "analytic", driver):
        info = row["data"]["receivers"][name]
        _, a, n = models[name]
        risk = (a > 8+1e-9) | (n > 5+1e-9)
        predicted = shading(np, levels[0], uv, matrix, info)
        errors = predicted-light
        result = dict(lod_mae=float(abs(lod-info["applied_range"][0]).mean()),
                      ao_mae=float(abs(ao-a)[scope].mean()), normal_mae=float(abs(angle-n)[scope].mean()),
                      light_mae=float(abs(errors).mean()), ao=ref._classify(np, ao > 8, a > 8+1e-9, scope),
                      normal=ref._classify(np, angle > 5, n > 5+1e-9, scope),
                      joint=ref._classify(np, truth, risk, scope))
        margin = row["data"]["receiver_margin"]
        require(margin == .1, "复核范围不符")
        result["review"] = ref._classify(np, truth, (a >= 8*(1-margin)) | (n >= 5*(1-margin)), scope)
        if name in previous:
            before, ref_light, old, ref_risk, prior = previous[name]
            delta = abs(errors-before)
            pair = scope & prior
            result.update(delta=float(delta.mean()), spikes=int((delta >= 16).sum()),
                          device_delta=float(abs(light-ref_light).mean()), paired=int(pair.sum()),
                          switches=int((((old != risk) != (truth != ref_risk)) & pair).sum()))
        previous[name] = errors, light, risk, truth, scope
        stats["models"][name] = result
    return stats


def main():
    import numpy as np
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("maps", type=Path)
    parser.add_argument("training", type=Path)
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    require(receipt["restored"] and len(receipt["cases"]) == 21 and receipt["device"] == "CPU"
            and receipt["samples"] == 128, "恢复或环境异常")
    sources = [args.training]+[args.maps/(k+"_4"+ext) for k in ("ao", "normal") for ext in (".png", ".profile.json")]
    require({p.name: sha256(p.read_bytes()).hexdigest() for p in sources} == receipt["sources"], "输入已变")
    tables = json.loads(args.training.read_bytes())
    images = []
    seconds = 0.
    for frame, item in enumerate(receipt["cases"], 1):
        require(item["frame"] == frame and item["restored"] and set(item["runs"]) == {"2", "4", "8", "16"},
                "帧或过滤不符")
        rgb = _png(args.folder/f"zoom_{frame:02}"/"main.png", 128, item["sha256"])
        require(rgb[::3] == rgb[1::3] == rgb[2::3], "需要 AO 灰度")
        window = np.frombuffer(rgb[::3], np.uint8).reshape(128, 128)[48:80, 48:80].astype(float)
        require(window.std() > 1., "成图空白")
        image = dict(mean=float(window.mean()), std=float(window.std()))
        if frame not in (1, 8, 15):
            image.update(delta=float(abs(window-last).mean()))
        images.append(image)
        last = window
        for key, row in item["runs"].items():
            data = row["data"]
            require(row["seconds"] > 0 and data["used"] == 0 and "receiver_lod" not in data, "查询或选层异常")
            seconds += row["seconds"]
            if frame not in (1, 8, 15):
                require(data["motion_status"] == "TRACK" and data["zoom_direction"] == ("IN" if item["lens"] > receipt["cases"][frame-2]["lens"] else "OUT")
                        and abs(data["zoom_lod_delta"]-log2(receipt["cases"][frame-2]["lens"]/item["lens"])) < 1e-5,
                        "变焦估计错误")
            for name in ("analytic", *ref._DEVICES):
                info = data["receivers"][name]
                axis = item["angle"] % 180
                require(info["max_anisotropy"] == int(key) and info["method"] == "FOOTPRINT"
                        and info["device"] == name and info["shade_points"] > 0
                        and info["calibrated" if name != "analytic" else "fallback"] == info["shade_points"]
                        and max(abs(v-axis) for v in info["axis_degrees"]) < 1e-3, "方向或标定来源不符")
    pixels, tags, core = ref.atlas._load(args.maps, np)
    chain = list(ref.atlas._mips(np, pixels, tags))
    levels = [[m[k] for m in chain] for k in ("raw", "member1", "member2", "weights")]
    devices = {}
    for driver in ref._DEVICES:
        start = perf_counter()
        groups = {}
        with ref.Sampler(driver) as dev:
            require(tables[driver] == dict(train(np, dev), released=True), "独立标定未复现")
            for key in ("2", "4", "8", "16"):
                groups[key] = []
                for item in receipt["cases"]:
                    if item["frame"] in (1, 8, 15):
                        previous = {}
                    groups[key].append(compare(np, item, key, driver, dev, levels, core, previous))
        require(dev.closed, "设备未释放")
        devices[driver] = dict(groups=groups, seconds=perf_counter()-start, released=True)
    print(json.dumps(dict(devices=devices, images=images, seconds=seconds, restored=True), allow_nan=False))


if __name__ == "__main__":
    main()
