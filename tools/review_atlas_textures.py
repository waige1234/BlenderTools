"""独立核对构造的渐变与棋盘图集、连续参考色、Cycles 测试板和恢复。"""

from base64 import b64decode
from hashlib import sha256
import json
from math import floor, isfinite
from pathlib import Path
import zlib

if __package__:
    from .review_atlas_continuous import _png, _error
    from .run_render_test import require
else:
    from review_atlas_continuous import _png, _error
    from run_render_test import require


def _layout():
    """矩形的切比雪夫距离相同时，先到达的供体是最下行的最左像素。"""
    owners, padded, donors = bytearray(128**2), bytearray(128**2), {}
    for member, lo, hi in ((1, 16, 48), (2, 57, 112)):
        for y in range(12, 116):
            for x in range(lo-4, hi+4):
                r = max(0, lo-x, x-hi+1, 16-y, y-111)
                i = y*128+x
                padded[i] = member
                if r:
                    donors[i] = max(16, y-r)*128+max(lo, x-r)
                else:
                    owners[i] = member
    return owners, padded, donors


def _verify_source(folder, case, name):
    require(case["name"] == name and case["source"] == name+".png" and case["profile"] == name+".json"
            and case["synthetic"] is True and case["margin_px"] == 4 and case["gap"] == 9,
            "非恒色图集的输入记录不符")
    pixels = _png(folder/(name+".png"), 128, case["sha256"])
    owners, padded, donors = _layout()
    profile = json.loads((folder/(name+".json")).read_text(encoding="utf8"))
    stream = zlib.decompressobj()
    coverage = stream.decompress(b64decode(profile["coverage"], validate=True), 128**2+1)
    require(profile["version"] == 1 and profile["margin_px"] == 4 and profile["size"] == [128, 128]
            and stream.eof and not stream.unused_data and coverage == owners
            and sha256(owners).hexdigest() == profile["coverage_sha256"] and profile["png_sha256"] == case["sha256"]
            and case["edge_checked"] == len(donors), "几何覆盖、边距或 PNG 摘要不符")
    core = sha256()
    for i, label in enumerate(owners):
        color = pixels[3*i:3*i+3]
        if label:
            y, x = divmod(i, 128)
            if name == "gradient":
                target = (2*(x+75), 4+(y//2), y*2) if label == 1 else (x-52, 250-(y//2), 240-y)
            else:
                colors = (((120, 136, 108), (144, 112, 132)), ((132, 120, 140), (108, 144, 116)))
                target = colors[label-1][(x//3+y//3)%2]
            require(color == bytes(target), "构造图案与核心像素不符")
            core.update(color)
        elif i in donors:
            j = 3*donors[i]
            require(color == pixels[j:j+3], "边距与独立重算的供体颜色不符")
        else:
            require(color == bytes(3), "空白被修改")
    require(core.hexdigest() == profile["core_sha256"], "核心色摘要不符")
    return pixels, padded


def _axis(x, step):
    """将相邻两块的线性权重直接分配给原始像素。本板探针距图界足够远。"""
    start = floor(x/step-.5)*step
    require(0 <= start and start+2*step <= 128, "探针超出本板范围")
    return [(i, (1-abs(x/step-(i//step+.5)))/step) for i in range(start, start+2*step)]


def _probe(pixels, padded, x, y):
    label = padded[int(y)*128+int(x)]
    require(label, "探针没有归属")
    total, owned = [0.]*3, [0.]*3
    weight = 0.
    for step in (4, 8):
        horizontal = _axis(x, step)
        for j, wy in _axis(y, step):
            for i, wx in horizontal:
                k = j*128+i
                w = wx*wy*.5
                ours = padded[k] == label
                if ours:
                    weight += w
                for c in range(3):
                    v = w*pixels[3*k+c]
                    total[c] += v
                    if ours:
                        owned[c] += v
    require(0 < weight <= 1, "本归属过滤权重异常")
    return total, [v/weight for v in owned], weight


def _case(folder, sheet, case, name, index):
    pixels, padded = _verify_source(folder, case, name)
    points = [[47.5, 64.5], [47.75, 64.5], [47.984375, 64.5], [47.984375, 65.125],
              [47.984375, 111.984375], [47.125, 16.0625], [16.015625, 88.25], [35.1875, 64.875],
              [57.5, 64.5], [57.25, 64.5], [57.015625, 64.5], [57.015625, 65.125],
              [57.015625, 111.984375], [57.875, 16.0625], [111.984375, 88.25], [92.8125, 64.875]]
    require(case["points"] == points and len(case["rgb"]) == len(case["reference_rgb"]) == len(points),
            "连续位置或板格数量不符")
    actual, isolated, weights, errors, measured = [], [], [], [], []
    target_gap = reference_gap = 0.
    for i, (x, y) in enumerate(points):
        for offset, key in ((0, "rgb"), (2, "reference_rgb")):
            p = 3*((16*(index*4+offset+i//8)+8)*128+(i%8)*16+8)
            require(list(sheet[p:p+3]) == case[key][i], "实测读数与渲染板不符")
        value, reference, weight = _probe(pixels, padded, x, y)
        actual.append(value)
        isolated.append(reference)
        weights.append(weight)
        errors.append(_error(value, reference))
        measured.append(_error(case["rgb"][i], case["reference_rgb"][i]))
        target_gap = max(target_gap, _error(case["rgb"][i], value))
        reference_gap = max(reference_gap, _error(case["reference_rgb"][i], reference))
    require(max(target_gap, reference_gap) <= 1 and _error(measured, errors) <= 1,
            f"成图与参考不符，完整图 {target_gap}，隔离图 {reference_gap}")
    require(all(weights[i] == 1 and errors[i] == measured[i] == 0 for i in (7, 15)) and
            all(0 < weights[i] < 1 and measured[i] > 0 for i in (2, 10)), "内部或近边对照异常")
    return dict(theoretical_rgb=actual, theoretical_reference_rgb=isolated, own_weights=weights,
                errors=errors, measured_errors=measured, max_filter_error=target_gap,
                max_reference_error=reference_gap, max_delta_error=_error(measured, errors),
                peak_measured=max(measured), peak_theoretical=max(errors))


def review(folder, receipt):
    """按文件名给出两套浮点 RGB8 码值与最大通道差，顺序与回执的连续探针一致。"""
    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU" and receipt["size"] == 128
            and receipt["level"] == 2.5 and receipt["color_space"] == "RAW" and receipt["automatic_lod"] is False
            and receipt["restored"] is True and len(receipt["cases"]) == 2, "板参数或恢复证据不符")
    render = receipt["render"]
    require(render["restored"] is True and render["sheet"] == "sheet/main.png", "渲染未恢复或板路径不符")
    peak = 0
    for row in (*receipt["cases"], render):
        require(0 < row["peak_bytes"] >= peak and isfinite(row["elapsed_s"]) and row["elapsed_s"] > 0
                and isfinite(row["cpu_s"]) and row["cpu_s"] >= 0, "计时或内存记录不符")
        peak = row["peak_bytes"]
    require(peak <= receipt["peak_bytes"], "峰值不符")
    sheet = _png(folder/"sheet"/"main.png", 128, render["sha256"])
    cases = {name: _case(folder, sheet, receipt["cases"][i], name, i)
             for i, name in enumerate(("gradient", "checker"))}
    a, b = cases["gradient"], cases["checker"]
    require(a["own_weights"] == b["own_weights"] and a["measured_errors"][2] > b["measured_errors"][2],
            "相同归属权重的高低反差对照异常")
    return dict(cases=cases, samples=32, tiles=64, level=2.5, automatic_lod=False, synthetic=True,
                peak_bytes=receipt["peak_bytes"], restored=True)
