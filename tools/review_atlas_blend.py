"""逐像素复核显式 BOX 层级的 Cycles 成图和查询可见权重。"""

from math import dist, floor, isfinite, log2
from pathlib import Path

if __package__:
    from .review_atlas_visibility import POINTS, _matrix, _png, require
else:
    from review_atlas_visibility import POINTS, _matrix, _png, require


CASES = [(f"{side}_{f.lower()}", side, f, .7, "BLEND")
         for side in (64, 48, 32) for f in ("BASE", "NEAREST_MIP", "TRILINEAR")]
CASES += [("clear", 48, "TRILINEAR", 0., "BLEND"), ("dense", 48, "TRILINEAR", 1., "BLEND"),
          ("clip", 48, "TRILINEAR", .7, "CLIP"), ("stack", 48, "TRILINEAR", .7, "BLEND"),
          ("reverse", 48, "TRILINEAR", .7, "BLEND")]


def _lod(side, sampling):
    if sampling == "BASE":
        return 0.
    value = log2(160/side)
    return round(value) if sampling == "NEAREST_MIP" else value


def _layer(i, j, level):
    # 棋盘每格 8 个基础纹素。1 至 3 层内单像素交错项的 BOX 均值恒为 1/8。
    block = 8 >> level
    alternating = .25*((i+j) % 2) if not level else .125
    return .0625+alternating+.625*((i//block+j//block) % 2)


def _sample(u, v, level):
    # 图案恰好平铺，负索引亦按重复寻址。
    size = 128 >> level
    x, y = u*size-.5, v*size-.5
    i, j = floor(x), floor(y)
    return sum(_layer(a, b, level)*(1-abs(a-x))*(1-abs(b-y)) for a in (i, i+1) for b in (j, j+1))


def _alpha(x, y, side, lod):
    s, t = (x+.5)/side, (y+.5)/side
    u, v = (a*s+b*t+c for a, b, c in _matrix("clear"))
    level = floor(lod)
    f = lod-level
    low = _sample(u, v, level)
    return (1-f)*low+f*_sample(u, v, level+1) if f else low


def _image(pixels, spec):
    name, side, sampling, opacity, mode = spec
    start, lod = 64-side//2, _lod(side, sampling)
    weights = {}
    gaps = []
    worst = None
    rendered = covered = 0.
    partial = visible = soft = disputed = threshold_pixels = 0
    outside_max = 0.
    for y in range(128):
        for x in range(128):
            ix, iy = x-start, y-start
            i = (y*128+x)*3
            r, g, b = pixels[i:i+3]
            require(r == g == b, "灰度画面出现色偏")
            if not (0 <= ix < side and 0 <= iy < side):
                require(r == 0, "目标区域之外出现着色")
                continue
            value = opacity*_alpha(ix, iy, side, lod)
            coverage = float(value > .5) if mode == "CLIP" else value
            weight = (1-coverage)*(.625 if name in ("stack", "reverse") else 1.)
            weights[x, y] = weight
            visible += weight > 0
            partial += 0 < weight < 1
            covered += coverage
            rendered += r/255
            gap = abs(255*weight-r)
            gaps.append(gap)
            soft += 0 < r < 255
            if mode == "CLIP":
                disputed += (r >= 128) != bool(weight)
                # 仅把距阈值一个 8 位码值内的中心作为敏感区。仍然统计全图极值与二值差异。
                if abs(value-.5) <= 1/255:
                    threshold_pixels += 1
                else:
                    outside_max = max(outside_max, gap)
            if worst is None or gap > worst["gap"]:
                worst = dict(pixel=[x, y], expected=255*weight, actual=r, gap=gap)
    return dict(visible=visible, partial=partial, effective=sum(weights.values()), covered=covered,
                soft_pixels=soft, threshold_pixels=threshold_pixels, disputed=disputed, outside_max=outside_max,
                rendered=rendered, mean_gap=sum(gaps)/len(gaps), max_gap=max(gaps), worst=worst, lod=lod,
                over_one=sum(gap > 1 for gap in gaps), over_four=sum(gap > 4 for gap in gaps)), weights


def _case(folder, case, spec, receipt):
    name, side, sampling, opacity, mode = spec
    stack = name in ("stack", "reverse")
    require((case["name"], case["side"], case["sampling"], case["opacity"], case["mode"]) == spec
            and abs(case["distance"]-256/side) < 1e-6
            and case["repeat"] is True and case["ready"] is True and case["restored"] is True
            and case["sheet"] == name+"/main.png" and case["sha256"], "样例设置、图片或恢复证据不符")
    require(all(isfinite(case[k]) for k in ("elapsed_s", "query_s", "cpu_s"))
            and case["elapsed_s"] >= case["query_s"] > 0 and case["cpu_s"] >= 0, "缺少有效计时")
    image = _png(folder/name/"main.png", 128, case["sha256"])
    stats, weights = _image(image, spec)
    if mode == "CLIP":
        require(not stats["disputed"] and stats["outside_max"] <= 4 and stats["mean_gap"] <= 1.,
                "阈值裁切二值覆盖或敏感区外颜色异常")
    else:
        require(stats["mean_gap"] <= .6 and stats["max_gap"] <= 4, "透明混合成图误差过大")
    query = case["query"]
    n = side**2
    vis = query["visibility"]
    require(query["source"] == "EVALUATED" and query["object"]["uid"] == receipt["target_uid"]
            and query["size"] == query["image_size"] == [128, 128] and query["triangles"] == 2
            and query["target_pixels"] == n and query["covered_pixels"] == stats["visible"]
            and query["occluded_pixels"] == n-stats["visible"]
            and dist(query["lod_range"], [log2(128/side)]*2) < 1e-5, "目标几何、覆盖或目标选层不符")
    require(abs(vis["effective_pixels"]-stats["effective"]) < n*1e-5
            and vis["partial_pixels"] == stats["partial"]
            and abs(vis["unoccluded_effective_pixels"]-n) < 1e-5, "可见贡献不符")
    uids = [receipt["panel_uid"]]+([receipt["extra_uid"]] if stack else [])
    require([r["uid"] for r in query["occluders"]] == (uids[::-1] if name == "reverse" else uids)
            and [r["uid"] for r in query["cutouts"]] == uids, "遮罩或遮挡物身份错误")
    mask = query["cutouts"][0]
    trace = mask["texture"]
    require(trace["image"]["uid"] == receipt["layer_uids"][0] and trace["image"]["size"] == [128, 128]
            and trace["extension"] == "REPEAT" and trace["interpolation"] == "Linear"
            and trace["node"] == "Mask" and trace["layer"] == "Atlas" and trace["slot"] == 0
            and all(dist(a, b) < 1e-6 for a, b in zip(trace["matrix"], _matrix("clear"), strict=True)),
            "遮罩图像、坐标或寻址不符")
    require(mask["filter"] == sampling and mask["mode"] == mode and mask["opacity"] == opacity
            and mask["threshold"] == (.5 if mode == "CLIP" else None)
            and mask["tested_fragments"] == n and mask["partial_fragments"] == stats["partial"]
            and abs(mask["coverage_sum"]-stats["covered"]) < n*1e-5
            and abs(case["shader_lod"]-stats["lod"]) < 1e-10
            and dist(mask["lod_range"], [stats["lod"]]*2) < 1e-5, "遮罩过滤、层级或片元覆盖不符")
    if stack:
        extra = query["cutouts"][1]
        require(extra["mode"] == "BLEND" and extra["texture"] is extra["lod_range"] is None
                and extra["opacity"] == .375 and extra["partial_fragments"] == n
                and extra["coverage_sum"] == .375*n, "常量混合层贡献异常")

    require(tuple(map(tuple, case["points"])) == POINTS, "探针清单不符")
    hits = 0
    max_gap = 0.
    for (x, y), rgb, probe in zip(POINTS, case["rgb"], query["samples"], strict=True):
        i = 3*(y*128+x)
        expected = weights.get((x, y), 0.)
        require(probe["pixel"] == [x, y] and probe["hit"] is (expected > 0)
                and list(image[i:i+3]) == rgb and 0 <= probe["weight"] <= 1, "探针覆盖或成图错误")
        max_gap = max(max_gap, abs(probe["weight"]-expected))
        hits += probe["hit"]
    require(max_gap < 1e-5, "探针贡献不符")
    stats.update(hits=hits, max_weight_gap=max_gap, elapsed_s=case["elapsed_s"], query_s=case["query_s"],
                 query_effective=vis["effective_pixels"], distance=case["distance"], sampling=sampling)
    return stats, image


def review(folder, receipt):
    """按独立解析棋盘核对目标透射贡献及真实灰度图。"""
    ids = [receipt[k+"_uid"] for k in ("target", "panel", "extra")]+receipt["layer_uids"]
    require(len(ids) == len(set(ids)) == 7 and all(type(v) is int and v > 0 for v in ids),
            "独立几何和遮罩图像身份错误")
    require(receipt["pid"] > 0 and receipt["version"] and receipt["build"] and receipt["restored"] is True
            and receipt["samples"] == 64 and receipt["device"] == "CPU" and receipt["image_size"] == [128, 128]
            and receipt["filter"] == "GAUSSIAN" and abs(receipt["filter_width"]-.01) < 1e-6,
            "渲染设置或恢复状态不符")
    cases, images, peak = {}, {}, 0
    for spec, case in zip(CASES, receipt["cases"], strict=True):
        require(0 < case["peak_bytes"] >= peak, "峰值记录不符")
        peak = case["peak_bytes"]
        cases[spec[0]], images[spec[0]] = _case(Path(folder), case, spec, receipt)
    require(peak <= receipt["peak_bytes"] and images["stack"] == images["reverse"]
            and len({images[k] for k in ("clear", "dense", "48_trilinear", "clip", "stack")}) == 5,
            "混合强度、裁切或反序效果错误")
    for side in (64, 48, 32):
        require(len({images[f"{side}_{m}"] for m in ("base", "nearest_mip", "trilinear")}) == 3,
                "预滤波层没有区分效果")
    return dict(cases=cases, probes=len(POINTS)*len(cases), hits=sum(c["hits"] for c in cases.values()),
                restored=True, peak_bytes=receipt["peak_bytes"])
