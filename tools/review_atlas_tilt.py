"""倾斜网片与移动相机的透光及串色复核。"""

import argparse
import json
from math import cos, radians, sin
from pathlib import Path

if __package__:
    from .review_atlas_motion import STEPS, require, review
else:
    from review_atlas_motion import STEPS, require, review


TILTS = {"flat": 0, "forward": 25, "back": -40, "slit": 25}
CASES = (("flat", 45, True, 24), ("forward", 45, True, 24), ("back", 45, True, 24),
         ("slit", 30, False, 24))


def scope(side, label):
    """用相机射线和平面交点独立计算各帧共同的完整内部像素。"""
    angle = radians(TILTS[label])
    c, k = cos(angle), sin(angle)*side/128
    start = 64-side//2
    for x in range(side-3):
        for y in range(side):
            inside = True
            for i in (x, x+1):
                ray = i/side-.5
                for shift in (0., max(STEPS)):
                    u = (ray+2*shift/side)/(c-ray*k)
                    height = max(abs(y/side-.5), abs((y+1)/side-.5))
                    if abs(u) > .5+1e-9 or height*(1+u*k) > .5+1e-9:
                        inside = False
            if inside:
                yield x+start, y+start


def validate(item):
    tilted = bool(TILTS[item["label"]])
    require(abs(item["tilt"]-radians(TILTS[item["label"]])) < 1e-6, "倾角不符")
    for mode, row in item["runs"].items():
        if not mode.startswith("AREA"):
            continue
        area = row["data"]["area"]
        require(area["projective"] is tilted, "透视分支不符")
        failed = {(x, y): (ao, normal) for x, y, w, status, ao, normal in row["readings"] if status == "FAIL"}
        markers = {(x, y): keys for x, y, keys in row["confirmation"]}
        require(len(markers) == len(row["confirmation"]) == area["confirmed"]+area["disputed"]
                and sum(bool(v) for v in markers.values()) == area["confirmed"], "确认数不符")
        priority = {(x, y): keys for x, y, keys in row["priority"]}
        weights = {(x, y): w for x, y, w, *_ in row["readings"]}
        require(row["data"]["receiver_samples"] == 144 and priority.keys() == markers.keys()
                and len(priority) == len(row["priority"]) == area["priority"]+area["review"]
                and sum(bool(v) for v in priority.values()) == area["priority"], "接收端分级错误")
        for p, keys in markers.items():
            require(p in failed and keys in ([], ["ao"], ["normal"], ["ao", "normal"]), "错误报警归属")
            a, n = failed[p]
            expected = ["ao"] if "ao" in keys else []
            if n > 5+1e-9 and weights[p]*144 >= 1:
                expected.append("normal")
            require(priority[p] == expected, "分级与覆盖、方向或合成不符")
            require(("ao" not in keys or a > 8+1e-9) and ("normal" not in keys or n > 5+1e-9), "确认通道不符")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--devices", type=Path, help="D3D11 双图集目录")
    args = parser.parse_args()
    receipt = json.loads((args.folder/"receipt.json").read_bytes())
    cases = review(args.folder, receipt, CASES, scope)
    for item in receipt["cases"]:
        validate(item)
    report = dict(cases=cases, restored=True)
    if args.devices:
        if __package__:
            from ._subpixel_device import devices
        else:
            from _subpixel_device import devices
        report["devices"] = devices(args.devices, receipt, CASES, STEPS, TILTS, scope)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
