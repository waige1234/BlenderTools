"""独立复读 4×1 原图和实际渲染板，求固定位置的层间峰值。"""

from base64 import b64decode
from hashlib import sha256
import json
from math import atan2, degrees, isfinite, sqrt
from pathlib import Path
import zlib

if __package__:
    from .review_atlas_continuous import _error
    from .review_atlas_normal_board import _angle, _unit
    from .run_render_test import decode, require
else:
    from review_atlas_continuous import _error
    from review_atlas_normal_board import _angle, _unit
    from run_render_test import decode, require


COLORS = {
    "ao": ((255,)*3, (255,)*3, (0,)*3, (102,)*3),
    "normal": ((105, 249, 159), (105, 249, 159), (130, 56, 233), (115, 137, 254)),
}
# 两式的内部驻点不同，同时加入实测板。这里只比较同一探针的连续 LOD。
LEVELS = [0, 1/16, 1/8, 1/4, 3/8, 1/2, 1/(1+sqrt(5/8)), 1/(1+sqrt(9/32)), 3/4, 7/8, 15/16, 1]


def _source(folder, case, name):
    require(case["name"] == name and case["source"] == name+".png" and case["profile"] == name+".json"
            and case["color_space"] == ("RAW" if name == "ao" else "NORMAL") and case["synthetic"] is True
            and case["points"] == [[2.5, .5], [.5, .5]] and case["levels"] == LEVELS, "原图或采样配置异常")
    data = (folder/(name+".png")).read_bytes()
    pixels = bytes(decode(data, 4, 1))
    profile = json.loads((folder/(name+".json")).read_text(encoding="utf8"))
    stream = zlib.decompressobj()
    owners = stream.decompress(b64decode(profile["coverage"], validate=True), 5)
    require(stream.eof and not stream.unused_data and owners == bytes((1, 1, 1, 2))
            and profile["version"] == 1 and profile["size"] == [4, 1] and profile["margin_px"] == 0
            and sha256(owners).hexdigest() == profile["coverage_sha256"]
            and sha256(data).hexdigest() == case["sha256"] == profile["png_sha256"]
            and sha256(pixels).hexdigest() == profile["core_sha256"], "归属掩码或原图摘要不符")
    colors = tuple(tuple(pixels[i:i+3]) for i in range(0, 12, 3))
    require(colors == COLORS[name], "构造像素不符")
    return colors


def _probe(colors, t):
    """x=2.5。细层正中第三点，粗层左右 BOX 权重为 1/4、3/4，各均分给两个原像素。"""
    weights = (t/8, t/8, 1-5*t/8, 3*t/8)
    own = sum(weights[:3])
    full, isolated = [], []
    for channel in zip(*colors):
        terms = [w*c for w, c in zip(weights, channel, strict=True)]
        full.append(sum(terms))
        isolated.append(sum(terms[:3])/own)
    return full, isolated, own


def _analytic(name, t):
    """固定位置的闭式误差，仅适用于这两个构造样本。"""
    if name == "ao":
        # 完整灰度 102t，隔离灰度 63.75t/(1-3t/8)。导数仅在区间内的一个位置为零。
        return 38.25*t*(1-t)/(1-3*t/8)
    # 解包为有符号整数向量 A、B、C，满足 2A+3B=3C 且 |B|=|C|。
    # 两个待比较方向是 (1-t)B + a*t*C 和 (1-t)B + b*t*C，其中 a=3/4，b=3/8。
    # r=t/(1-t) 时，夹角正切正比于 r/(1+(a+b)*cos(phi)*r+a*b*r²)，
    # 唯一内部峰满足 r=1/sqrt(a*b)，phi 为 B 和 C 的夹角。
    cosine = 50541/64995
    sine = sqrt(1-cosine*cosine)
    dot = (1-t)**2+(9/8)*cosine*t*(1-t)+(9/32)*t*t
    return degrees(atan2((3/8)*sine*t*(1-t), dot))


