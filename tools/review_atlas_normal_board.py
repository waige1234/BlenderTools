"""独立复核连续法线测试。直接从基础 RGB8、解析矩形边距和原始像素权重计算夹角。"""

from base64 import b64decode
from hashlib import sha256
import json
from math import asin, degrees, dist, hypot, isfinite
from pathlib import Path
import zlib

if __package__:
    from .review_atlas_continuous import _error, _png
    from .review_atlas_textures import _probe
    from .run_render_test import decode, require
else:
    from review_atlas_continuous import _error, _png
    from review_atlas_textures import _probe
    from run_render_test import decode, require


def _source(folder, case, name, margin):
    gap = 2*margin+1
    require(case["name"] == name and case["source"] == name+".png" and case["profile"] == name+".json"
            and case["synthetic"] is True and case["gap"] == gap and case["margin_px"] == margin,
            "构造法线图参数异常")
    pixels = _png(folder/(name+".png"), 128, case["sha256"])
    profile = json.loads((folder/(name+".json")).read_text(encoding="utf8"))
    core, padded = bytearray(128**2), bytearray(128**2)
    # 同距供体按行序取最左下方的核心像素。两个矩形各有唯一归属。
    for member, lo, hi in ((1, 16, 48), (2, 48+gap, 112)):
        for y in range(16-margin, 112+margin):
            for x in range(lo-margin, hi+margin):
                r = max(0, lo-x, x-hi+1, 16-y, y-111)
                u, v = max(lo, x-r), max(16, y-r)
                i = y*128+x
                padded[i] = member
                if not r:
                    core[i] = member
                vector = (u-lo-16, (94+v)*(3-2*member), 140)
                norm = hypot(*vector)
                expected = bytes(round(127.5*(1+c/norm)) for c in vector)
                require(pixels[3*i:3*i+3] == expected, "核心坡向或扩边供体不符")
    require(all(pixels[3*i:3*i+3] == bytes((128, 128, 255)) for i, owner in enumerate(padded) if not owner),
            "法线空白区被修改")
    require(profile["version"] == 1 and profile["size"] == [128, 128] and profile["margin_px"] == margin
            and profile["png_sha256"] == case["sha256"] and case["edge_checked"] == core.count(0)-padded.count(0),
            "图集尺寸、摘要或边距数量不符")
    stream = zlib.decompressobj()
    owners = stream.decompress(b64decode(profile["coverage"], validate=True), 128*128+1)
    rgb = b"".join(pixels[3*i:3*i+3] for i, owner in enumerate(core) if owner)
    require(stream.eof and not stream.unused_data and owners == core
            and sha256(owners).hexdigest() == profile["coverage_sha256"]
            and sha256(rgb).hexdigest() == profile["core_sha256"], "核心掩码或像素不符")
    return pixels, padded


def _unit(rgb):
    vector = [c-127.5 for c in rgb]
    length = hypot(*vector)
    require(length > hypot(.5, .5, .5), "方向落在 RGB8 舍入不确定区")
    return [v/length for v in vector]


def _angle(a, b):
    """从单位球弦长计算夹角，独立于节点的反余弦。"""
    return degrees(2*asin(min(1., dist(a, b)/2)))


def _angles(rgb, reference):
    normal, isolated = _unit(rgb), _unit(reference)
    flipped = [normal[0], -normal[1], normal[2]]
    return _angle(normal, isolated), _angle(flipped, isolated), _angle(flipped, normal)


def _read(sheet, row, col):
    p = 3*((16*row+8)*128+16*col+8)
    return list(sheet[p:p+3])


