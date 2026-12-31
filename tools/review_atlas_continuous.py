"""独立复核 128² 梯形图集、显式两级混合及固定连续 UV 的 Cycles 测试板。"""

from base64 import b64decode
from hashlib import sha256
import json
from math import floor, isfinite
from pathlib import Path
import zlib

if __package__:
    from .run_render_test import decode, require
    from .review_atlas_samples import _measure, _read
else:
    from run_render_test import decode, require
    from review_atlas_samples import _measure, _read


def _png(path, size, digest=None):
    data = path.read_bytes()
    if digest is not None:
        require(sha256(data).hexdigest() == digest, "成图已改变")
    rgb = decode(data, size, size)
    return b"".join(rgb[y*size*3:(y+1)*size*3] for y in reversed(range(size)))


def _mask(gap, padding):
    """外轮廓的上下相邻行向内收缩，八邻域扩边的最外供体来自可达的最下面一行。"""
    mask = bytearray(128*128)
    for y in range(16-padding, 112+padding):
        low = max(16, y-padding)
        first = 16+(low-16+4)//8-padding
        for x in range(first, 48+padding):
            mask[y*128+x] = 1
        for x in range(48+gap-padding, 128-first):
            mask[y*128+x] = 2
    return mask


def _source(folder, case, name, margin):
    gap = margin*2+1
    require(case["name"] == name and case["source"] == name+".png" and case["profile"] == name+".json"
            and case["island_profile"] is None and case["gap"] == gap and case["margin_px"] == margin,
            "图集文件或参数不符")
    image = _png(folder/(name+".png"), 128, case["sha256"])
    profile = json.loads((folder/(name+".json")).read_text(encoding="utf8"))
    owners, padded = _mask(gap, 0), _mask(gap, margin)
    require(profile["version"] == 1 and profile["size"] == [128, 128] and profile["margin_px"] == margin
            and profile["png_sha256"] == case["sha256"] and case["edge_checked"] == owners.count(0)-padded.count(0),
            "图集覆盖回执不符")
    stream = zlib.decompressobj()
    mask = stream.decompress(b64decode(profile["coverage"], validate=True), 128*128+1)
    require(stream.eof and not stream.unused_data and mask == owners
            and sha256(mask).hexdigest() == profile["coverage_sha256"], "两件梯形核心位置不符")
    palette = (bytes(3), bytes((255, 0, 0)), bytes((0, 255, 0)))
    require(image == b"".join(palette[i] for i in padded), "图集内容或扩边颜色异常")
    core = b"".join(palette[i] for i in owners if i)
    require(sha256(core).hexdigest() == profile["core_sha256"], "图集核心摘要不符")
    return image, owners


def _box(image, step):
    return [sum(image[3*(128*j+i)+k] for i in range(x, x+step) for j in range(y, y+step))/(step*step)
            for y in range(0, 128, step) for x in range(0, 128, step) for k in range(3)]


def _sample(levels, x, y):
    """x、y 已是连续坐标。像素中心 i+0.5，不能再次加半个像素。"""
    rgb = [0., 0., 0.]
    for step, image in levels.items():
        side = 128//step
        u, v = x/step-.5, y/step-.5
        a, b = floor(u), floor(v)
        for i, wx in ((a, a+1-u), (a+1, u-a)):
            for j, wy in ((b, b+1-v), (b+1, v-b)):
                base = 3*(min(max(j, 0), side-1)*side+min(max(i, 0), side-1))
                for c in range(3):
                    rgb[c] += .5*wx*wy*image[base+c]
    return rgb


def _peaks(levels, owners):
    """本布局两层的双线性分段线都落在整数坐标，单位闭方格内的峰值出现在四角。

    这里只算像素方格上界。斜边穿过的像素可能只被几何覆盖一部分。
    """
    centers = corners = 0.
    vertices = set()
    for i, label in enumerate(owners):
        if not label:
            continue
        y, x = divmod(i, 128)
        centers = max(centers, _sample(levels, x+.5, y+.5)[2-label])
        vertices.update(((x, y, label), (x+1, y, label), (x, y+1, label), (x+1, y+1, label)))
    for x, y, label in vertices:
        corners = max(corners, _sample(levels, x, y)[2-label])
    return centers, corners


def _expected(gap):
    b = 48+gap
    xy = [[x, 64.5] for x in (47.5, 47.75, 47.9375, 47.984375, b+.5, b+.25, b+.0625, b+.015625)]
    for center, edge in ((47.5, 47.984375), (b+.5, b+.015625)):
        xy.extend([[center, 16.5], [edge, 16.015625], [center, 111.5], [edge, 111.984375]])
    xy.extend([[20.5, 48.5], [20.078125, 48.5], [107.5, 48.5], [107.921875, 48.5],
               [19.5, 43.5], [19.5, 43.984375], [108.5, 43.5], [108.5, 43.984375],
               [20.5, 44.5], [20.015625, 44.015625], [107.5, 44.5], [107.984375, 44.015625],
               [35.5, 64.5], [35.1875, 64.875], [92.5, 64.5], [92.8125, 64.875]])
    return xy


