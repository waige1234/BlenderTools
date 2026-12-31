"""用固定平面的解析交点和真实 RGB8 成图双重复核投影。只用于本组已知相机。"""

from hashlib import sha256
from math import cos, dist, hypot, isfinite, log2, radians, sin
from pathlib import Path

if __package__:
    from .run_render_test import decode, require
else:
    from run_render_test import decode, require


# 相机没有旋转或移轴，焦距恰为横向传感器宽度，正交宽度为 4。
SETUPS = (("near", "PERSP", 4, 0, 0), ("mid", "PERSP", 8, 0, 0), ("far", "PERSP", 16, 0, 0),
          ("ortho_near", "ORTHO", 4, 0, 0), ("ortho_far", "ORTHO", 16, 0, 0),
          ("cropped", "PERSP", 4, 0, -1.5), ("tilted", "PERSP", 4, 32, 0))


def _intersection(setup, x, y, *, extend=False):
    """光线与已知 2×2 平面求交。水平、竖直都按画面宽度换算；坐标原点在左下。"""
    _, kind, z, tilt, shift = setup
    w, h = (160, 96) if tilt else (128, 128)
    u, v = (x+.5-w/2)/w, (y+.5-h/2)/w
    a, b = cos(radians(tilt)), sin(radians(tilt))
    if kind == "PERSP":
        # X = shift + a*s = (z+b*s)*u，Y = t = (z+b*s)*v。
        s = (z*u-shift)/(a-b*u)
        depth = z+b*s
        t = depth*v
        ds = depth/(w*(a-b*u))
        dt, dy = b*v*ds, depth/w
    else:
        s, t = (4*u-shift)/a, 4*v
        depth = z+b*s
        ds, dt, dy = 4/(w*a), 0., 4/w
    if not extend and not (-1 <= s <= 1 and -1 <= t <= 1):
        return None
    uv = (.125+.375*(s+1)+.03125*(t+1), .1875-.0625*(s+1)+.28125*(t+1))
    dx = (.375*ds+.03125*dt, -.0625*ds+.28125*dt)
    dy = (.03125*dy, .28125*dy)
    # 直接用 2×2 矩阵的奇异值闭式。此样本贴图 128²，最大各向异性取 1。
    p, q = hypot(dx[0]+dy[1], dx[1]-dy[0]), hypot(dx[0]-dy[1], dx[1]+dy[0])
    major, minor = 64*(p+q), 64*abs(p-q)
    axis = 128*max(hypot(*dx), hypot(*dy))
    return dict(uv=uv, dx=dx, dy=dy, depth=depth, distance=hypot(shift+a*s, t, depth), major=major, minor=minor,
                lod=max(0., min(7., log2(major))), axis_lod=max(0., min(7., log2(axis))))


def _read(pixels, w, h, x, y):
    i = 3*((h-1-y)*w+x)
    return list(pixels[i:i+3])


def _image(pixels, setup, w, h):
    """蓝通道为前景权重。场景没有光源和世界底色，红绿通道直接读取 UV。"""
    covered = rendered = changed = partial = 0
    worst = 0.
    bins, levels, distances = [0]*8, [], []
    for y in range(h):
        for x in range(w):
            r, g, b = _read(pixels, w, h, x, y)
            point = _intersection(setup, x, y)
            covered += point is not None
            rendered += b >= 128
            changed += (point is not None) != (b >= 128)
            partial += 0 < b < 255
            if point:
                levels.append(point["lod"])
                distances.append(point["distance"])
                bins[int(point["lod"])] += 1
                u, v = point["uv"]
                worst = max(worst, abs(r-b*u), abs(g-b*v))
            elif b:
                # 亚像素落在边缘时，蓝通道还保留有限采样的覆盖权重。
                # 只接受确有平面经过的边界像素，另核对其预乘颜色，绝不计入中心覆盖。
                require(b < 128 and any(_intersection(setup, x+i, y+j) is not None
                                        for i in (-.5, .5) for j in (-.5, .5)), "几何范围外出现非零覆盖")
                u, v = _intersection(setup, x, y, extend=True)["uv"]
                worst = max(worst, abs(r-b*u), abs(g-b*v))
            else:
                require(not (r or g), "背景出现非零像素")
    require(covered == rendered and not changed and worst <= 1,
            f"解析覆盖 {covered}、渲染覆盖 {rendered}、掩码差 {changed}、UV 码值差 {worst}")
    return dict(covered_pixels=covered, rendered_pixels=rendered, mask_mismatch=changed, partial_pixels=partial,
                max_rgb_gap=worst,
                lod_range=[min(levels), max(levels)], distance_range=[min(distances), max(distances)],
                lod_floor_pixels=bins)


