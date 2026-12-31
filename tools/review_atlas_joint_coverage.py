"""独立解析前后遮罩与矩形轮廓，复核 BOX 成图、逐层平均和同位置联合覆盖。"""

from math import dist, floor, isfinite
from pathlib import Path

if __package__:
    from .review_atlas_blend import POINTS, _matrix, _sample, _lod, _png, require
    from .review_atlas_coverage import _compare
else:
    from review_atlas_blend import POINTS, _matrix, _sample, _lod, _png, require
    from review_atlas_coverage import _compare


CASES = [(f"{side}_trilinear", side, "TRILINEAR") for side in (64, 48, 32)]
CASES += [("48_base", 48, "BASE"), ("48_nearest_mip", 48, "NEAREST_MIP")]
CASES += [(name, 48, "TRILINEAR") for name in
          ("shift", "mixed", "transparent", "silhouette", "stagger", "reverse", "single")]


def _inside(x, y, side):
    return 0 <= x < side and 0 <= y < side


def _settings(name):
    shifted = name in ("stagger", "reverse")
    target = (.27, -.23) if shifted or name == "silhouette" else (0., 0.)
    front = (3.27, -2.23) if shifted else (0., 0.)
    phase = .03125 if name == "shift" else 0.
    a = "BLEND" if name == "transparent" else "CLIP"
    b = "BLEND" if name == "mixed" else a
    return target, front, phase, (a, b)


def _transmit(alpha, mode):
    return 1.-.7*alpha if mode == "BLEND" else float(.7*alpha <= .5)


def _integrate(values, center, modes, old_extra=None):
    """按同一批子位置计算逐层平均与联合积分。旧模型只在中心判几何和连续透明。"""
    target, panel, extra = center
    a = sum(row[1] for row in values)/len(values) if modes[0] == "CLIP" else panel
    b = sum(row[2] for row in values)/len(values) if modes[1] == "CLIP" else extra
    if old_extra is not None:
        b = old_extra
    return (target*panel*extra, target*a*b,
            sum(t*u*v for t, u, v in values)/len(values))


def _weights(spec):
    name, side, sampling = spec
    start, lod = 64-side//2, _lod(side, sampling)
    target, front, phase, modes = _settings(name)
    matrix = _matrix("clear")
    level, f = floor(lod), lod-floor(lod)

    def alpha(x, y, shift):
        u, v = (a*(x/side)+b*(y/side)+c for a, b, c in matrix)
        u += shift
        low = _sample(u, v, level)
        return (1-f)*low+f*_sample(u, v, level+1) if f else low

    def point(x, y):
        t = float(_inside(x-target[0], y-target[1], side))
        if name == "silhouette":
            return t, 1., 1.
        a = alpha(x, y, 0.) if _inside(x, y, side) else 0.
        s, r = x-front[0], y-front[1]
        if name == "single" or not _inside(s, r, side):
            b = 0.
        else:
            b = alpha(s, r, phase) if phase or front[0] else a
        return t, _transmit(a, modes[0]), _transmit(b, modes[1])

    offsets = tuple((i+.5)/4 for i in range(4))
    weights = {"center": {}, "independent": {}, "joint": {}}
    for j in range(-1, side+1):
        for i in range(-1, side+1):
            center = point(i+.5, j+.5)
            values = [point(i+u, j+v) for u in offsets for v in offsets]
            old_extra = None
            if front[0]:
                # 独立模型按中心决定前景归属。仅中心命中的轮廓像素继续向外推算该面 UV。
                x, y = i-front[0], j-front[1]
                if not _inside(x+.5, y+.5, side):
                    old_extra = 1.
                elif not (_inside(x, y, side) and _inside(x+1, y+1, side)):
                    old_extra = sum(_transmit(alpha(x+u, y+v, phase), modes[1])
                                    for u in offsets for v in offsets)/16
            projected = _integrate(values, center, modes, old_extra)
            for bucket, val in zip(weights.values(), projected):
                bucket[i+start, j+start] = val
    return weights


def _read(folder, spec, case):
    name, side, sampling = spec
    start = 64-side//2
    require((case["name"], case["side"], case["sampling"]) == spec and case["restored"] is True
            and abs(case["shader_lod"]-_lod(side, sampling)) < 1e-10
            and abs(case["distance"]-256/side) < 1e-6 and isfinite(case["render_s"])
            and case["render_s"] > 0 and case["sha256"], "场景、距离、过滤或恢复记录错误")
    pixels = _png(Path(folder)/name/"main.png", 128, case["sha256"])
    image = {}
    for y in range(128):
        for x in range(128):
            i = 3*(128*y+x)
            r, g, b = pixels[i:i+3]
            require(r == g == b, "目标灰度不一致")
            if start-1 <= x <= start+side and start-1 <= y <= start+side:
                image[x, y] = r
            else:
                require(r == 0, "轮廓外出现亮色")
    points = (*POINTS[:-4], (start, start-1), (start+side, start-1), (start+side, 67), (64, start-1))
    require(tuple(map(tuple, case["points"])) == points and len(points) == len(set(points)), "探针位置错误")
    for p, rgb in zip(points, case["rgb"], strict=True):
        require(rgb == [image.get(p, 0)]*3, "渲染读回不一致")
    return image, points