def _error(a, b):
    return max(abs(u-v) for u, v in zip(a, b, strict=True))


def _review_case(folder, case, sheet, name, index, margin):
    image, owners = _source(folder, case, name, margin)
    ideal, native = {}, {}
    max_mip = max_codec = max_filter = max_node = 0.
    require(len(case["native"]) == 2, "原生层级数量异常")
    for step in (4, 8):
        side = 128//step
        filename = f"{name}_{side}.png"
        saved = _png(folder/filename, side)
        ideal[step] = _box(image, step)
        values = native[step] = [v*255 for v in case["native"][filename]]
        require(len(values) == side*side*3 and all(isfinite(v) and -.001 <= v <= 255.001 for v in values),
                "原生缩小图浮点值异常")
        max_mip = max(max_mip, _error(ideal[step], values))
        max_codec = max(max_codec, _error(values, saved))
    points = _expected(case["gap"])
    require(case["points"] == points and len(case["rgb"]) == len(points), "连续坐标或板列数量错误")
    theory, centers, foreign, missing = [], [], [], []
    for j, (x, y) in enumerate(points):
        edge = 16+(y-16)/8
        label = owners[int(y)*128+int(x)]
        require((label == 1 and edge < x < 48) or (label == 2 and 48+case["gap"] < x < 128-edge),
                "探针不在对应的几何与核心像素内")
        expected = _sample(ideal, x, y)
        theory.append(expected)
        offset = 3*((16*(4*index+j//8)+8)*128+16*(j%8)+8)
        measured = list(sheet[offset:offset+3])
        require(measured == case["rgb"][j], "实际渲染板与回执不符")
        max_filter = max(max_filter, _error(expected, measured))
        max_node = max(max_node, _error(_sample(native, x, y), measured))
        foreign.append(measured[2-label])
        missing.append(max(0, 255-sum(measured)))
        if x%1 == y%1 == .5:
            centers.append(foreign[-1])
        if j >= 28:
            require(measured[label-1] == 255 and not foreign[-1] and not missing[-1], "内部阴性对照异常")
    require(max(max_mip, max_codec, max_filter, max_node) <= 1,
            f"缩放 {max_mip}，缩略图编码 {max_codec}，成图 {max_filter}，节点 {max_node}")
    center, cell = _peaks(ideal, owners)
    report = _measure(folder/(name+".png"), _read(folder/(name+".json")), [2.5],
                      filters=["TRILINEAR"], sample_domain="CONTINUOUS", probes=points)
    row, = report["results"]
    require(row["exact_color_peak"] and row["max_foreign_weight"]*255 == cell
            and [sample["actual"] for sample in row["samples"]] == theory
            and report["status"] == ("FAIL" if name == "tight" else "PASS"),
            "离线连续检测与独立 BOX 复核不一致")
    if name == "tight":
        require(max(foreign) > center > 0 and cell >= theory[3][1] > center and
                max(foreign) > max(centers) and max(missing) > 0, "未观察到中心低估或背景混入")
    else:
        require(not max(foreign) and not max(missing) and center == cell == 0, "宽边距对照异常")
    return dict(theoretical_rgb=theory, center_foreign_peak=center, cell_foreign_peak=cell,
                measured_center_peak=max(centers), measured_foreign_peak=max(foreign),
                measured_background_peak=max(missing), max_filter_error=max_filter,
                max_mip_error=max_mip, max_node_error=max_node, max_codec_error=max_codec,
                core_pixels=len(owners)-owners.count(0), edge_checked=case["edge_checked"])


def review(folder, receipt):
    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU" and receipt["size"] == 128
            and receipt["level"] == 2.5 and receipt["automatic_lod"] is False and receipt["color_space"] == "RAW"
            and receipt["restored"] is True and len(receipt["cases"]) == 2, "实测环境或恢复不符")
    render = receipt["render"]
    require(render["sheet"] == "sheet/main.png", "对照板路径不符")
    sheet = _png(folder/"sheet"/"main.png", 128, render["sha256"])
    peak = 0
    for row in (*receipt["cases"], render):
        # 短任务的进程 CPU 计时可能低于系统计时粒度，保留观测到的零值。
        require(row["restored"] is True and 0 < row["peak_bytes"] >= peak
                and isfinite(row["elapsed_s"]) and row["elapsed_s"] > 0
                and isfinite(row["cpu_s"]) and row["cpu_s"] >= 0,
                "性能或恢复记录不符")
        peak = row["peak_bytes"]
    require(peak <= receipt["peak_bytes"], "进程峰值不符")
    cases = {name: _review_case(folder, receipt["cases"][i], sheet, name, i, margin)
             for i, (name, margin) in enumerate((("tight", 4), ("safe", 12)))}
    return dict(cases=cases, samples=64, level=2.5, automatic_lod=False, peak_bytes=receipt["peak_bytes"],
                max_filter_error=max(row["max_filter_error"] for row in cases.values()), restored=True)
