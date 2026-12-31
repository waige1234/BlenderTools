"""对同一张 BOX 灰度渲染图，逐像素复核中心及两组规则子采样的遮罩阈值。"""

from math import dist, isfinite, log2
from pathlib import Path

if __package__:
    from .review_atlas_blend import POINTS, _alpha, _lod, _matrix, _png, require
else:
    from review_atlas_blend import POINTS, _alpha, _lod, _matrix, _png, require


CASES = [(f"{side}_{f.lower()}", side, f, .7, "CLIP")
         for side in (64, 48, 32) for f in ("BASE", "NEAREST_MIP", "TRILINEAR")]
CASES += [("weak", 48, "TRILINEAR", .65, "CLIP"), ("dense", 48, "TRILINEAR", .95, "CLIP"),
          ("clear", 48, "TRILINEAR", .35, "CLIP")]


def _square(pixels, side):
    start = 64-side//2
    image = {}
    for y in range(128):
        for x in range(128):
            i = 3*(y*128+x)
            r, g, b = pixels[i:i+3]
            require(r == g == b, "灰度画面出现色偏")
            if start <= x < 128-start and start <= y < 128-start:
                image[x, y] = r
            else:
                require(r == 0, "目标区域之外出现着色")
    return image


def _weights(side, lod, opacity, n):
    # 独立解析棋盘。每个子点单独判定严格大于阈值时目标被挡。
    start = 64-side//2
    offsets = [(i+.5)/n-.5 for i in range(n)]
    return {(x+start, y+start): sum(_alpha(x+a, y+b, side, lod)*opacity <= .5
                                   for b in offsets for a in offsets)/(n*n)
            for y in range(side) for x in range(side)}


def _compare(image, weights, centers):
    gaps = {p: abs(255*w-image[p]) for p, w in weights.items()}
    worst = max(gaps, key=gaps.get)
    return dict(visible=sum(w > 0 for w in weights.values()), effective=sum(weights.values()),
                partial=sum(0 < w < 1 for w in weights.values()),
                changes=sum(w != centers[p] for p, w in weights.items()),
                mean_gap=sum(gaps.values())/len(gaps), max_gap=gaps[worst],
                worst=dict(pixel=list(worst), expected=255*weights[worst], actual=image[worst]),
                over_eight=sum(g > 8 for g in gaps.values()),
                missed=sum(v >= 128 and weights[p] < .5 for p, v in image.items()),
                false_positives=sum(v < 128 and weights[p] >= .5 for p, v in image.items()))


def _check(query, receipt, spec, n, lod, weights, stats, centers):
    _, side, sampling, opacity, _ = spec
    count = side**2
    vis = query["visibility"]
    require(query["source"] == "EVALUATED" and query["object"]["uid"] == receipt["target_uid"]
            and query["size"] == query["image_size"] == [128, 128] and query["triangles"] == 2
            and query["target_pixels"] == count and query["covered_pixels"] == stats["visible"]
            and query["occluded_pixels"] == count-stats["visible"]
            and dist(query["lod_range"], [log2(128/side)]*2) < 1e-5, "目标几何或覆盖不符")
    require(vis["effective_pixels"] == stats["effective"] and vis["partial_pixels"] == stats["partial"]
            and vis["unoccluded_effective_pixels"] == count, "目标贡献不符")
    mask, = query["cutouts"]
    trace = mask["texture"]
    require([o["uid"] for o in query["occluders"]] == [receipt["panel_uid"]]
            and mask["uid"] == receipt["panel_uid"] and trace["image"]["uid"] == receipt["layer_uids"][0]
            and trace["image"]["size"] == [128, 128] and trace["extension"] == "REPEAT"
            and trace["interpolation"] == "Linear" and trace["layer"] == "Atlas" and trace["node"] == "Mask"
            and all(dist(a, b) < 1e-6 for a, b in zip(trace["matrix"], _matrix("clear"), strict=True)),
            "图像、材质坐标或遮罩身份不符")
    require(mask["threshold"] == .5 and mask["opacity"] == opacity and mask["mode"] == "CLIP"
            and mask["filter"] == sampling and dist(mask["lod_range"], [lod]*2) < 1e-5
            and mask["coverage_grid"] == n and mask["coverage_width"] == 1.
            and mask["taps_range"] == [1, 1] and mask["tap_count"] == count*(1 if n == 1 else 1+n*n)
            and mask["tested_fragments"] == count and mask["partial_fragments"] == stats["partial"]
            and mask["coverage_sum"] == count-stats["effective"]
            and mask["center_coverage_sum"] == count-sum(centers.values())
            and mask["center_disagreements"] == stats["changes"], "遮罩选层或裁切网格统计不符")
    hits = 0
    for p, probe in zip(POINTS, query["samples"], strict=True):
        w = weights.get(p, 0.)
        require(probe["pixel"] == list(p) and probe["weight"] == w and probe["hit"] is (w > 0),
                "屏幕探针贡献不符")
        hits += probe["hit"]
    return hits


