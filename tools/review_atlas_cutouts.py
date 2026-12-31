"""独立核算透明裁切、实例投影、动画映射、探针和 Cycles RGB8 成图。"""

from math import cos, dist, hypot, isfinite, log2, pi, sin
from pathlib import Path

if __package__:
    from .review_atlas_visibility import POINTS, _address, _coord, _linear, _png, require
else:
    from review_atlas_visibility import POINTS, _address, _coord, _linear, _png, require


STACK = ("A", "C", "back")
CASES = (("clear", 3, (), 1.), ("faint", 3, ("A",), .4), ("half", 3, ("A",), .7),
         ("single", 3, ("A",), 1.), ("spread", 3, ("A", "B"), 1.),
         ("overlap", 3, STACK, 1.), ("reverse", 3, STACK[::-1], 1.), ("full", 3, ("full",), 1.),
         ("start", 1, STACK, 1.), ("turn", 2, STACK, 1.), ("subframe", 2.5, STACK, 1.),
         ("return", 1, STACK, 1.), ("target", 3, (), 1.))
ERRORS = dict(dynamic="DYNAMIC_MAPPING", source="INVALID_ARGUMENT", duplicate="INVALID_ARGUMENT", mask="NOT_FOUND")
# 各帧局部参数，2.5 为第 2、3 帧的逐通道中点，旋转角度先插值再组矩阵。
KEYS = {1: (1., 1., 0., 0., 0.), 2: (1.25, .75, pi/6, .125, -.25),
        2.5: (4.625, .875, pi/12, .5478515625, -.109375), 3: (8., 1., 0., .970703125, .03125)}


def _matrix(frame):
    sx, sy, angle, u, v = KEYS[frame]
    return ((sx*cos(angle), -sy*sin(angle), u), (sx*sin(angle), sy*cos(angle), v))


def _keep(i, j, opacity):
    return (0., .25, .625, 1.)[(i+j) % 4]*opacity > .5


