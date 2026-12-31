"""独立校验双目标高分辨率投射回执、矩形归属、扩边供体和实际 PNG。"""

from base64 import b64decode
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import zlib

if __package__:
    from .run_render_test import decode, require
else:
    from run_render_test import decode, require


def _coverage(n, profile):
    require(set(profile) == {"version", "size", "margin_px", "coverage", "coverage_sha256",
                             "core_sha256", "png_sha256"} and profile["version"] == 1
            and profile["size"] == [n, n] and profile["margin_px"] == 8, "图集归属记录不符")
    w = n//2-25
    row = bytes(16)+bytes([1])*w+bytes(18)+bytes([2])*w+bytes(16)
    expected = bytes(16*n)+row*(n-32)+bytes(16*n)
    stream = zlib.decompressobj()
    owners = stream.decompress(b64decode(profile["coverage"], validate=True), n*n+1)
    require(stream.eof and not stream.unused_data and owners == expected
            and sha256(expected).hexdigest() == profile["coverage_sha256"], "两低模的覆盖区域或摘要有误")


def _pixels(raw, n, kind, profile):
    """按两个已知矩形计算最小八邻域距离和同距供体，不依赖库内扩边实现。"""
    def pixel(x, y):
        i = ((n-1-y)*n+x)*3
        return raw[i:i+3]

    clear = bytes([128, 128, 255]) if kind == "NORMAL" else bytes(3)
    core = sha256()
    checked = 0
    spans = ((16, n//2-9), (n//2+9, n-16))
    for y in range(n):
        i = (n-1-y)*n*3
        line = raw[i:i+3*n]
        if not 8 <= y < n-8:
            require(line == clear*n, "投射外圈有非背景像素")
            continue
        require(line[:24] == line[-24:] == clear*8 and line[3*(n//2-1):3*(n//2+1)] == clear*2,
                "投射外圈或中央间隔异常")
        for lo, hi in spans:
            if 16 <= y < n-16:
                core.update(line[3*lo:3*hi])
                margins = ((lo-8, lo), (hi, hi+8))
            else:
                margins = ((lo-8, hi+8),)
            for start, end in margins:
                for x in range(start, end):
                    radius = max(lo-x, x-hi+1, 16-y, y-n+17)
                    # 同距时，最下面一行的最左侧有效像素最早进入扩展队列。
                    donor = (max(lo, x-radius), max(16, y-radius))
                    require(pixel(x, y) == pixel(*donor), "投射边距像素与预期供体不一致")
                    checked += 1
    require(core.hexdigest() == profile["core_sha256"], "投射原始覆盖区摘要不符")
    return checked


def _regions(raw, n, kind):
    w = n//2-25
    a, b = 16+w//4, 16+3*w//4
    sums = []
    for center in (a, b, n-1-b, n-1-a):
        rgb = [0, 0, 0]
        for y in range(n//2-16, n//2+16):
            start = 3*((n-1-y)*n+center-16)
            for c in range(3):
                rgb[c] += sum(raw[start+c:start+96:3])
        sums.append(rgb)
    if kind == "NORMAL":
        target = ((128, 128, 255), (218, 128, 218), (37, 128, 218), (128, 128, 255))
        require(all(abs(v/1024-ref) <= 1 for rgb, expected in zip(sums, target)
                    for v, ref in zip(rgb, expected)), "左右斜坡的切线法线与预期方向不符")
    else:
        require(all(r == g == b for r, g, b in sums) and
                all(sums[flat][0]/1024 > 245 and sums[flat][0]-sums[slope][0] > 20*1024
                    for flat, slope in ((0, 1), (3, 2))), "凹陷遮蔽与两侧平面未形成预期明暗差异")
    return sums


def review(folder, receipt):
    """只读固定文件名。按左平面、左斜坡、右斜坡、右平面返回各区 RGB8 均值。"""
    folder = Path(folder)
    require(receipt["restored"] is True and receipt["stale"] is True and receipt["device"] == "CPU"
            and receipt["samples"] == 4 and receipt["pid"] > 0 and receipt["build"], "投射实测环境或恢复信息不符")
    expected = ((1024, "NORMAL", None), (1024, "AO", None),
                (2048, "NORMAL", "bevel_width"), (2048, "AO", "last_pixel"))
    peak, means = 0, {}
    for (n, kind, stale), row in zip(expected, receipt["results"], strict=True):
        stem = kind.lower()+str(n)
        path = folder/(stem+".png")
        record = folder/(stem+".profile.json")
        core, grown = (n-50)*(n-32), (n-18)*(n-16)
        require(row["file"] == path.name and row["profile"] == record.name and row["bake_type"] == kind
                and row["size"] == n and row["margin_px"] == 8 and row["restored"] is True
                and row["stale"] == stale and row["core_pixels"] == core
                and row["padded_pixels"] == grown-core and row["remaining"] == n*n-grown,
                "投射样本、冲突或面积记录不符")
        require(all(isfinite(row[k]) and row[k] > 0 for k in ("plan_seconds", "bake_seconds", "cpu_seconds"))
                and 0 < row["peak_rss_bytes"] >= peak, "投射性能记录不符")
        peak = row["peak_rss_bytes"]
        profile = json.loads(record.read_text(encoding="utf8"))
        _coverage(n, profile)
        data = path.read_bytes()
        require(sha256(data).hexdigest() == profile["png_sha256"] == row["png_sha256"], "投射 PNG 已变化")
        raw = decode(data, n, n)
        require(_pixels(raw, n, kind, profile) == grown-core, "复核的扩边数不符")
        sums = _regions(raw, n, kind)
        require(row["rgb_sums"] == sums, "独立解码与 Blender 像素读数不符")
        means[path.name] = [[v/1024 for v in rgb] for rgb in sums]
    require(peak <= receipt["peak_rss_bytes"], "进程峰值记录不符")
    return means