def _check(case, spec, receipt, points, kind, expected, stats):
    name, side, sampling = spec
    entry = case["queries"][kind]
    query = entry["query"]
    identity = [receipt["panel_uid"], receipt["extra_uid"]]
    target, _, phase, modes = _settings(name)
    require(query["source"] == "EVALUATED" and query["object"]["uid"] == receipt["target_uid"]
            and query["size"] == query["image_size"] == [128, 128] and query["triangles"] == 2
            and [row["uid"] for row in query["occluders"]] == (identity[::-1] if name == "reverse" else identity)
            and [row["uid"] for row in query["cutouts"]] == identity, "目标或遮挡物身份错误")
    for index, rule in enumerate(query["cutouts"]):
        trace = rule["texture"]
        matrix = [list(r) for r in _matrix("clear")]
        matrix[0][2] += index*phase
        grid = 4 if kind == "independent" and modes[index] == "CLIP" else 1
        opacity = 0. if name == "silhouette" or (index and name == "single") else .7
        require(trace["image"]["uid"] == receipt["layer_uids"][0] and trace["layer"] == "Atlas"
                and trace["node"] == "Mask" and trace["extension"] == "REPEAT" and trace["interpolation"] == "Linear"
                and all(dist(a, b) < 1e-6 for a, b in zip(trace["matrix"], matrix, strict=True))
                and rule["mode"] == modes[index] and rule["filter"] == sampling and rule["opacity"] == opacity
                and rule["coverage_grid"] == grid and dist(rule["lod_range"], [case["shader_lod"]]*2) < 1e-5,
                "遮罩、过滤、图像或位置错误")
    if kind == "joint":
        row = query["joint"]
        require({k: v for k, v in query.items() if k != "joint"} == case["queries"]["center"]["query"]
                and row["grid"] == 4 and row["geometry_effective_pixels"] == side**2
                and row["geometry_pixels"] == (side+int(bool(target[0])))**2
                and row["edge_pixels"] == (4*side if target[0] else 0), "轮廓或中心状态错误")
        stats.update({k: row[k] for k in ("edge_pixels", "geometry_pixels", "reused_samples",
                                         "skipped_fragments", "mask_samples", "tap_count")})
    else:
        row = query
    vis = row if kind == "joint" else row["visibility"]
    require(row["covered_pixels"] == stats["visible"] and vis["partial_pixels"] == stats["partial"]
            and abs(vis["effective_pixels"]-stats["effective"]) < side**2*1e-6
            and isfinite(entry["query_s"]) and entry["query_s"] > 0, "覆盖率、有效面积或计时错误")
    hits = 0
    for p, probe in zip(points, row["samples"], strict=True):
        w = expected.get(p, 0.)
        require(probe["pixel"] == list(p) and probe["hit"] is (w > 0)
                and abs(probe["weight"]-w) < 1e-5, "贡献探针不匹配")
        hits += probe["hit"]
    stats.update(hits=hits, query_s=entry["query_s"])


def review(result, receipt):
    """按标称目标方框外加一圈像素统计误差，其余区域必须为黑色。"""
    ids = [receipt[k+"_uid"] for k in ("target", "panel", "extra")]+receipt["layer_uids"]
    require(len(ids) == len(set(ids)) == 7 and all(type(v) is int and v > 0 for v in ids)
            and receipt["pid"] > 0 and receipt["version"] and receipt["build"] and receipt["restored"] is True
            and receipt["samples"] == 256 and receipt["device"] == "CPU" and receipt["image_size"] == [128, 128]
            and receipt["filter"] == "BOX" and receipt["filter_width"] == 1., "身份、恢复或渲染设置错误")
    cases, images, hits, probes = {}, {}, 0, 0
    for spec, case in zip(CASES, receipt["cases"], strict=True):
        name, side, sampling = spec
        require(0 < case["peak_bytes"] <= receipt["peak_bytes"], "内存峰值不符")
        image, points = _read(result, spec, case)
        images[name] = image
        weights = _weights(spec)
        grids = {}
        for kind, expected in weights.items():
            stats = _compare(image, expected, weights["center"])
            _check(case, spec, receipt, points, kind, expected, stats)
            grids[kind] = stats
            hits += stats["hits"]
            probes += len(points)
        center, independent, joint = grids.values()
        require(joint["mean_gap"] < min(7., center["mean_gap"]) and joint["max_gap"] < 50,
                "联合覆盖成图误差过大")
        if name in ("single", "silhouette"):
            require((weights["joint"] == weights["independent"]) == (name == "single"), "单层或轮廓对照错误")
        elif name != "shift":
            require(joint["mean_gap"] < independent["mean_gap"], "联合误差未改善")
        cases[name] = dict(side=side, sampling=sampling, distance=case["distance"], positions=len(image),
                           rendered=sum(image.values())/255, render_s=case["render_s"], grids=grids)
    # 两个不同深度的重合遮罩可能因阈值舍入而在个别射线上相差一个样本。
    overlap = max(abs(value-images["single"][p]) for p, value in images["48_trilinear"].items())
    require(images["stagger"] == images["reverse"] and overlap <= 2
            and len({tuple(images[k].values()) for k in ("48_base", "48_nearest_mip", "48_trilinear", "shift",
                                                        "mixed", "transparent", "silhouette")}) == 7,
            "重合、错位、反序或过滤成图异常")
    return dict(cases=cases, probes=probes, hits=hits, restored=True, peak_bytes=receipt["peak_bytes"],
                overlap_gap=overlap)