def _case(folder, case, spec, receipt):
    name, side, sampling, opacity, _ = spec
    lod = _lod(side, sampling)
    require((case["name"], case["side"], case["sampling"], case["opacity"], case["mode"]) == spec
            and abs(case["distance"]-256/side) < 1e-6 and abs(case["shader_lod"]-lod) < 1e-10
            and case["repeat"] is True and case["ready"] is True and case["restored"] is True
            and case["sheet"] == name+"/main.png" and case["sha256"]
            and set(case["grids"]) == {"4", "8"}, "样例、选层或恢复记录不符")
    pixels = _png(folder/name/"main.png", 128, case["sha256"])
    image = _square(pixels, side)
    for p, rgb, ref in zip(case["points"], case["rgb"], POINTS, strict=True):
        require(p == list(ref) and rgb == [image.get(ref, 0)]*3, "成图回读不符")
    centers = _weights(side, lod, opacity, 1)
    results = {}
    for n in (1, 4, 8):
        row = case if n == 1 else case["grids"][str(n)]
        weights = centers if n == 1 else _weights(side, lod, opacity, n)
        stats = _compare(image, weights, centers)
        stats["hits"] = _check(row["query"], receipt, spec, n, lod, weights, stats, centers)
        require(isfinite(row["query_s"]) and row["query_s"] > 0, "查询计时异常")
        stats["query_s"] = row["query_s"]
        results[str(n)] = stats
    a, b, c = results.values()
    if name == "clear":
        require(all(s["max_gap"] == 0 for s in results.values()) and min(image.values()) == 255,
                "低透明度系数仍裁切")
    else:
        require(a["mean_gap"] > b["mean_gap"] > c["mean_gap"] and c["mean_gap"] < 4
                and c["max_gap"] < 32 and c["partial"] > 0, "裁切边缘积分误差异常")
    return dict(side=side, sampling=sampling, opacity=opacity, distance=case["distance"], lod=lod,
                rendered=sum(image.values())/255, soft_pixels=sum(0 < v < 255 for v in image.values()),
                grids=results)


def review(folder, receipt):
    """从 PNG 和独立解析遮罩重建每个子采样网格的误差及目标可见性误判。"""
    ids = [receipt[k+"_uid"] for k in ("target", "panel", "extra")]+receipt["layer_uids"]
    require(len(ids) == len(set(ids)) == 7 and all(type(v) is int and v > 0 for v in ids),
            "独立几何和遮罩图像身份错误")
    require(receipt["pid"] > 0 and receipt["version"] and receipt["build"] and receipt["restored"] is True
            and receipt["samples"] == 256 and receipt["device"] == "CPU" and receipt["image_size"] == [128, 128]
            and receipt["filter"] == "BOX" and receipt["filter_width"] == 1., "渲染设置或恢复状态不符")
    cases, hits, peak = {}, 0, 0
    for spec, case in zip(CASES, receipt["cases"], strict=True):
        require(0 < case["peak_bytes"] >= peak, "峰值记录不符")
        peak = case["peak_bytes"]
        stats = _case(Path(folder), case, spec, receipt)
        hits += sum(item["hits"] for item in stats["grids"].values())
        cases[spec[0]] = stats
    require(peak <= receipt["peak_bytes"]
            and len({c["rendered"] for c in cases.values()}) == len(cases), "成图缺少差异或峰值不符")
    return dict(cases=cases, probes=3*len(POINTS)*len(cases), hits=hits,
                restored=True, peak_bytes=receipt["peak_bytes"])
