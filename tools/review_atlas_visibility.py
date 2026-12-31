"""独立按屏幕矩形和解析梯度，核对相机遮挡、材质坐标链、寻址和真实成图。"""

from math import dist, floor, hypot, isfinite, log2, pi, sqrt
from pathlib import Path

if __package__:
    from .review_atlas_continuous import _png
    from .run_render_test import require
else:
    from review_atlas_continuous import _png
    from run_render_test import require


BOTH = ("A", "B", "back")
CASES = (("clear", (), "REPEAT"), ("left", ("A",), "REPEAT"), ("right", ("B",), "REPEAT"),
         ("overlap", BOTH, "REPEAT"), ("mirror", BOTH, "MIRROR"), ("extend", BOTH, "EXTEND"),
         ("behind", ("back",), "REPEAT"), ("full", ("full",), "REPEAT"), ("coarse", (), "REPEAT"),
         ("coarse_local", (), "REPEAT"), ("coarse_extend", (), "EXTEND"), ("coarse_mirror", (), "MIRROR"))
POINTS = ((0, 0), (31, 64), (32, 64), (48, 64), (64, 64), (80, 64), (95, 64), (96, 64),
          (35, 35), (55, 64), (67, 64), (74, 72), (75, 40), (80, 88), (90, 85), (84, 34),
          (86, 40), (85, 36), (87, 43), (72, 47), (72, 48), (72, 79), (72, 80), (95, 95),
          (95, 32), (32, 95), (63, 48), (64, 48), (71, 79), (31, 31))
COLORS = {None: (0, 0, 0), "A": (255, 0, 0), "B": (0, 255, 0), "full": (255, 255, 0)}
ERRORS = dict(self="INVALID_ARGUMENT", duplicate="INVALID_ARGUMENT", size="IMAGE_SIZE_MISMATCH",
              extension="INVALID_ARGUMENT", missing="NOT_FOUND")


def _front(x, y, labels):
    # 透视距离依次为 B=1、A=2、full=3、target=4、back=6。
    if not (32 <= x < 96 and 32 <= y < 96):
        return None
    if "B" in labels and 64 <= x and 48 <= y < 80:
        return "B"
    if "A" in labels and x < 72:
        return "A"
    return "full" if "full" in labels else "target"


def _matrix(name):
    if name.startswith("coarse"):
        return ((8., 0., .970703125 if name == "coarse" else -.029296875), (0., 1., .03125))
    return ((1.25*sqrt(3)/2, -.375, .125), (.625, .75*sqrt(3)/2, -.25))


def _coord(matrix, x, y):
    u, v = (x-31.5)/64, (y-31.5)/64
    return [a*u+b*v+c for a, b, c in matrix]


def _address(t, extension):
    if extension == "REPEAT":
        return t-floor(t)
    if extension == "MIRROR":
        return 1-abs(t%2-1)
    return min(1., max(0., t))


def _linear(t, extension):
    """浮点纹素中心颜色等于归一化坐标。REPEAT 在首尾半个纹素内跨边插值。"""
    u = _address(t, extension)
    half = .5/128
    if extension == "REPEAT" and min(u, 1-u) < half:
        return .5-127*(u if u < half else u-1)
    return min(1-half, max(half, u))


def _texture(trace, name, extension):
    matrix = _matrix(name)
    require(trace["slot"] == 0 and trace["path"] == [] and trace["node"] == "Atlas"
            and trace["layer"] == "Atlas" and trace["extension"] == extension and trace["projection"] == "FLAT"
            and trace["image"]["size"] == [128, 128] and trace["image"]["source"] == "GENERATED"
            and trace["interpolation"] == "Linear" and trace["cycles_connection"] == "OUTPUT", "贴图实例、尺寸、投影或寻址不符")
    steps = trace["steps"]
    require(len(steps) == 3 and steps[0]["type"] in ("UVMAP", "UV_MAP") and steps[0]["layer"] == "Atlas"
            and steps[0]["identifier"] == "UV" and steps[1]["type"] == "MAPPING"
            and steps[1]["vector_type"] == "POINT" and steps[2]["type"] == "TEX_IMAGE"
            and steps[2]["node"] == "Atlas" and all(step["path"] == [] for step in steps), "节点来源链不符")
    scale, rotation = ((8, 1, 1), 0.) if name.startswith("coarse") else ((1.25, .75, 1), pi/6)
    require(dist(steps[1]["scale"], scale) < 1e-6 and dist(steps[1]["rotation"], (0, 0, rotation)) < 1e-6
            and dist(steps[1]["location"], (matrix[0][2], matrix[1][2], 0.)) < 1e-6
            and all(dist(a, b) < 1e-6 for a, b in zip(matrix, trace["matrix"], strict=True)), "映射参数或矩阵不符")
    return matrix