def _case(folder, setup, case):
    name, _, _, tilt, _ = setup
    w, h = (160, 96) if tilt else (128, 128)
    query = case["query"]
    require((case["name"], case["camera"], case["z"], case["tilt"], case["shift"]) == setup
            and case["sheet"] == name+"/main.png" and case["size"] == query["size"] == [w, h]
            and case["ready"] is True and case["repeat"] is True and case["restored"] is True,
            "相机、分辨率、复查或恢复记录不符")
    data = (folder/name/"main.png").read_bytes()
    require(sha256(data).hexdigest() == case["sha256"], "渲染文件已改变")
    pixels = decode(data, w, h)
    summary = _image(pixels, setup, w, h)
    require(query["covered_pixels"] == case["mask_count"] == summary["covered_pixels"]
            and abs(query["coverage"]-case["mask_count"]/(w*h)) < 1e-6, "投影覆盖数量或比例不符")
    require(query["scope"] == "VIEWPORT_SINGLE_MESH" and query["lod_floor_pixels"] == summary["lod_floor_pixels"]
            and dist(query["lod_range"], summary["lod_range"]) < 1e-4
            and dist(query["distance_range"], summary["distance_range"]) < 1e-4, "全图 LOD 分布或距离极值不符")
    for i, key in enumerate(("minimum", "maximum")):
        row = query[key]
        x, y = row["pixel"]
        point = _intersection(setup, x, y)
        require(0 <= x < w and 0 <= y < h and row["hit"] is True and point is not None
                and abs(row["lod"]-query["lod_range"][i]) < 1e-6
                and all(dist(row[k], point[k]) < 1e-5 for k in ("uv", "dx", "dy"))
                and all(abs(row[k]-point[k]) < 1e-4 for k in ("distance", "depth", "lod", "axis_lod")),
                "最小或最大 LOD 像素记录不符")
    probes = {tuple(sample["pixel"]): sample for sample in query["samples"]}
    offsets = ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1), (-6, 5), (6, -5),
               (-8, 0), (7, 0), (8, 0), (-9, 0), (-16, 0), (15, 0), (16, 0), (-17, 0),
               (-32, 0), (31, 0), (32, 0), (-33, 0), (-28, 14), (20, -16), (0, 31), (0, 32))
    expected = [[w//2+x, h//2+y] for x, y in offsets]+[[0, h//2], [1, 1], [w-2, h-2]]
    require(case["points"] == expected and len(probes) == len(expected) == len(query["samples"]),
            "探针坐标或数量不符")
    lods, depths = [], []
    uv_gap = slope_gap = distance_gap = lod_gap = rgb_gap = axis_gap = 0.
    for (x, y), color in zip(expected, case["rgb"], strict=True):
        sample = probes[x, y]
        expected_hit = _intersection(setup, x, y)
        require(color == _read(pixels, w, h, x, y) and sample["hit"] is (expected_hit is not None)
                and sample["hit"] == (color[2] >= 128), "命中或成图读数不符")
        if expected_hit is None:
            continue
        for key in ("uv", "dx", "dy"):
            require(len(sample[key]) == 2 and all(map(isfinite, sample[key])), "无效坐标或导数")
        require(all(isfinite(sample[k]) for k in ("lod", "depth", "distance")), "无效层级或距离")
        uv_gap = max(uv_gap, dist(sample["uv"], expected_hit["uv"]))
        rgb_gap = max(rgb_gap, *(abs(color[i]-sample["uv"][i]*color[2]) for i in range(2)))
        slope_gap = max(slope_gap, *(dist(sample[k], expected_hit[k]) for k in ("dx", "dy")))
        distance_gap = max(distance_gap, *(abs(sample[k]-expected_hit[k]) for k in ("depth", "distance")))
        lod_gap = max(lod_gap, abs(sample["lod"]-expected_hit["lod"]))
        require(all(abs(sample[k]-expected_hit[k]) < 1e-4 for k in ("axis_lod", "major", "minor")),
                "坐标轴 LOD 或纹理足迹长短轴不符")
        axis_gap = max(axis_gap, sample["lod"]-sample["axis_lod"])
        lods.append(sample["lod"])
        depths.append(sample["depth"])
    require(0 < len(lods) < len(expected) and uv_gap < 1e-5 and slope_gap < 1e-5 and rgb_gap <= 1
            and distance_gap < 1e-4 and lod_gap < 1e-4,
            f"{name}，UV {uv_gap}，导数 {slope_gap}，成图 {rgb_gap}，距离 {distance_gap}，LOD {lod_gap}")
    summary.update(coverage=query["coverage"], probes=len(expected), hits=len(lods),
                   center_lod=probes[w//2, h//2].get("lod"), min_lod=min(lods), max_lod=max(lods),
                   min_depth=min(depths), max_depth=max(depths), max_uv_gap=uv_gap,
                   max_slope_gap=slope_gap, max_distance_gap=distance_gap, max_lod_gap=lod_gap,
                   max_probe_rgb_gap=rgb_gap, max_axis_lod_difference=axis_gap)
    return summary, pixels


def review(folder, receipt):
    """复读每张成图与探针。返回各视角的覆盖、实测导数及预测偏差摘要。"""
    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU"
            and receipt["restored"] is True and receipt["polygons"] == [1, 2] and receipt["image_size"] == [128, 128]
            and receipt["anisotropy"] == 1 and receipt["filter"] == "GAUSSIAN"
            and abs(receipt["filter_width"]-.01) < 1e-6 and receipt["samples"] == 16
            and receipt["percentage"] == 50, "工厂后台、求值网格或渲染设置不符")
    cases, images, peak = {}, {}, 0
    for setup, row in zip(SETUPS, receipt["cases"], strict=True):
        require(0 < row["peak_bytes"] >= peak and isfinite(row["query_s"]) and isfinite(row["elapsed_s"])
                and row["elapsed_s"] >= row["query_s"] > 0 and isfinite(row["cpu_s"]) and row["cpu_s"] >= 0,
                "性能或内存记录不符")
        peak = row["peak_bytes"]
        cases[setup[0]], images[setup[0]] = _case(folder, setup, row)
    require(peak <= receipt["peak_bytes"], "进程峰值异常")
    require(images["ortho_near"] == images["ortho_far"] and
            abs(cases["ortho_near"]["center_lod"]-cases["ortho_far"]["center_lod"]) < 1e-5,
            "正交移动不应改变本平面的成图和像素密度")
    for a, b in (("near", "mid"), ("mid", "far")):
        require(cases[a]["rendered_pixels"] == cases[b]["rendered_pixels"]*4
                and abs(cases[b]["center_lod"]-cases[a]["center_lod"]-1) < 1e-5, "透视距离倍增对照异常")
    require(cases["tilted"]["max_lod"]-cases["tilted"]["min_lod"] > .1, "斜面探针没有层级差异")
    return dict(cases=cases, probes=sum(row["probes"] for row in cases.values()),
                hits=sum(row["hits"] for row in cases.values()), orthographic_identical=True,
                peak_bytes=receipt["peak_bytes"], restored=True)