def _case(folder, case, normals, angles, name, margin, index):
    pixels, padded = _source(folder, case, name, margin)
    b = 49+2*margin
    points = [[47.5, 64.5], [47.75, 64.5], [47.984375, 64.5], [47.984375, 65.125],
              [47.984375, 111.984375], [47.125, 16.0625], [16.015625, 88.25], [35.1875, 64.875],
              [b+.5, 64.5], [b+.25, 64.5], [b+.015625, 64.5], [b+.015625, 65.125],
              [b+.015625, 111.984375], [b+.875, 16.0625], [111.984375, 88.25], [92.8125, 64.875]]
    require(case["points"] == points and all(len(case[k]) == 16 for k in ("rgb", "reference_rgb", "angle_rgb")),
            "连续坐标或板格数量不符")
    rgb, ref, weights, theoretical, measured = [], [], [], [], []
    normal_error = 0.
    for i, (x, y) in enumerate(points):
        row, col = divmod(i, 8)
        value, isolated, weight = _probe(pixels, padded, x, y)
        rgb.append(value)
        ref.append(isolated)
        weights.append(weight)
        for offset, key, filtered in ((0, "rgb", value), (2, "reference_rgb", isolated)):
            color = _read(normals, index*4+offset+row, col)
            require(color == case[key][i], "法线板与实际记录不符")
            packed = [127.5*(1+c) for c in _unit(filtered)]
            normal_error = max(normal_error, _error(packed, color))
        color = _read(angles, index*2+row, col)
        require(color == case["angle_rgb"][i] and color[0] < 255, "角度板不符或超出过滤量程")
        theoretical.append(_angles(value, isolated))
        measured.append([c*span/255 for c, span in zip(color, (30, 180, 180))])
    error, flipped, convention = map(list, zip(*theoretical))
    observed, observed_flip, observed_convention = map(list, zip(*measured))
    delta = _error(error, observed)
    flip_delta = _error(flipped, observed_flip)
    convention_delta = _error(convention, observed_convention)
    require(normal_error <= 1 and delta <= 30/255 and max(flip_delta, convention_delta) <= 180/255,
            f"方向编码 {normal_error}，过滤角 {delta}，翻转 {flip_delta}，约定 {convention_delta}")
    require(all(weights[i] == 1 and error[i] == observed[i] == 0 for i in (7, 15))
            and min(observed_convention) > 45, "内部或 Y 约定对照异常")
    if name == "tight":
        require(min(observed[2], observed[10]) > 3 and observed[2] > observed[0] and
                max(error) > 5, "缺少近边梯度或真实方向差")
    else:
        require(min(weights) == 1 and max(error) == max(observed) == 0, "宽边距对照异常")
    return dict(theoretical_rgb=rgb, theoretical_reference_rgb=ref, own_weights=weights,
                degrees=error, flipped_degrees=flipped, convention_degrees=convention,
                measured_degrees=observed, measured_flipped_degrees=observed_flip,
                measured_convention_degrees=observed_convention, max_normal_error=normal_error,
                max_angle_error=delta, max_flipped_error=flip_delta, max_convention_error=convention_delta,
                peak_measured=max(observed), peak_theoretical=max(error))


def review(folder, receipt):
    """返回两张图的未量化过滤颜色及三个角度序列，顺序与各图的 16 个探针一致。"""
    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU" and receipt["size"] == 128
            and receipt["level"] == 2.5 and receipt["automatic_lod"] is False and receipt["color_space"] == "NORMAL"
            and receipt["normal_y"] == "POS_Y" and receipt["angle_scales"] == [30, 180, 180]
            and receipt["restored"] is True and len(receipt["cases"]) == 2, "实测配置或恢复不符")
    peak = 0
    for row in (*receipt["cases"], receipt["normals"], receipt["angles"]):
        require(0 < row["peak_bytes"] >= peak and isfinite(row["elapsed_s"]) and row["elapsed_s"] > 0
                and isfinite(row["cpu_s"]) and row["cpu_s"] >= 0, "性能记录不符")
        peak = row["peak_bytes"]
    require(peak <= receipt["peak_bytes"], "进程峰值异常")
    for kind in ("normals", "angles"):
        row = receipt[kind]
        require(row["sheet"] == kind+"/main.png" and row["ready"] is True and row["restored"] is True,
                "渲染板路径、预检或恢复不符")
    normals = _png(folder/"normals"/"main.png", 128, receipt["normals"]["sha256"])
    data = (folder/"angles"/"main.png").read_bytes()
    require(sha256(data).hexdigest() == receipt["angles"]["sha256"], "角度板文件已改变")
    raw = decode(data, 128, 64)
    angles = b"".join(raw[y*384:(y+1)*384] for y in reversed(range(64)))
    cases = {name: _case(folder, receipt["cases"][i], normals, angles, name, margin, i)
             for i, (name, margin) in enumerate((("tight", 4), ("safe", 12)))}
    return dict(cases=cases, samples=32, tiles=96, level=2.5, automatic_lod=False,
                synthetic=True, peak_bytes=receipt["peak_bytes"], restored=True)
