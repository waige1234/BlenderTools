"""检查双遮罩、局部自遮挡与历史 LOD 预测，按运动段独立冷启动。"""

import argparse
from hashlib import sha256
import json
from math import cos, radians, sin
from pathlib import Path

if __package__:
    from .review_atlas_layers import CASES as PREVIOUS, TARGETS, TILTS, WIDTH, POINTS, STEPS, base
    from .review_atlas_motion import require, review
else:
    from review_atlas_layers import CASES as PREVIOUS, TARGETS, TILTS, WIDTH, POINTS, STEPS, base
    from review_atlas_motion import require, review


CASES = PREVIOUS[1:]
MODES = ("STRATIFIED4", "STACK4", "STRATIFIED12", "STACK12")


def projection(side, angle, shift):
    # 后片梯形与前片矩形的并集。此样例前片的上下边始终位于梯形高度范围内。
    c, k = cos(angle), sin(angle)*side/128
    a, b = ((side*u*c-shift)/(1+u*k) for u in (-.38, .38))
    x, y = ((side*u-shift)/.78 for u in (.085, .335))
    h = side*.25/.78
    overlap = max(0., min(b, y)-max(a, x))*h
    return base.trapezoid(side, angle, shift)+h*h-overlap, overlap


def validate(item, case, reset=False, guarded=False):
    label, side = item["label"], item["side"]
    angle = radians(TARGETS[label])
    require(abs(item["target"]-angle) < 1e-6 and abs(item["tilt"]-radians(TILTS[label])) < 1e-6
            and abs(item["width"]-WIDTH[label]) < 1e-6, "投影不符")
    roi = base.scope(side, label)
    exact, hidden = projection(side, angle, item["offset"])
    case["self_overlap"] = hidden
    require(abs(item["patch_z"]-.22*item["distance"]) < 1e-6, "近片深度不符")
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
        if mode.startswith("STACK"):
            area = data["area"]
            require(area["surface"] and area["triangles"] == 4 and area["textures"] == 2
                    and area["pixels"]+area["fallback_pixels"] == len(row["plan"])
                    and min(area["target_edges"], area["mask_edges"], area["self_pixels"], area["joint_pixels"]) > 0
                    and area["shade_points"] <= data["used"] and abs(err) < .002
                    and 0 < area["hidden_area"] <= hidden+.002, item["name"]+" 轮廓积分未通过")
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
        method = name.upper() if name in ("analytic", "quad") else "HISTORY" if item["step"] % 3 and not reset else "QUAD"
        if guarded and method == "QUAD" and name in ("HARDWARE", "WARP"):
            method = "BASELINE"
            require(stats["device"] == name and "previous_frame" not in stats
                    and stats["predicted"]+stats["uncalibrated"] == stats["shade_points"], "标定归属不符")
        elif method == "HISTORY":
            require(stats["device"] == name and stats["previous_frame"] == item["frame"]-1
                    and stats["predicted"]+stats["uncalibrated"] == stats["shade_points"], "历史归属不符")
        elif name in ("HARDWARE", "WARP"):
            require(rows == row["receivers"]["quad"], "首帧引入了历史")
        require(stats["method"] == method
                and stats["shade_points"] > 0 and abs(total-stats["effective_pixels"]) < 1e-7
                and (positions is None or positions == weights), "校正改变了透光或采样位置")
        positions = weights


def main(patterns=CASES, dynamic=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path)
    parser.add_argument("--lod", type=Path)
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    require(receipt["sources"] and receipt["lod_digest"], "缺少图集或层级")
    shift_at = getattr(dynamic, "shift_at", None)
    cases = review(args.folder, receipt, patterns, base.scope, MODES, shift_at)
    previous = None
    for item, case in zip(receipt["cases"], cases, strict=True):
        reset = dynamic.verify(item, previous) if dynamic else False
        validate(item, case, reset, bool(shift_at))
        previous = item
    report = dict(cases=cases, restored=True)
    if hasattr(dynamic, "optics"):
        report["optics"] = dynamic.optics(args.folder, receipt)
    if args.devices or args.lod:
        if __package__:
            from ._stack_device import devices
        else:
            from _stack_device import devices
        require(args.devices and args.lod, "需要同时指定设备图集和层级回执")
        raw = args.lod.read_bytes()
        require(sha256(raw).hexdigest() == receipt["lod_digest"], "层级文件变化")
        report["devices"] = devices(args.devices, receipt, json.loads(raw), dynamic.signals if dynamic else None,
                                    guarded=bool(shift_at))
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