def _image(pixels, labels, matrix, extension):
    hidden = dict.fromkeys(labels, 0)
    visible = seam = footprint = over_one = 0
    direct_gap = seam_gap = footprint_gap = 0.
    worst = None
    for y in range(128):
        for x in range(128):
            i = (y*128+x)*3
            front = _front(x, y, labels)
            actual = pixels[i:i+3]
            if front != "target":
                require(tuple(actual) == COLORS[front], "背景或最前遮挡颜色不符")
                if front:
                    hidden[front] += 1
                continue
            visible += 1
            require(actual[2] == 255, "目标覆盖掩码不符")
            for k, t in enumerate(_coord(matrix, x, y)):
                gap = abs(actual[k]-255*_linear(t, extension))
                if worst is None or gap > worst["gap"]:
                    worst = dict(pixel=[x, y], channel=k, actual=actual[k], expected=255*_linear(t, extension), gap=gap)
                over_one += gap > 1
                # 区分中心双线性核跨周期、仅像素内部的其他采样位置可能跨周期、其余位置。
                # 在平面上导数恒定，半个像素沿此通道的最大位移为 (|dx|+|dy|)/2。
                radius = (abs(matrix[k][0])+abs(matrix[k][1]))/128
                edge = abs(t-round(t))
                if extension == "REPEAT" and edge <= .5/128:
                    seam += 1
                    seam_gap = max(seam_gap, gap)
                elif extension == "REPEAT" and edge <= .5/128+radius:
                    footprint += 1
                    footprint_gap = max(footprint_gap, gap)
                else:
                    direct_gap = max(direct_gap, gap)
    return dict(visible=visible, hidden=hidden, seam_channels=seam, footprint_channels=footprint,
                max_direct_gap=direct_gap, max_seam_gap=seam_gap, max_footprint_gap=footprint_gap,
                channels_over_one=over_one, worst=worst)


def _case(folder, case, spec, ids):
    name, labels, extension = spec
    query = case["query"]
    require(case["name"] == name and case["extension"] == query["extension"] == extension
            and case["occluders"] == list(labels) and case["sheet"] == name+"/main.png"
            and case["repeat"] is True and case["ready"] is True and case["restored"] is True
            and case["errors"] == (ERRORS if name == "clear" else {}), "场景、错误保护或恢复不符")
    require(query["size"] == [128, 128] and query["source"] == "EVALUATED" and query["triangles"] == 2
            and query["scope"] == ("VIEWPORT_OCCLUDERS" if labels else "VIEWPORT_SINGLE_MESH"),
            "投影范围或网格来源不符")
    matrix = _texture(query["texture"], name, extension)
    pixels = _png(folder/name/"main.png", 128, case["sha256"])
    summary = _image(pixels, labels, matrix, extension)
    visible = summary["visible"]
    expected = [dict(uid=ids[k], pixels=n) for k, n in summary["hidden"].items()]
    require(query["target_pixels"] == 4096 and query["covered_pixels"] == case["mask_count"] == visible
            and query["occluders"] == expected and query["occluded_pixels"] == 4096-visible
            and abs(query["coverage"]-visible/16384) < 1e-8, "目标覆盖、可见数量或遮挡归属异常")
    lod = 4. if name.startswith("coarse") else log2(2.5)
    if visible:
        require(dist(query["lod_range"], (lod, lod)) < 1e-5, "LOD 范围异常")
    else:
        require(query["lod_range"] is query["distance_range"] is query["minimum"] is query["maximum"] is None,
                "全遮挡仍报告可见层级或距离")
    samples = {tuple(p["pixel"]): p for p in query["samples"]}
    require(tuple(map(tuple, case["points"])) == POINTS and len(samples) == len(query["samples"]) == len(POINTS),
            "探针数量或坐标不符")
    uv_gap = slope_gap = lod_gap = 0.
    hits = 0
    for (x, y), rgb in zip(POINTS, case["rgb"], strict=True):
        i = 3*(y*128+x)
        sample, front = samples[x, y], _front(x, y, labels)
        require(list(pixels[i:i+3]) == rgb and sample["hit"] is (front == "target")
                and sample.get("occluder_uid") == ids.get(front), "探针成图或最近遮挡物不符")
        if not sample["hit"]:
            continue
        hits += 1
        uv = _coord(matrix, x, y)
        addressed = [_address(t, extension) for t in uv]
        dx, dy = ([row[k]/64 for row in matrix] for k in (0, 1))
        require(all(isfinite(v) for key in ("uv", "addressed_uv", "dx", "dy") for v in sample[key])
                and isfinite(sample["lod"]) and abs(sample["depth"]-4) < 1e-6
                and abs(sample["distance"]-hypot((x-63.5)/32, (y-63.5)/32, 4)) < 1e-5, "坐标或距离异常")
        uv_gap = max(uv_gap, dist(uv, sample["uv"]), dist(addressed, sample["addressed_uv"]))
        slope_gap = max(slope_gap, dist(dx, sample["dx"]), dist(dy, sample["dy"]))
        lod_gap = max(lod_gap, abs(sample["lod"]-lod))
    require(uv_gap < 1e-5 and slope_gap < 1e-6 and lod_gap < 1e-5, "映射坐标、未折回导数或层级异常")
    summary.update(hits=hits, max_uv_gap=uv_gap, max_slope_gap=slope_gap, max_lod_gap=lod_gap,
                   lod=query["lod_range"][0] if visible else None)
    return summary, pixels