def _case(folder, case, name, sheet, index):
    colors = _source(folder, case, name)
    normal = name == "normal"
    rows = []
    for offset, key in enumerate(("rgb", "reference_rgb", "error_rgb", "control_rgb")):
        y = 127-(16*(4*index+offset)+8)
        starts = [3*(y*192+16*i+8) for i in range(12)]
        row = [list(sheet[i:i+3]) for i in starts]
        require(row == case[key], "读数与实际渲染板不符")
        rows.append(row)
    require(all(r == g == b and r < 255 for row in rows[2:] for r, g, b in row), "误差通道异常或饱和")
    measured = [r*16/255 for r, _, _ in rows[2]]
    controls = [r*16/255 for r, _, _ in rows[3]]
    errors, weights, actual, reference = [], [], [], []
    max_rgb = 0.
    for i, t in enumerate(LEVELS):
        rgb, isolated, own = _probe(colors, t)
        weights.append(own)
        actual.append(rgb)
        reference.append(isolated)
        error = _angle(_unit(rgb), _unit(isolated)) if normal else _error(rgb, isolated)
        errors.append(error)
        require(abs(error-_analytic(name, t)) < 1e-10, "原像素加权值与解析误差不符")
        for value, row in ((rgb, rows[0]), (isolated, rows[1])):
            expected = [127.5*(1+c) for c in _unit(value)] if normal else value
            max_rgb = max(max_rgb, _error(expected, row[i]))
    peak_lod = 1/(1+sqrt(9/32 if normal else 5/8))
    peak_error = _analytic(name, peak_lod)
    peak_index = measured.index(max(measured))
    # 法线板用节点对归一化点积求反余弦。接近平行时可能保留一档角度读数。
    delta = _error(measured, errors)
    require(max_rgb <= 1 and delta <= 16/255 and max(controls) <= 16/255,
            f"完整图/参考图 {max_rgb}，误差板 {delta}，对照 {max(controls)}")
    require(max(errors[0], errors[-1]) < 1e-10 and max(measured[0], measured[-1]) <= 16/255
            and 0 < peak_index < len(LEVELS)-1 and LEVELS[peak_index] == peak_lod and max(measured) > 5,
            "未观察到两端看不到的内部峰")
    return dict(levels=LEVELS, theoretical_rgb=actual, theoretical_reference_rgb=reference,
                own_weights=weights, errors=errors, measured_errors=measured, control_errors=controls,
                peak_lod=peak_lod, peak_error=peak_error, measured_peak=max(measured),
                measured_peak_lod=LEVELS[peak_index], max_error_gap=delta, max_rgb_gap=max_rgb,
                unit="degrees" if normal else "RGB8")


def review(folder, receipt):
    """返回固定探针的解析峰与实测序列。每张图的量纲分别为灰度码值或度数。"""
    folder = Path(folder)
    require(receipt["ready"] is True and receipt["restored"] is True and receipt["pid"] > 0 and receipt["build"]
            and receipt["size"] == [4, 1] and receipt["filter"] == "TRILINEAR" and receipt["device"] == "CPU"
            and receipt["automatic_lod"] is False and receipt["sheet"] == "sheet/main.png"
            and receipt["error_span"] == 16 and len(receipt["cases"]) == 2, "实测环境或恢复证据异常")
    require(isfinite(receipt["elapsed_s"]) and receipt["elapsed_s"] > 0 and isfinite(receipt["cpu_s"])
            and receipt["cpu_s"] >= 0 and receipt["peak_bytes"] > 0, "耗时或峰值记录不符")
    data = (folder/"sheet"/"main.png").read_bytes()
    require(sha256(data).hexdigest() == receipt["sha256"], "渲染板摘要异常")
    sheet = decode(data, 192, 128)
    cases = {name: _case(folder, receipt["cases"][i], name, sheet, i)
             for i, name in enumerate(("ao", "normal"))}
    require(cases["ao"]["own_weights"] == cases["normal"]["own_weights"], "不同贴图归属权重不符")
    return dict(cases=cases, samples=48, tiles=96, automatic_lod=False, restored=True,
                peak_bytes=receipt["peak_bytes"])
