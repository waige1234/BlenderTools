"""独立重算细带、周期窄孔和错位覆盖，比较 Cycles 灰度。可选实测 D3D11 风险。"""

import argparse
import json
from math import isfinite
from pathlib import Path

if __package__:
    from .review_atlas_continuous import _png, require
else:
    from review_atlas_continuous import _png, require


def _expected(side, threshold, grid, shifted=False):
    # 透过区域为以 1.15 + 16k 纹素为中心、半宽 threshold/100 的闭区间。
    def value(x):
        if not threshold:
            return .506 <= x/side < .51
        return abs((x*128/side-1.15+8) % 16-8) <= threshold/100

    phases = (.76, .24) if shifted else (.5,)
    return [sum(value(x+(i+p)/grid) for p in phases for i in range(grid))/(grid*len(phases))
            for x in range(side)]


def _compare(side, threshold, sample, pixels, grid, selected=(), shifted=False, maps=False):
    start = 64-side//2
    base = _expected(side, threshold, grid, shifted)
    dense = _expected(side, threshold, 8)
    values = {}
    for x, y, w, status, ao, angle in sample:
        require(start <= x < start+side and start <= y < start+side and 0 < w <= 1
                and (x, y) not in values, "位置或贡献异常")
        if maps and status != "NO_REFERENCE":
            require(0 <= ao <= 255 and 0 <= angle <= 180
                    and status == ("FAIL" if ao > 8+1e-9 or angle > 5+1e-9 else "PASS"), "图集超限记录错误")
        else:
            require(status == ("NO_REFERENCE" if maps else None) and ao is None and angle is None, "参考状态错误")
        values[x, y] = w
    misses = false = changes = 0
    gaps = []
    for j in range(side):
        for i in range(side):
            p = i+start, j+start
            weight = values.get(p, 0.)
            require(weight == (dense[i] if p in selected else base[i]), "解析覆盖与读数不一致")
            gray = pixels[p]
            gaps.append(abs(weight*255-gray))
            misses += weight*255 < 16 <= gray
            false += gray < 16 <= weight*255
            changes += (gray >= 128) != (weight >= .5)
    return dict(mae=sum(gaps)/len(gaps), peak=max(gaps), missed=misses, false_positives=false,
                majority_changes=changes, effective=sum(values.values()))


def review(folder, receipt):
    require(receipt["restored"] is True and receipt["device"] == "CPU" and receipt["filter"] == "BOX"
            and receipt["samples"] == 512 and receipt["build"] and receipt["pid"] > 0, "环境或恢复异常")
    output = []
    specs = [(s, t) for s in (64, 48, 32) for t in (24, 56, 88, 0)]
    maps = bool(receipt["sources"])
    for (side, t), item in zip(specs, receipt["cases"], strict=True):
        name = f"{side}_{t}"
        require((item["side"], item["threshold"], item["name"]) == (side, t, name)
                and item["restored"] is True and abs(item["distance"]-256/side) < 1e-5, "场景不符")
        rgb = _png(folder/name/"main.png", 128, item["sha256"])
        start = 64-side//2
        pixels = {}
        for j in range(128):
            for i in range(128):
                index = 3*(128*j+i)
                v, g, b = rgb[index:index+3]
                require(v == g == b, "非灰度")
                if start <= i < start+side and start <= j < start+side:
                    pixels[i, j] = v
                else:
                    require(not v, "轮廓外非黑")
        rendered = sum(pixels.values())/255
        area = side**2*(t/800 if t else .004)
        require(abs(rendered-area) < max(.25, .04*area), "成图透光总量偏离解析面积")
        hold = _compare(side, t, item["review"], pixels, 2, shifted=True, maps=maps)
        control = _compare(side, t, item["uniform"]["readings"], pixels, 4, maps=maps)
        results = []
        previous = set()
        for budget, run in zip((0, 12*side**2, 64*side**2), item["runs"], strict=True):
            data = run["data"]
            selected = set(map(tuple, run["selected"]))
            require(previous <= selected and all(p in pixels for p in selected)
                    and len(selected) == len(run["selected"]) == data["refined_pixels"]
                    == min(data["candidates"], budget//64)
                    and 64*len(selected) == data["used"] <= data["budget"] == budget
                    and data["grid"] == 8 and data["review_grid"] == 2 and data["band"] == .36
                    and data["thin_targets"] == (0 if t else 2)
                    and isfinite(run["seconds"]) and run["seconds"] > 0, "加密或预算错误")
            stats = _compare(side, t, run["readings"], pixels, 2, selected, maps=maps)
            require(data["refined"]["effective_pixels"] == stats["effective"]
                    and data["review"]["effective_pixels"] == hold["effective"]
                    and data["review"] == item["runs"][0]["data"]["review"], "贡献或复核错误")
            results.append(dict(**stats, used=data["used"], seconds=run["seconds"],
                                taps=run["taps"]+data["extra_taps"], recovered=data["recovered_geometry"]))
            previous = selected
        output.append(dict(name=name, positions=side**2, rendered=rendered, analytic=area, review=hold,
                           uniform=dict(**control, seconds=item["uniform"]["seconds"],
                                        taps=item["uniform"]["taps"]), results=results))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path, help="与采集相同的双图集目录，使用 D3D11")
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    report = dict(cases=review(args.folder, receipt), restored=True)
    if args.devices:
        if __package__:
            from ._subpixel_device import devices
        else:
            from _subpixel_device import devices
        report["devices"] = devices(args.devices, receipt)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