def review(folder, receipt):
    """返回解析覆盖、实际图像和投影的差值。RGB8 色差按基础纹理的线性插值计算。"""
    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["restored"] is True
            and receipt["samples"] == 64 and receipt["device"] == "CPU" and receipt["image_size"] == [128, 128]
            and receipt["filter"] == "GAUSSIAN" and abs(receipt["filter_width"]-.01) < 1e-6, "实测环境不符")
    ids = receipt["mask_uids"]
    require(set(ids) == {"A", "B", "back", "full"} and len({receipt["target_uid"], *ids.values()}) == 5,
            "遮挡物身份不符")
    # 首次记录未保存原件 ID，只能复核图像及投影，不能据此宣称原件身份已核准。
    identities = "material_uid" in receipt or "image_uid" in receipt
    cases, images, peak = {}, {}, 0
    for spec, row in zip(CASES, receipt["cases"], strict=True):
        require(0 < row["peak_bytes"] >= peak and all(isfinite(row[k]) for k in ("elapsed_s", "query_s", "cpu_s"))
                and row["elapsed_s"] >= row["query_s"] > 0 and row["cpu_s"] >= 0, "性能记录不符")
        peak = row["peak_bytes"]
        if identities:
            trace = row["query"]["texture"]
            require(trace["material"]["uid"] == receipt["material_uid"] > 0
                    and trace["image"]["uid"] == receipt["image_uid"] > 0, "材质或图像原件身份不符")
        cases[spec[0]], images[spec[0]] = _case(folder, row, spec, ids)
    require(peak <= receipt["peak_bytes"], "峰值不符")
    require(images["clear"] == images["behind"] and
            len({images[k] for k in ("overlap", "extend", "mirror")}) == 3, "背后遮挡或寻址对照不符")
    require(max(abs(a-b) for a, b in zip(images["coarse"], images["coarse_local"])) <= 1
            and len({images[k] for k in ("coarse_local", "coarse_extend", "coarse_mirror")}) == 3, "大倍率对照不符")
    # 64 次采样时，黑白两端一次样本差对应约四个码值。单独记录靠近周期边缘的实测残差。
    require(all(row["max_direct_gap"] <= 1 and max(row["max_seam_gap"], row["max_footprint_gap"]) <= 4
                for row in cases.values()), "线性梯度与成图差异过大")
    return dict(cases=cases, probes=len(POINTS)*len(cases), hits=sum(c["hits"] for c in cases.values()),
                errors=ERRORS, restored=True, identity_verified=identities, peak_bytes=receipt["peak_bytes"])
