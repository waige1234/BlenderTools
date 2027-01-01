"""倾斜目标、轮廓和接收像素内分布的逐帧验收。"""

import argparse
import json
from math import cos, isfinite, radians, sin
from pathlib import Path

if __package__:
    from .review_atlas_motion import STEPS, _read, require, review
else:
    from review_atlas_motion import STEPS, _read, require, review


TARGETS = dict(flat=0, forward=30, back=-40, slit=30)
TILTS = dict(flat=25, forward=0, back=25, slit=-40)
CASES = (("flat", 45, True, 24), ("forward", 45, True, 24), ("back", 45, True, 24),
         ("slit", 30, False, 24))
MODES = ("AREA4", "SURFACE4", "AREA12", "SURFACE12")
POINTS = dict(grid=[[x/4, y/4] for y in (1, 3) for x in (1, 3)],
              rotated=[[x/8, y/8] for x, y in ((1, 3), (5, 1), (7, 5), (3, 7))],
              stratified=[[(x+.5)/8, (y+.5)/8] for x, y in enumerate((2, 6, 0, 4, 7, 3, 5, 1))])


def scope(side, label):
    start = 64-side//2
    return [(x, y) for y in range(start, start+side) for x in range(start, start+side)]


def trapezoid(side, angle, shift):
    c, k = cos(angle), sin(angle)*side/128
    left, right = ((side*u*c-shift)/(1+u*k) for u in (-.38, .38))
    return (right-left)*side*.76/(1-(.38*k)**2)


def outline(side, angle, shift):
    """射线与平面的交点给出左右界及随 x 线性变化的半高。逐列对上下边分段积分。"""
    c, k = cos(angle), sin(angle)*side/128
    left, right = ((side*u*c-shift)/(1+u*k) for u in (-.38, .38))

    def height(x):
        return side*.38*(side*c-k*x)/(side*c+k*shift)

    for x in range(-side//2, side//2):
        lo, hi = max(x, left), min(x+1, right)
        if hi <= lo:
            continue
        for y in range(side//2):
            a, b = sorted((height(lo)-y, height(hi)-y))
            if b <= 0:
                break
            if a >= 1:
                fraction = 1.
            elif b == a:
                fraction = a
            else:
                # 对 clamp(h-y, 0, 1) 求平均。
                fraction = ((min(1., b)**2-max(0., a)**2)/2+max(0., b-1))/(b-a)
            if fraction > 0:
                yield (64+x, 64+y), (hi-lo)*fraction
                yield (64+x, 63-y), (hi-lo)*fraction


def validate(item, case, maps):
    label, side = item["label"], item["side"]
    angle = radians(TARGETS[label])
    require(abs(item["tilt"]-radians(TILTS[label])) < 1e-6 and abs(item["target"]-angle) < 1e-6, "倾角不符")
    roi = scope(side, label)
    exact = trapezoid(side, angle, item["offset"])
    case["projection"] = exact
    reference = dict(outline(side, angle, item["offset"]))
    require(abs(sum(reference.values())-exact) < 1e-7, "分段积分合计错误")
    partial = [p for p, w in reference.items() if 0 < w < 1-1e-9]
    case["outline_pixels"] = len(partial)
    for mode, row in item["runs"].items():
        data = row["data"]
        area = data["area"]
        geom = {(x, y): w for x, y, w in row["geometry"]}
        require(len(geom) == len(row["geometry"]) and geom.keys() <= set(roi)
                and all(0 <= w <= 1 for w in geom.values())
                and all(w <= geom[x, y]+1e-9 for x, y, w, *_ in row["readings"])
                and abs(sum(geom.values())-data["refined"]["geometry_effective_pixels"]) < 1e-6,
                "轮廓或可见面积不符")
        err = sum(geom.values())-exact
        residual = [abs(geom.get(p, 0)-reference[p]) for p in partial]
        case["results"][mode].update(geometry_error=err, outline_mae=sum(residual)/len(partial),
                                     outline_peak=max(residual))
        if mode.startswith("SURFACE"):
            require(max(residual) < 1e-5 and abs(err) < .002, "目标面积与独立梯形投影不符")
            require(area["surface"] and area["pixels"]+area["fallback_pixels"] == len(row["plan"])
                    and area["target_edges"] > 0 and area["mask_edges"] > 0
                    and area["cells"] <= 128*area["pixels"] and area["shade_points"] <= data["used"],
                    "目标或遮挡轮廓积分异常")
            if maps and angle:
                lo, hi = area["lod_range"]
                require(hi-lo > .1, "子点导数未变化")
        elif angle:
            require(not area["pixels"], "旧模式未回退")
    row = item["receiver"]
    data = row["data"]
    require(data["budget"] == data["used"] == 0 and data["receiver_points"] == POINTS
            and row["receivers"].keys() == data["receivers"].keys() == POINTS.keys()
            and isfinite(row["seconds"]) and row["seconds"] > 0, "分布或开销不符")
    case["receiver_seconds"] = row["seconds"]
    for name, points in POINTS.items():
        rows = row["receivers"][name]
        stats = data["receivers"][name]
        _, total = _read(rows, roi, maps)
        require(len(rows) == stats["covered_pixels"] and abs(total-stats["effective_pixels"]) < 1e-7
                and all((w*len(points)).is_integer() for _, _, w, *_ in rows)
                and (not maps or stats["shade_points"] == round(total*len(points))), "接收端合计错误")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path, help="D3D11 双图集目录")
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    cases = review(args.folder, receipt, CASES, scope, MODES)
    for item, case in zip(receipt["cases"], cases, strict=True):
        validate(item, case, bool(receipt["sources"]))
    report = dict(cases=cases, restored=True)
    if args.devices:
        if __package__:
            from ._surface_device import devices
        else:
            from _surface_device import devices
        report["devices"] = devices(args.devices, receipt)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