def _front(x, y, labels, opacity, cut_target):
    if not (32 <= x < 96 and 32 <= y < 96):
        return None
    if cut_target and not _keep((x-32)//16, (y-32)//16, opacity):
        return None
    if "full" in labels:
        return "full"
    # 最近的 C 优先。A、B 在同一深度，互不相交。后方实例仍测试透明度，但不会挡住目标。
    for key, a, b in (("C", 48, 48), ("A", 32, 32), ("B", 64, 48)):
        if key in labels and a <= x < a+32 and b <= y < b+48 and _keep((x-a)//8, (y-b)//12, opacity):
            return key
    return "target"


def _image(pixels, matrix, labels, opacity, cut_target):
    hidden = dict.fromkeys(labels, 0)
    visible = over = over_four = 0
    counts = [0]*3
    gaps = [0.]*3
    worst = None
    for y in range(128):
        for x in range(128):
            owner = _front(x, y, labels, opacity, cut_target)
            i = 3*(128*y+x)
            actual = pixels[i:i+3]
            if owner != "target":
                require(actual == bytes(3), "背景、裁切孔或遮挡物应为黑色")
                if owner:
                    hidden[owner] += 1
                continue
            require(actual[2] == 255, "目标蓝色覆盖不符")
            visible += 1
            for k, t in enumerate(_coord(matrix, x, y)):
                expected = 255*_linear(t, "REPEAT")
                gap = abs(expected-actual[k])
                # 0 普通区域，1 中心双线性核跨周期，2 像素覆盖范围可能跨周期。
                radius = (abs(matrix[k][0])+abs(matrix[k][1]))/128
                edge = abs(t-round(t))
                group = 1 if edge <= .5/128 else 2 if edge <= .5/128+radius else 0
                counts[group] += 1
                gaps[group] = max(gaps[group], gap)
                over += gap > 1
                over_four += gap > 4
                if worst is None or gap > worst["gap"]:
                    worst = dict(pixel=[x, y], channel=k, expected=expected, actual=actual[k], gap=gap)
    return dict(visible=visible, hidden=hidden, seam_channels=counts[1], footprint_channels=counts[2],
                max_direct_gap=gaps[0], max_seam_gap=gaps[1], max_footprint_gap=gaps[2],
                channels_over_one=over, channels_over_four=over_four, worst=worst)


def _mapping(trace, frame, receipt):
    require(trace["material"]["uid"] == receipt["material_uid"] and trace["image"]["uid"] == receipt["image_uid"]
            and trace["image"]["size"] == [128, 128] and trace["image"]["source"] == "GENERATED"
            and trace["node"] == trace["layer"] == "Atlas" and trace["path"] == [] and trace["slot"] == 0
            and trace["projection"] == "FLAT" and trace["extension"] == "REPEAT" and trace["interpolation"] == "Linear"
            and trace["cycles_connection"] == "POSSIBLE", "图集源、材质槽或混合分支不符")
    require(trace["dynamic"] is True and any(a["owner"] == "NODE_TREE" and a["action"] is True and a["path"] == []
                                            for a in trace["animation"]), "未读取当前节点树动画")
    uv, mapping, image = trace["steps"]
    require(uv["type"] in ("UVMAP", "UV_MAP") and uv["identifier"] == "UV" and uv["layer"] == "Atlas"
            and mapping["type"] == "MAPPING" and mapping["vector_type"] == "POINT"
            and image["type"] == "TEX_IMAGE" and image["node"] == "Atlas"
            and all(step["path"] == [] for step in trace["steps"]), "动态映射链不符")
    matrix = _matrix(frame)
    sx, sy, angle, u, v = KEYS[frame]
    require(dist(mapping["scale"], (sx, sy, 1)) < 1e-6 and dist(mapping["rotation"], (0, 0, angle)) < 1e-6
            and dist(mapping["location"], (u, v, 0)) < 1e-6
            and all(dist(a, b) < 1e-6 for a, b in zip(matrix, trace["matrix"], strict=True)), "动态映射参数不符")
    return matrix


def _cutouts(cuts, labels, opacity, cut_target, receipt):
    if not cut_target and (not labels or "full" in labels):
        require(cuts == [], "多余的裁切规则")
        return 0, 0
    source = receipt["target_uid" if cut_target else "source_uid"]
    tested = 4096 if cut_target else len(labels)*1536
    discarded = tested*{.4: 4, .7: 3, 1.: 2}[opacity]//4
    require(len(cuts) == 1 and cuts[0]["uid"] == source and cuts[0]["slot"] == 0
            and cuts[0]["opacity"] == opacity and cuts[0]["threshold"] == .5
            and cuts[0]["tested_fragments"] == tested and cuts[0]["discarded_fragments"] == discarded,
            "裁切源、阈值或深度测试前的片元统计不符")
    trace = cuts[0]["texture"]
    require(trace["image"]["uid"] == receipt["mask_image_uid"] and trace["image"]["size"] == [4, 4]
            and trace["extension"] == "EXTEND" and trace["interpolation"] == "Closest"
            and trace["node"] == "Cutout" and trace["layer"] == "Atlas" and trace["slot"] == 0 and trace["path"] == []
            and trace["matrix"] == [[1, 0, 0], [0, 1, 0]], "掩码源、过滤方式或独立 UV 不符")
    if cut_target:
        require(trace["dynamic"] is True and trace["animation"] and trace["material"]["uid"] == receipt["material_uid"],
                "目标掩码没有核准动画材质")
    return tested, discarded


def _instances(rows, hidden, ids, source):
    instances = {}
    require(len(rows) == len(hidden), "遮挡物数量不符")
    for row, (key, count) in zip(rows, hidden.items()):
        require(row["uid"] == ids[key] and row["pixels"] == count, "遮挡物归属或像素数不符")
        if key == "full":
            require(row == dict(uid=ids[key], pixels=count), "普通物体不应带实例身份")
        else:
            pid = row["persistent_id"]
            require(row["parent_uid"] == ids[key] and row["source_uid"] == source
                    and pid and all(type(v) is int for v in pid), "实例宿主、源或持久 ID 不符")
            instances[key] = dict(parent_uid=ids[key], source_uid=source, persistent_id=pid)
    return instances


def _probes(case, pixels, matrix, instances, ids, lod):
    query = case["query"]
    require(tuple(map(tuple, case["points"])) == POINTS, "探针坐标不符")
    hits = 0
    uv_gap = slope_gap = lod_gap = 0.
    dx, dy = ([row[i]/64 for row in matrix] for i in range(2))
    for (x, y), sample, rgb in zip(POINTS, query["samples"], case["rgb"], strict=True):
        front = _front(x, y, case["occluders"], case["opacity"], case["cut_target"])
        i = 3*(128*y+x)
        require(sample["pixel"] == [x, y] and list(pixels[i:i+3]) == rgb and sample["hit"] is (front == "target")
                and sample.get("occluder_uid") == ids.get(front) and sample.get("instance") == instances.get(front),
                "探针成图或最近遮挡实例不符")
        if not sample["hit"]:
            continue
        hits += 1
        uv = _coord(matrix, x, y)
        require(all(isfinite(v) for key in ("uv", "addressed_uv", "dx", "dy") for v in sample[key])
                and isfinite(sample["lod"]) and abs(sample["depth"]-4) < 1e-6
                and abs(sample["distance"]-hypot((x-63.5)/32, (y-63.5)/32, 4)) < 1e-5, "探针坐标或距离异常")
        uv_gap = max(uv_gap, dist(uv, sample["uv"]), dist([_address(t, "REPEAT") for t in uv], sample["addressed_uv"]))
        slope_gap = max(slope_gap, dist(dx, sample["dx"]), dist(dy, sample["dy"]))
        lod_gap = max(lod_gap, abs(sample["lod"]-lod))
    require(uv_gap < 1e-5 and slope_gap < 1e-6 and lod_gap < 1e-5, "探针动态坐标、屏幕导数或层级异常")
    return dict(hits=hits, max_uv_gap=uv_gap, max_slope_gap=slope_gap, max_lod_gap=lod_gap)


def _case(folder, case, spec, receipt):
    name, frame, labels, opacity = spec
    cut_target = name == "target"
    query = case["query"]
    require(case["name"] == name and case["sheet"] == name+"/main.png" and case["sha256"]
            and case["frame"] == frame and query["frame"] == int(frame) and query["subframe"] == frame % 1
            and case["method"] == ("NATIVE_SUBFRAME" if frame % 1 else "RENDER_STILL")
            and case["samples"] == (256 if frame % 1 else 64) and case["occluders"] == list(labels)
            and case["cut_target"] is cut_target and case["opacity"] == opacity
            and case["repeat"] is True and case["ready"] is True and case["restored"] is True
            and case["errors"] == (ERRORS if name == "clear" else {}), "样例参数、错误拒绝或恢复记录不符")
    require(query["object"]["uid"] == receipt["target_uid"] and query["source"] == "EVALUATED"
            and query["size"] == query["image_size"] == [128, 128] and query["triangles"] == 2
            and query["anisotropy"] == 1 and query["extension"] == case["extension"] == "REPEAT"
            and query["scope"] == ("VIEWPORT_OCCLUDERS" if labels else "VIEWPORT_SINGLE_MESH"), "求值范围不符")
    matrix = _mapping(query["texture"], frame, receipt)
    tested, discarded = _cutouts(query["cutouts"], labels, opacity, cut_target, receipt)
    pixels = _png(folder/name/"main.png", 128, case["sha256"])
    summary = _image(pixels, matrix, labels, opacity, cut_target)
    visible = summary["visible"]
    total = 2048 if cut_target else 4096
    require(query["target_pixels"] == total and query["covered_pixels"] == case["mask_count"] == visible
            and query["occluded_pixels"] == total-visible and abs(query["coverage"]-visible/16384) < 1e-8,
            "目标覆盖或裁切后可见数量异常")
    lod = log2(2*max(KEYS[frame][:2]))
    if visible:
        require(dist(query["lod_range"], (lod, lod)) < 1e-5, "LOD 范围异常")
    else:
        require(query["lod_range"] is query["distance_range"] is query["minimum"] is query["maximum"] is None,
                "全遮挡仍报告层级或距离")
    ids = receipt["mask_uids"]
    instances = _instances(query["occluders"], summary["hidden"], ids, receipt["source_uid"])
    summary.update(_probes(case, pixels, matrix, instances, ids, lod))
    summary.update(lod=query["lod_range"][0] if visible else None, tested=tested, discarded=discarded,
                   samples=case["samples"], method=case["method"])
    return summary, pixels


def review(folder, receipt):
    """复读全部成图与探针。RGB8 按最近遮挡剔除后，与基础层双线性梯度逐通道比较。"""
    require(receipt["pid"] > 0 and receipt["version"] and receipt["build"] and receipt["restored"] is True
            and receipt["samples"] == 64 and receipt["device"] == "CPU" and receipt["image_size"] == [128, 128]
            and receipt["filter"] == "GAUSSIAN" and abs(receipt["filter_width"]-.01) < 1e-6, "环境或恢复不符")
    ids = receipt["mask_uids"]
    uids = [*ids.values(), *(receipt[k+"_uid"] for k in ("source", "target", "image", "material", "mask_image"))]
    require(set(ids) == {"A", "B", "C", "back", "full"} and len(set(uids)) == len(uids)
            and all(type(uid) is int and uid > 0 for uid in uids), "实例、源对象或贴图身份不符")
    cases, images, peak = {}, {}, 0
    for spec, case in zip(CASES, receipt["cases"], strict=True):
        require(0 < case["peak_bytes"] >= peak and all(isfinite(case[k]) for k in ("elapsed_s", "query_s", "cpu_s"))
                and case["elapsed_s"] >= case["query_s"] > 0 and case["cpu_s"] >= 0, "性能记录不符")
        peak = case["peak_bytes"]
        cases[spec[0]], images[spec[0]] = _case(Path(folder), case, spec, receipt)
    require(peak <= receipt["peak_bytes"], "峰值记录不符")
    require(images["clear"] == images["faint"] and images["overlap"] == images["reverse"]
            and images["start"] == images["return"]
            and len({images[k] for k in ("start", "turn", "subframe", "overlap")}) == 4,
            "透明孔、实例顺序、帧间变化或回帧对照异常")
    require(all(c["max_direct_gap"] <= 1 and max(c["max_seam_gap"], c["max_footprint_gap"]) <= 4
                for c in cases.values()), "线性梯度与成图差异过大")
    return dict(cases=cases, probes=len(POINTS)*len(cases), hits=sum(c["hits"] for c in cases.values()),
                errors=ERRORS, restored=True, identity_verified=True, peak_bytes=receipt["peak_bytes"])
