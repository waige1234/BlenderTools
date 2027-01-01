"""逐帧复读窄缝覆盖率与帧间变化。"""

import argparse
import json
from math import isfinite
from pathlib import Path

if __package__:
    from .review_atlas_continuous import _png, require
else:
    from review_atlas_continuous import _png, require


CASES = (("diagonal", 45, False, 24), ("oblique", 30, False, 24), ("thin", 0, False, 24),
         ("cross", 45, True, 24), ("reverse", -30, True, 24))
STEPS = (0., .125, .25, 0., .75, 1.5)
MODES = ("STRATIFIED4", "AREA4", "STRATIFIED12", "AREA12")


def _read(rows, roi, maps):
    values = {}
    for x, y, weight, status, ao, normal in rows:
        require(0 <= x < 128 and 0 <= y < 128 and (x, y) not in values and 0 < weight <= 1, "坐标或权重错误")
        if maps and status != "NO_REFERENCE":
            require(0 <= ao <= 255 and 0 <= normal <= 180
                    and status == ("FAIL" if ao > 8+1e-9 or normal > 5+1e-9 else "PASS"), "图集超限不符")
        else:
            require(status == ("NO_REFERENCE" if maps else None) and ao is None and normal is None, "参考异常")
        values[x, y] = weight
    return [255*values.get(p, 0.) for p in roi], sum(values.values())


def _errors(prediction, gray, previous=None):
    errors = [a-b for a, b in zip(prediction, gray, strict=True)]
    result = dict(mae=sum(map(abs, errors))/len(errors), peak=max(map(abs, errors)),
                  missed=sum(a < 16 <= b for a, b in zip(prediction, gray)),
                  false_positives=sum(b < 16 <= a for a, b in zip(prediction, gray)))
    result.update(borderline=sum(14 <= a < 18 for a in prediction),
                  borderline_visible=sum(14 <= a < 18 and b >= 16 for a, b in zip(prediction, gray)),
                  low_misses=sum(a < 14 and b >= 16 for a, b in zip(prediction, gray)),
                  high_false_positives=sum(a >= 18 and b < 16 for a, b in zip(prediction, gray)))
    if previous:
        old, reference = previous
        delta = [abs(e-(a-b)) for e, a, b in zip(errors, old, reference, strict=True)]
        result.update(delta=sum(delta)/len(delta), delta_peak=max(delta),
                      spikes=sum(d >= 16 for d in delta),
                      wrong_switches=sum(((p >= 16) != (u >= 16)) != ((q >= 16) != (v >= 16))
                                         for p, q, u, v in zip(prediction, gray, old, reference)))
    return result


def _budget(row, mode, side, control, allow_fallback=False):
    data = row["data"]
    plan = {(x, y): n for x, y, n in row["plan"]}
    require(data["pattern"]+str(data["budget"]//side**2) == mode
            and data["budget"] == (4 if mode.endswith("4") else 12)*side**2
            and data["used"] == sum(plan.values()) <= data["budget"]
            and len(plan) == len(row["plan"]) == data["refined_pixels"] <= data["candidates"]
            and data["grid"] == 8 and data["review_grid"] == 2 and data["band"] == .36
            and data["review"] == control and isfinite(row["seconds"]) and row["seconds"] > 0, "预算或复核异常")
    primary = data["refined"]
    require(data["visibility_band"] == [14/255, 18/255]
            and sum(primary["visibility"].values()) == primary["geometry_pixels"], "临界区合计不符")
    for probe in primary["samples"]:
        w = probe["weight"]
        require(probe["visibility"] == ("LOW" if w < 14/255 else "HIGH" if w >= 18/255 else "BORDERLINE"),
                "探针临界区不符")
    histogram = {k["points"]: k["pixels"] for k in data["allocation"]}
    require(all(n in histogram for n in plan.values())
            and all(v == sum(t == k for t in plan.values()) for k, v in histogram.items()), "分配异常")
    if mode.startswith("AREA"):
        area = data["area"]
        if allow_fallback and not area["pixels"]:
            require(area["fallback_pixels"] == len(plan) and not area["shade_points"], "回退数不符")
            return
        require(0 < area["pixels"] <= area["cells"] <= (128 if area.get("projective") else 64)*area["pixels"]
                and area["pixels"]+area["fallback_pixels"] == len(plan)
                and 0 <= area["shade_points"] <= data["used"], "面积估算未生效")


def review(folder, receipt, patterns=CASES, scope=None, modes=MODES, shift_at=None):
    require(receipt["restored"] is True and receipt["samples"] == 512 and receipt["filter"] == "BOX"
            and receipt["device"] == "CPU" and receipt["pid"] > 0 and receipt["build"], "环境或恢复异常")
    cases = []
    specs = [(s, k, i) for s in (64, 48, 32) for k, *_ in patterns for i in range(len(STEPS))]
    for (side, label, i), item in zip(specs, receipt["cases"], strict=True):
        name = f"{side}_{label}_{i}"
        offset = shift_at(label, i) if shift_at else STEPS[i]
        require(item["side"] == side and item["label"] == label and item["name"] == name
                and item["restored"] is True and item["step"] == i and item["frame"] == i+1
                and item["offset"] == offset and abs(item["camera_x"]-2*offset/side) < 1e-7
                and abs(item["distance"]-256/side) < 1e-5 and tuple(item["runs"]) == modes, "场景不符")
        rgb = _png(folder/name/"main.png", 128, item["sha256"])
        require(rgb[::3] == rgb[1::3] == rgb[2::3], "非灰度")
        start = 64-side//2
        # 两平面的视差使遮罩最多左移 3 像素。固定屏幕窗口，仅统计始终在两者内部的像素。
        roi = [(x, y) for y in range(start, start+side) for x in range(start, start+side-3)]
        if scope:
            roi = list(scope(side, label))
        gray = [rgb[3*(128*y+x)] for x, y in roi]
        require(0 < sum(gray) < 255*len(gray), "空白或全亮")
        control = item["runs"][modes[0]]["data"]["review"]
        hold, total = _read(item["review"], roi, bool(receipt["sources"]))
        require(abs(total-control["effective_pixels"]) < 1e-7, "复核合计不符")
        if i % 3 == 0:
            previous = {}
        results, current = {}, {}
        for mode, row in item["runs"].items():
            _budget(row, mode, side, control, allow_fallback="SURFACE4" in modes)
            data = row["data"]
            values, total = _read(row["readings"], roi, bool(receipt["sources"]))
            require(abs(total-data["refined"]["effective_pixels"]) < 1e-7, "加密合计不符")
            results[mode] = dict(**_errors(values, gray, previous.get(mode)), seconds=row["seconds"],
                                 used=data["used"], taps=row["taps"], area=data.get("area"))
            current[mode] = values, gray
        if i == 0:
            anchor = current
        if i == 3:
            require(current == anchor, "返回起点与首次成图或查询不一致")
        previous = current
        cases.append(dict(name=name, positions=len(roi), speed=.125 if i < 3 else .75,
                          review=_errors(hold, gray), results=results))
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
        report["devices"] = devices(args.devices, receipt, CASES, STEPS)
    print(json.dumps(report, allow_nan=False))


if __name__ == "__main__":
    main()
