"""复核原始图集、缩小图和 Cycles 取样图。只接受测试脚本写出的固定文件名。"""

from hashlib import sha256
import json
from math import floor, isclose, isfinite
from pathlib import Path
import sys

if __package__:
    from .run_render_test import decode
else:
    from run_render_test import decode


def _tools():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        import BlenderTools as bt
        return bt
    finally:
        sys.path.pop(0)


def _require(ok, message):
    if not ok:
        raise RuntimeError(message)


def _read(path):
    return json.loads(path.read_text(encoding="utf8"))


def _measure(path, profile, levels, **options):
    r = _tools().atlas_mipmaps(path=str(path), profile=profile, levels=levels, timeout=300, **options)
    _require(r["ok"], "缩小采样检查失败")
    data = r["data"]
    _require(data["complete"] and not data["file_changed"] and not data["core_changed"]
             and not data["edge_errors"], "交付图集或覆盖关系已变")
    return data


def sloped(folder, receipt):
    expected = [(32, 32, 3), (64, 32, 3), (64, 32, 2), (64, 64, 3)]
    _require(receipt["blocked"] == 2 and receipt["preview_restored"] is True, "斜边阻断或预览恢复异常")
    for (w, h, p), row in zip(expected, receipt["cases"], strict=True):
        distance = .25*w*h/(w+h)
        _require(row["size"] == [w, h] and row["margin_px"] == p and isclose(row["gap"], distance)
                 and row["approved"] is (distance >= 2*p), "非方形斜边距离不符")
    image = folder/"sloped.png"
    report = receipt["bake"]
    profile = _read(folder/"sloped.profile.json")
    scan = _tools().atlas_edges(path=str(image), profile=profile, timeout=60)
    _require(scan["ok"] and scan["data"]["status"] == "PASS" and not report["contaminated_pixels"]
             and scan["data"]["checked_pixels"] == report["checked_pixels"] > 0
             and scan["data"]["png_sha256"] == report["sha256"] == profile["png_sha256"]
             and profile["margin_px"] == 3 and report == receipt["cases"][-1]["bake"], "斜边图集已改变")
    raw = decode(image.read_bytes(), 64, 64)
    colors = [raw[i:i+3] for i in range(0, len(raw), 3)]
    red, green = b"\xff\0\0", b"\0\xff\0"
    _require(colors.count(red) == report["red"] > 0 and colors.count(green) == report["green"] > 0
             and all(v == bytes(3) or v == red and i % 64 < i//64 or v == green and i % 64 > i//64
                     for i, v in enumerate(colors)), "斜边两侧像素不符")


def large(folder, receipt):
    _require(receipt["stale"] is True, "缺少大图末像素修改冲突验证")
    peak = 0
    for (n, pad), row in zip(((512, 0), (512, 8), (1024, 8), (2048, 8)), receipt["results"], strict=True):
        suffix = str(n)+("" if pad else "_plain")
        path = folder/("emit"+suffix+".png")
        profile = _read(folder/("profile"+suffix+".json"))
        core = (n-50)*(n-32)
        grown = (n-50+4*pad)*(n-32+2*pad)
        _require(row["file"] == path.name and row["profile"] == "profile"+suffix+".json"
                 and row["size"] == n and row["margin_px"] == pad and row["restored"] is True
                 and row["core_pixels"] == core and row["padded_pixels"] == grown-core
                 and row["remaining"] == n*n-grown and profile["size"] == [n, n]
                 and profile["margin_px"] == pad, "大图面积或恢复记录不符")
        _require(all(isfinite(row[k]) and row[k] > 0 for k in ("plan_seconds", "bake_seconds", "cpu_seconds"))
                 and 0 < row["peak_rss_bytes"] >= peak, "性能测量缺失")
        peak = row["peak_rss_bytes"]
        result = _measure(path, profile, [1, 2, 3], limit=1)
        _require(result["core_pixels"] == core and result["checked_pixels"] == core*6
                 and result["results"][0]["status"] == ("PASS" if pad else "FAIL"), "多级缩小读数异常")
        # 原布局为左右红绿两块，逐行比较实际 RGB8，不依赖 Blender 的浮点读回。
        from BlenderTools._atlas_edges import _pixels
        pixels, digest = _pixels(path, n, n)
        border, gap = 16-pad, 18-2*pad
        width = (n-2*border-gap)//2
        colors = bytes(3*border)+b"\xff\0\0"*width+bytes(3*gap)+b"\0\xff\0"*width+bytes(3*border)
        black = bytes(n*3)
        _require(digest == profile["png_sha256"] and all(
            pixels[i*n*3:(i+1)*n*3] == (colors if border <= i < n-border else black)
            for i in range(n)), "图集分区像素不符")
    _require(peak <= receipt["peak_rss_bytes"], "进程峰值记录不符")


