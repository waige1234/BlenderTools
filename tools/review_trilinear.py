"""独立复核固定 LOD 的原生测试板。直接按源 PNG 的矩形块计算，不调用 mipmap 诊断。"""

import json
from math import floor, isfinite
from pathlib import Path

from BlenderTools import atlas_edges
from BlenderTools._atlas_edges import _pixels, _unpack


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _decode(code, mode):
    value = code / 255
    if mode == "RAW":
        return value
    return value / 12.92 if value <= .04045 else ((value+.055) / 1.055) ** 2.4


def _encode(value, mode):
    if mode == "SRGB":
        value = 12.92*value if value <= .0031308 else 1.055*value**(1/2.4)-.055
    return 255*value


def _level(source, mode, size):
    stride = 64//size
    values = [_decode(c, mode) for c in range(256)]
    return [sum(values[source[3*((y*stride+j)*64+x*stride+i)+k]]
                for j in range(stride) for i in range(stride))/(stride*stride)
            for y in range(size) for x in range(size) for k in range(3)]


def _sample(image, size, x, y):
    def axis(pixel):
        coordinate = (pixel+.5)*size/64-.5
        i = floor(coordinate)
        return ((max(i, 0), i+1-coordinate), (min(i+1, size-1), coordinate-i))

    return [sum(wx*wy*image[3*(j*size+i)+c] for i, wx in axis(x) for j, wy in axis(y)) for c in range(3)]


def _error(a, b):
    return max(abs(u-v) for u, v in zip(a, b, strict=True))


def _envelope_error(values, lower, upper):
    return max(max(0., lo-value, value-hi) for value, lo, hi in zip(values, lower, upper, strict=True))


def _blend(images, x, y, level, mode):
    a = _sample(images[16], 16, x, y)
    b = _sample(images[8], 8, x, y)
    return [_encode(u*(3-level)+v*(level-2), mode) for u, v in zip(a, b, strict=True)]


def _source(folder, case, name, gap, margin):
    _require(case["name"] == name and case["gap"] == gap and case["margin_px"] == margin
             and case["source"] == name+".png" and case["profile"] == name+".json"
             and case["restored"], "unexpected bake case")
    path = folder/(name+".png")
    pixels, checksum = _pixels(path, 64, 64)
    profile = json.loads((folder/(name+".json")).read_text(encoding="utf8"))
    check = atlas_edges(path=str(path.resolve()), profile=profile, timeout=120)
    _require(check["ok"] and check["data"]["status"] == "PASS" and not check["data"]["core_changed"]
             and not check["data"]["file_changed"] and checksum == case["sha256"], "changed atlas")
    owners, width, height, padding = _unpack(profile)
    _require((width, height, padding) == (64, 64, margin), "profile dimensions")
    expected = [[16, 24, 0]]
    for y in (16, 24, 32, 40, 48):
        red = floor(25+(y+.5-8)/24-.5)
        expected.extend(([red, y, 0], [red+1+gap, y, 1]))
    expected.append([16, 40, 0])
    _require([list(point) for point in case["samples"]] == expected, "sample positions")
    for x, y, channel in expected:
        pos = y*64+x
        _require(owners[pos] == channel+1 and pixels[3*pos+channel] == 255 and 0 < pixels[3*pos+2] < 255,
                 "probe outside the expected core or missing midtone")
    return pixels, expected


