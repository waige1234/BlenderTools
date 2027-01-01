"""凹形目标、两层遮挡与接收端 LOD 的逐帧复测。"""

import argparse
import json
from pathlib import Path

if __package__:
    from . import review_atlas_surface as base
    from .review_atlas_motion import STEPS, require, review
else:
    import review_atlas_surface as base
    from review_atlas_motion import STEPS, require, review


CASES = (*base.CASES, ("wide", 45, True, 24))
TARGETS = dict(base.TARGETS, wide=-40)
TILTS = dict(base.TILTS, wide=25)
WIDTH = dict(flat=.18, forward=.38, back=.18, slit=.38, wide=.38)
MODES = ("STRATIFIED4", "LAYERED4", "STRATIFIED12", "LAYERED12")
POINTS = {k: base.POINTS["rotated"] for k in ("analytic", "quad", "HARDWARE", "WARP")}


def projection(side, angle, shift):
    c, k = base.cos(angle), base.sin(angle)*side/128
    # 右上角缺口从目标宽度的 5/8 开始，高为当地半高。
    left, right = ((side*u*c-shift)/(1+u*k) for u in (.095, .38))
    notch = (right-left)*side*.19*(1/(1+.095*k)+1/(1+.38*k))
    return base.trapezoid(side, angle, shift)-notch


def validate(item, case):
    label, side = item["label"], item["side"]
    angle = base.radians(TARGETS[label])
    require(abs(item["target"]-angle) < 1e-6 and abs(item["tilt"]-base.radians(TILTS[label])) < 1e-6
            and abs(item["width"]-WIDTH[label]) < 1e-6, "投影不符")
    roi = base.scope(side, label)
    exact = projection(side, angle, item["offset"])
    case["projection"] = exact
    for mode, row in item["runs"].items():
        data = row["data"]
        geom = {(x, y): w for x, y, w in row["geometry"]}
        require(len(geom) == len(row["geometry"]) and geom.keys() <= set(roi)
                and all(0 <= w <= 1 for w in geom.values())
                and all(w <= geom[x, y]+1e-9 for x, y, w, *_ in row["readings"])
                and abs(sum(geom.values())-data["refined"]["geometry_effective_pixels"]) < 1e-6,
                "轮廓或透射率异常")
        err = sum(geom.values())-exact
        case["results"][mode]["geometry_error"] = err
        if mode.startswith("LAYERED"):
            area = data["area"]
            require(area["surface"] and area["triangles"] == 4 and area["blend_planes"] == 1
                    and area["pixels"]+area["fallback_pixels"] == len(row["plan"])
                    and min(area["target_edges"], area["mask_edges"], area["attenuated_pixels"]) > 0
                    and area["shade_points"] <= data["used"] and abs(err) < .002, "轮廓积分未通过")
    row = item["receiver"]
    data = row["data"]
    require(data["budget"] == data["used"] == 0 and data["receiver_points"] == POINTS
            and "receiver_lod" not in data and row["receivers"].keys() == data["receivers"].keys() == POINTS.keys()
            and row["seconds"] > 0, "分布不符")
    case["receiver_seconds"] = row["seconds"]
    positions = None
    for name, rows in row["receivers"].items():
        weights, total = base._read(rows, roi, True)
        stats = data["receivers"][name]
        require(stats["method"] == (name.upper() if name in ("analytic", "quad") else "MEASURED")
                and stats["shade_points"] > 0 and abs(total-stats["effective_pixels"]) < 1e-7
                and (positions is None or positions == weights), "校正改变了透光或采样位置")
        positions = weights


def main():
    import sys
    from hashlib import sha256
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path)
    parser.add_argument("--lod", type=Path)
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    require(receipt["sources"] and receipt["lod_digest"], "缺少图集或层级")
    cases = review(args.folder, receipt, CASES, base.scope, MODES)
    for item, case in zip(receipt["cases"], cases, strict=True):
        validate(item, case)
    report = dict(cases=cases, restored=True)
    if args.devices or args.lod:
        if __package__:
            from ._surface_device import devices
        else:
            from _surface_device import devices
        require(args.devices and args.lod, "需要同时指定设备图集和层级回执")
        raw = args.lod.read_bytes()
        require(sha256(raw).hexdigest() == receipt["lod_digest"], "层级文件变化")
        report["devices"] = devices(args.devices, receipt, sys.modules[__name__], json.loads(raw))
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