def _rgb(raw, n, x, y):
    i = ((n-1-y)*n+x)*3
    return raw[i:i+3]


def _sample(raw, n, x, y, linear):
    u, v = (x+.5)*n/64, (y+.5)*n/64
    if not linear:
        return _rgb(raw, n, int(u), int(v))
    i, j = floor(u-.5), floor(v-.5)
    return [sum((1-abs(u-a-.5))*(1-abs(v-b-.5))*_rgb(raw, n, a, b)[k]
                for a in (i, i+1) for b in (j, j+1)) for k in range(3)]


def native(folder, receipt):
    """独立复算 144 个实际取样点，分别核对缩小、插值、量化后的渲染像素。"""
    sheet = decode((folder/"sheet"/"main.png").read_bytes(), 192, 192)
    _require(receipt["size"] == 64 and len(receipt["rows"]) == 12, "采样图规模不符")
    settings = [("near", 4, 1), ("wide", 16, 1), ("padded", 16, 6)]
    totals = {}
    for index, ((name, gap, pad), case) in enumerate(zip(settings, receipt["cases"], strict=True)):
        path = folder/(name+".png")
        profile = _read(folder/(name+".json"))
        _require((case["name"], case["gap"], case["margin_px"]) == (name, gap, pad)
                 and case["restored"] is True and case["edge_checked"] > 0 and len(case["samples"]) == 12
                 and profile["margin_px"] == pad and sha256(path.read_bytes()).hexdigest() == case["sha256"],
                 "原始图集或案例不符")
        first = _measure(path, profile, [1], filters=["NEAREST"])
        _require(first == case["first"] and first["status"] == "PASS"
                 and _measure(path, profile, [2, 3]) == case["mipmaps"], "离线缩小复读不符")
        source = decode(path.read_bytes(), 64, 64)
        total = totals[name] = dict(foreign_sum=0, background_sum=0)
        for k, n in enumerate((16, 8)):
            small = decode((folder/f"{name}_{n}.png").read_bytes(), n, n)
            scale = 64//n
            for y in range(n):
                for x in range(n):
                    block = [_rgb(source, 64, a, b) for a in range(x*scale, (x+1)*scale)
                             for b in range(y*scale, (y+1)*scale)]
                    _require(all(abs(sum(values)/len(block)-v) <= 1 for values, v in
                                 zip(zip(*block), _rgb(small, n, x, y))), "宿主缩小超过一个 RGB8 色阶")
            for linear, label in enumerate(("Closest", "Linear")):
                i = 4*index+2*k+linear
                row = receipt["rows"][i]
                _require((row["case"], row["size"], row["filter"]) == (name, n, label), "过滤顺序错误")
                rgb, other, empty = [], [], []
                for col, (x, y, channel) in enumerate(case["samples"]):
                    _require(8 <= x < 56 and 8 <= y < 56 and channel in (0, 1)
                             and _rgb(source, 64, x, y)[channel] == 255, "采样位置错误")
                    value = _rgb(sheet, 192, col*16+8, i*16+8)
                    sampled = _sample(small, n, x, y, linear)
                    _require(max(abs(a-b) for a, b in zip(value, sampled)) <= (.5 if linear else 0),
                             "图像节点取样和实际渲染不符")
                    rgb.append(list(value))
                    other.append(value[1-channel])
                    empty.append(max(0, 255-sum(value)))
                _require(row["rgb"] == rgb and rgb[0] == rgb[-1] == [255, 0, 0]
                         and row["foreign_sum"] == sum(other) and row["max_foreign"] == max(other)
                         and row["background_sum"] == sum(empty) and row["max_background"] == max(empty),
                         "采样点、对照或统计与实际图像不符")
                total["foreign_sum"] += sum(other)
                total["background_sum"] += sum(empty)
    _require(totals == receipt["totals"] and totals["near"]["foreign_sum"] > totals["wide"]["foreign_sum"] == 0
             and totals["wide"]["background_sum"] > totals["padded"]["background_sum"]
             and any(a["rgb"] != b["rgb"] for a, b in zip(receipt["rows"][::2], receipt["rows"][1::2])),
             "未复现斜边、留白或过滤差异")
