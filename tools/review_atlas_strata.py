"""复核斜缝与周期窄孔的逐像素覆盖。"""

import argparse
import json
from math import cos, isfinite, radians, sin
from pathlib import Path
import sys

if __package__:
    from .review_atlas_continuous import _png, require
else:
    from review_atlas_continuous import _png, require
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


CASES = (("thin", 0, False, 24), ("mid", 0, False, 56), ("wide", 0, False, 88),
         ("diagonal", 45, False, 24), ("oblique", 30, False, 24),
         ("cross", 45, True, 24), ("reverse", -30, True, 24))

MODES = ("GRID0", "GRID4", "STRATIFIED4", "GRID12", "STRATIFIED12")


def _offsets(x, y, count, shifted):
    if shifted:
        return ((.38, .36), (.88, .36), (.12, .64), (.62, .64))
    if count:
        from BlenderTools._atlas_strata import _pattern
        return [(u, v) for _, _, u, v in _pattern(x, y, count)]
    return ((.25, .25), (.75, .25), (.25, .75), (.75, .75))


def _compare(item, spec, run, mode, pixels, maps):
    side = item["side"]
    _, angle, cross, threshold = spec
    a, b = cos(radians(angle))*128/side, sin(radians(angle))*128/side
    start = 64-side//2
    grid = mode.startswith("GRID")
    selected = {(x, y): k for x, y, k in run.get("plan", [])}
    require(len(selected) == len(run.get("plan", []))
            and all(p in pixels and (k == 64 if grid else k in (16, 32, 48, 64))
                    for p, k in selected.items()), "补采位置或点数错误")
    values = {}
    for x, y, weight, status, ao, normal in run["readings"]:
        require((x, y) in pixels and (x, y) not in values and 0 < weight <= 1, "位置或权重错误")
        if maps and status != "NO_REFERENCE":
            require(0 <= ao <= 255 and 0 <= normal <= 180
                    and status == ("FAIL" if ao > 8+1e-9 or normal > 5+1e-9 else "PASS"), "图集超限不符")
        else:
            require(status == ("NO_REFERENCE" if maps else None) and ao is None and normal is None, "参考异常")
        values[x, y] = weight
    regular = [((i+.5)/8, (j+.5)/8) for j in range(8) for i in range(8)]
    missed = false = majority = ambiguous = 0
    gaps = []
    for (x, y), gray in pixels.items():
        count = selected.get((x, y), 0)
        points = regular if grid and count else _offsets(x, y, count, mode == "REVIEW")
        low = high = 0
        for du, dv in points:
            u, v = x-start+du, y-start+dv
            # 双线性过滤可分离，交叉图案两个方向的不透明度相乘。
            ax = min(1., abs((a*u-b*v-1.15+8) % 16-8))
            ay = min(1., abs((b*u+a*v-.79+8) % 16-8)) if cross else 1.
            gap = ax*ay-threshold/100
            low += gap < -.0001
            high += gap <= .0001
        w = values.get((x, y), 0.)
        require(low <= round(w*len(points)) <= high and abs(w*len(points)-round(w*len(points))) < 1e-8,
                f"{item['name']} {mode} {(x, y)} 覆盖与解析结果不符")
        ambiguous += high-low
        missed += 255*w < 16 <= gray
        false += gray < 16 <= 255*w
        majority += (w >= .5) != (gray >= 128)
        gaps.append(abs(255*w-gray))
    return dict(mae=sum(gaps)/len(gaps), peak=max(gaps), majority_changes=majority,
                missed=missed, false_positives=false, ambiguous=ambiguous, effective=sum(values.values()))


def review(folder, receipt):
    require(receipt["restored"] is True and receipt["samples"] == 512 and receipt["filter"] == "BOX"
            and receipt["device"] == "CPU" and receipt["pid"] > 0 and receipt["build"], "环境或恢复异常")
    cases = []
    specs = [(s, k) for s in (64, 48, 32) for k in CASES]
    maps = bool(receipt["sources"])
    for (side, spec), item in zip(specs, receipt["cases"], strict=True):
        name = f"{side}_{spec[0]}"
        require(item["side"] == side and item["name"] == name and item["restored"] is True
                and abs(item["distance"]-256/side) < 1e-5 and tuple(item["runs"]) == MODES, "样例不一致")
        rgb = _png(folder/name/"main.png", 128, item["sha256"])
        pixels = {}
        start = 64-side//2
        for y in range(128):
            for x in range(128):
                idx = 3*(128*y+x)
                g, a, b = rgb[idx:idx+3]
                require(g == a == b, "非灰度")
                if start <= x < start+side and start <= y < start+side:
                    pixels[x, y] = g
                else:
                    require(not g, "轮廓外非黑")
        require(0 < sum(pixels.values()) < 255*len(pixels), "空白或全亮")
        hold = _compare(item, spec, dict(readings=item["review"]), "REVIEW", pixels, maps)
        results = {}
        for mode, row in item["runs"].items():
            data = row["data"]
            factor = 12 if mode.endswith("12") else 4 if mode.endswith("4") else 0
            require(data["budget"] == factor*side**2 and data["review"] == item["runs"]["GRID0"]["data"]["review"]
                    and data["used"] == sum(k for x, y, k in row["plan"]) <= data["budget"]
                    and len(row["plan"]) == data["refined_pixels"] <= data["candidates"]
                    and data["grid"] == 8 and data["review_grid"] == 2 and data["band"] == .36
                    and isfinite(row["seconds"]) and row["seconds"] > 0, "预算、复核或计时不符")
            if mode.startswith("STRATIFIED"):
                allocation = [dict(points=n, pixels=sum(k == n for _, _, k in row["plan"]))
                              for n in (16, 32, 48, 64)]
                require(data["allocation"] == allocation and data["pattern"] == "STRATIFIED" and data["used"] == min(data["candidates"]*64,
                        data["budget"]//16*16), "分层预算不一致")
            else:
                require(data["used"] == min(data["candidates"], data["budget"]//64)*64, "规则预算不符")
            stats = _compare(item, spec, row, mode, pixels, maps)
            require(abs(stats["effective"]-data["refined"]["effective_pixels"]) < 1e-7
                    and hold["effective"] == data["review"]["effective_pixels"], "贡献合计错误")
            results[mode] = dict(**stats, seconds=row["seconds"], taps=row["taps"], used=data["used"])
        cases.append(dict(name=name, positions=len(pixels), rendered=sum(pixels.values())/255,
                          review=hold, results=results))
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path, help="D3D11 双图集目录")
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    report = dict(cases=review(args.folder, receipt), restored=True)
    if args.devices:
        if __package__:
            from ._subpixel_device import devices
        else:
            from _subpixel_device import devices
        report["devices"] = devices(args.devices, receipt, CASES)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