def review(folder, receipt):
    """核实独立后台 result 目录及回执，返回 RGB8 码值偏差和对照读数。"""
    folder = Path(folder)
    levels = [0, 2, 2.25, 2.5, 2.75, 3]
    _require(receipt["pid"] > 0 and receipt["build"] and receipt["restored"] and receipt["size"] == 64
             and receipt["automatic_lod"] is False and receipt["levels"] == levels and
             len(receipt["cases"]) == 2 and len(receipt["rows"]) == 24, "trilinear receipt")
    settings = (("near", 4, 1), ("padded", 16, 6))
    sources = {name: _source(folder, case, name, gap, margin)
               for case, (name, gap, margin) in zip(receipt["cases"], settings, strict=True)}
    measured = {}
    native = receipt.get("native_levels")
    if native is not None:
        _require(isinstance(native, dict) and len(native) == 8, "native level count")
    ideal_error = {str(level): 0. for level in levels}
    max_mip = max_render = max_codec = max_linear = max_linear_bound = 0.
    max_shader = max_from_png = max_interval = 0.
    worst_mip = worst_sample = None
    for m, mode in enumerate(("RAW", "SRGB")):
        sheet, _ = _pixels(folder/mode.lower()/"main.png", 192, 192)
        for ci, (name, _, _) in enumerate(settings):
            source, points = sources[name]
            images, saved, lower, upper, buffers = {}, {}, {}, {}, {}
            for size in (16, 8):
                filename = f"{name}_{mode}_{size}.png"
                scaled, _ = _pixels(folder/filename, size, size)
                images[size] = _level(source, mode, size)
                codes = [_encode(v, mode) for v in images[size]]
                for i, (actual, ideal) in enumerate(zip(scaled, codes, strict=True)):
                    if abs(actual-ideal) > max_mip:
                        max_mip = abs(actual-ideal)
                        worst_mip = dict(file=filename, pixel=[i//3 % size, i//3//size], channel=i%3,
                                         actual=actual, ideal=ideal)
                # 缩小图编码为 RGB8，节点实际读取编码之前的浮点图。
                # 旧回执无浮点缓冲，按每通道一个码值构造保守量化区间。
                saved[size] = [_decode(c, mode) for c in scaled]
                lower[size] = [_decode(max(c-1, 0), mode) for c in scaled]
                upper[size] = [_decode(min(c+1, 255), mode) for c in scaled]
                max_linear_bound = max(max_linear_bound, _envelope_error(images[size], lower[size], upper[size]))
                if native is not None:
                    values = buffers[size] = native[filename]
                    _require(len(values) == size*size*3 and
                             all(isfinite(x) and -1e-6 <= x <= 1.000001 for x in values), "mip values")
                    max_linear = max(max_linear, _error(values, images[size]))
                    max_codec = max(max_codec, _error(scaled, (_encode(v, mode) for v in values)))
            for li, level in enumerate(levels):
                y = ci*6+li
                row = receipt["rows"][m*12+y]
                kind = "NEAREST" if level == 0 else "BILINEAR" if level in (2, 3) else "TRILINEAR"
                _require((row["case"], row["color_space"], row["level"], row["filter"]) ==
                         (name, mode, level, kind), "sample row order")
                colors = []
                for j, (x, v, _) in enumerate(points):
                    pos = 3*((16*y+8)*192+j*16+8)
                    actual = list(sheet[pos:pos+3])
                    colors.append(actual)
                    if level == 0:
                        start = 3*(64*v+x)
                        expected = source[start:start+3]
                    else:
                        expected = _blend(images, x, v, level, mode)
                        saved_rgb = _blend(saved, x, v, level, mode)
                        max_from_png = max(max_from_png, _error(actual, saved_rgb))
                        # 双线性和层间混合的权重非负，区间端点可分别沿相同路径传播。
                        lo, hi = (_blend(src, x, v, level, mode) for src in (lower, upper))
                        max_interval = max(max_interval, _envelope_error(actual, lo, hi))
                        if native is not None:
                            shader = _blend(buffers, x, v, level, mode)
                            max_shader = max(max_shader, _error(actual, shader))
                    gap = _error(actual, expected)
                    ideal_error[str(level)] = max(ideal_error[str(level)], gap)
                    if gap > max_render:
                        max_render = gap
                        worst_sample = dict(case=name, level=level, mode=mode, pixel=[x, v],
                                            actual=actual, ideal=list(expected))
                _require(colors == row["rgb"], "receipt does not match rendered PNG")
                measured[mode, name, level] = [value for rgb in colors for value in rgb]
    # 各小数层均须与两端不同，且两种颜色空间必须有实际差异。
    for mode in ("RAW", "SRGB"):
        sequence = [measured[mode, "near", level] for level in levels[1:]]
        _require(all(a != b for a, b in zip(sequence, sequence[1:])), "fractional factors not resolved")
    delta = max(_error(measured["RAW", name, level], measured["SRGB", name, level])
                for name in sources for level in levels[2:5])
    fractional = max(ideal_error[str(level)] for level in levels[2:5])
    integer = max(ideal_error["2"], ideal_error["3"])
    # sRGB 暗部编码会放大接近零的差值。原生缩放以解码后的线性单位检验，
    # 输出编码、输入对照和着色器分别保持一档 RGB8 的误差上限。
    _require(max_linear_bound <= 1/255 and max_linear <= 1/255,
             f"native scale vs box: {max_linear}, quantization lower bound {max_linear_bound}")
    _require(max_interval <= 1 and max_codec <= 1 and max_shader <= 1,
             f"saved mip interval {max_interval}, PNG encoding {max_codec}, shader {max_shader}")
    _require(delta > 0 and ideal_error["0"] <= 1 and fractional <= 1,
             f"color-space difference {delta}, fractional error {fractional}")
    return dict(samples=288, fractional=144, max_color_difference=delta, max_level_error=max_mip,
                max_sample_error=max_render, automatic_lod=False, restored=True,
                max_integer_error=integer, max_fractional_error=fractional, errors_by_lod=ideal_error,
                max_level_linear_error=max_linear if native is not None else None,
                max_level_encoding_error=max_codec if native is not None else None,
                max_node_error=max_shader if native is not None else None,
                max_node_png_error=max_from_png, max_node_interval_error=max_interval,
                level_linear_lower_bound=max_linear_bound, worst_level=worst_mip, worst_sample=worst_sample)
