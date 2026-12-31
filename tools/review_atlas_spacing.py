"""复读共用图集及 Cycles 采样板，以矩形交集面积独立验证边距的影响。"""

from functools import lru_cache
from math import floor

if __package__:
    from .review_atlas_samples import _measure, _read, _require, _tools
else:
    from review_atlas_samples import _measure, _read, _require, _tools


CASES = (("full", 11, 0), ("short", 10, 0), ("shift", 10, 1))
_RGB = (bytes(3), b"\xff\0\0", b"\0\xff\0", b"\0\0\xff")


def _layout(p, shift):
    red = 21+shift
    green = red+2*p
    blue = green+20+2*p
    return [[red-9, 16, red, 48], [green, p, green+20, p+32], [blue, p, blue+16, p+32]]


def _owner(boxes, x, y, pad):
    for i, (a, b, c, d) in enumerate(boxes, 1):
        if a-pad <= x < c+pad and b-pad <= y < d+pad:
            return i
    return 0


def reference(p, shift):
    """按每个外扩矩形与取样块的交长计算覆盖率，不依赖工具的逐色累加。"""
    boxes = _layout(p, shift)

    @lru_cache(None)
    def axis(point, low, high, scale):
        # 样例核心都离图块边界足够远，访问的取样块均在图内。
        center = (point+.5)/scale-.5
        j = floor(center)
        t = center-j

        def amount(i):
            return max(0, min(high+p, (i+1)*scale)-max(low-p, i*scale))/scale

        return (1-t)*amount(j)+t*amount(j+1)

    totals = dict(same_object_pixels=0, foreign_pixels=0, background_pixels=0, contaminated_pixels=0,
                  risk_pixels=0, checked_pixels=0)
    colors = []
    for channel, (a, b, c, d) in enumerate(boxes):
        for y in range(b, d):
            for x in range(a, c):
                # 2.5 层由 4×4 和 8×8 两组双线性纹素等权混合。
                weights = [sum(axis(x, i, k, s)*axis(y, j, l, s) for s in (4, 8))/2
                           for i, j, k, l in boxes]
                rgb = [floor(w*255+.5) for w in weights]
                if (x, y) == (c-1, 24):
                    colors.append(rgb)
                totals["checked_pixels"] += 1
                totals["same_object_pixels"] += channel < 2 and weights[1-channel] > 0
                totals["foreign_pixels"] += (weights[2] > 0 if channel < 2 else sum(weights[:2]) > 0)
                totals["background_pixels"] += sum(weights) < 1
                totals["risk_pixels"] += weights[channel] < 1
                totals["contaminated_pixels"] += rgb != list(_RGB[channel+1])
    return totals, colors


def _review_case(folder, case, spec, sheet, row):
    from BlenderTools._atlas_edges import _pixels, _unpack
    from BlenderTools._atlas_islands import decode_islands

    name, p, shift = spec
    boxes = _layout(p, shift)
    points = [[end-1, 24] for _, _, end, _ in boxes]
    _require(case["name"] == name and case["margin_px"] == p and case["rects"] == boxes
             and case["probes"] == points and 2*p <= case["gap"] < 2*p+.01
             and case["larger_blocked"] is (p < 11) and all(case[k] is True for k in
             ("restored", "bake_restored", "preview_restored", "pinned")), "排布、阻断或恢复与预期不同")
    path = folder/(name+".png")
    profile = _read(folder/(name+".profile.json"))
    basic = {k: v for k, v in profile.items() if k != "islands"}
    owners, w, h, pad = _unpack(basic)
    labels, mapping = decode_islands(profile, owners)
    _require((w, h, pad) == (128, 64, p) and mapping == [[1, 0], [1, 1], [2, 0]], "覆盖与成员映射不符")
    pixels, digest = _pixels(path, w, h)
    _require(case["sha256"] == profile["png_sha256"] == digest, "交付 PNG 已变")
    padded = 0
    for i, label in enumerate(labels):
        y, x = divmod(i, w)
        tag = _owner(boxes, x, y, p)
        padded += bool(tag and not label)
        _require(label == _owner(boxes, x, y, 0) and pixels[3*i:3*i+3] == _RGB[tag], "核心或外扩范围不符")
    _require(case["edge_checked"] == padded > 0, "边缘复核数量不符")
    info = _measure(path, profile, [2.5], filters=["TRILINEAR"], points=points)
    data, = info["results"]
    counts, expected = reference(p, shift)
    _require(case["measured"] == data and all(data[k] == v for k, v in counts.items())
             and [v["actual"] for v in data["samples"]] == expected, "层级复读与矩形参考值不一致")
    observed = []
    for col in range(3):
        pos = 3*((row*32+16)*96+col*32+16)
        observed.append(list(sheet[pos:pos+3]))
    _require(case["rendered"] == observed == expected, "Cycles 实测与交付贴图的缩小结果不符")
    _require(info["status"] == ("FAIL" if name == "short" else "PASS"), "层级状态不符")
    advice = _tools().atlas_spacing(image_size=[w, h], levels=[2.5], filters=["TRILINEAR"],
                                    profile=profile, timeout=90)
    _require(advice["ok"], "固定布局复核失败")
    fixed = advice["data"]["fixed"]
    expected_fixed = ("REPACK", None) if name == "short" else ("COVERED", p)
    _require((fixed["status"], fixed["minimum_margin_px"]) == expected_fixed
             and fixed["ownership"] == "ISLAND" and fixed["current_margin_px"] == p,
             "固定位置的最小扩边与覆盖结果不符")
    return dict(counts, margin_px=p, gap_px=2*p, rendered=observed, edge_checked=padded, status=info["status"],
                fixed=fixed)


def review(folder, receipt):
    bt = _tools()
    from BlenderTools._atlas_edges import _pixels

    advice = bt.atlas_spacing(image_size=[128, 64], levels=[2.5], filters=["TRILINEAR"])
    _require(advice["ok"] and advice["data"] == receipt["advice"] and receipt["advice"]["feasible"]
             and receipt["advice"]["margin_px"] == 11 and receipt["advice"]["gap_px"] == 22,
             "建议的外扩和间距不符")
    sheet, digest = _pixels(folder/"sheet"/"main.png", 96, 96)
    _require(receipt["sheet_sha256"] == digest and receipt["render_restored"] is True
             and receipt["restored"] is True and len(receipt["cases"]) == len(CASES), "采样板或恢复状态不符")
    return {spec[0]: _review_case(folder, receipt["cases"][i], spec, sheet, i)
            for i, spec in enumerate(CASES)}
