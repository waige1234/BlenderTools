"""独立工厂后台验证多图块替换，或用 --review 复核生成的目录。"""

import argparse
from hashlib import sha256
import json
from math import dist
from pathlib import Path

if __package__:
    from .run_material_test import _launch, png, raster, read, require
else:
    from run_material_test import _launch, png, raster, read, require


COLORS = {1001: (0, 0, 255), 1002: (255, 0, 0), 1011: (255, 255, 0), 1012: (0, 255, 255)}

GREEN = (0, 255, 0)
PINK = (255, 0, 255)
WHITE = (255, 255, 255)
# 每个状态只写相对初始四块颜色的变化。其余块及对照对象都要实测。
CASES = dict(before=({}, {}), cancelled=({}, {}), isolate=({}, {}),
             horizontal=({1002: GREEN}, {}), neighbor_missing=({1002: GREEN}, {1011: PINK}),
             confirmed=({1002: GREEN}, {}), restored=({}, {}), vertical=({1011: COLORS[1001]}, {}),
             packed_donor=({1002: COLORS[1012], 1012: WHITE}, {1012: WHITE}),
             missing=({1002: PINK}, {1002: PINK}), repair=({1002: GREEN}, {1002: PINK}),
             unrepaired=({1002: PINK}, {1002: PINK}), packed_original=({1002: GREEN}, {}), after=({}, {}))


def check_case(name, row, initial):
    left, right, state = row["left"], row["right"], row["state"]
    local = name not in {"before", "cancelled", "restored", "missing", "unrepaired", "after"}
    require(left["total"] == right["total"] == 4 and (left["image"]["uid"] != right["image"]["uid"]) == local
            and state["groups"] == initial["groups"]+2*local and state["materials"] == initial["materials"]+local
            and len(state["images"]) == len(initial["images"])+local and state["slots"][1] == initial["slots"][1]
            and state["slots"][0][0] == ("OBJECT" if local else "DATA"), name+" scope")
    require(len(row["samples"]) == 2, name+" samples")
    for index, report in enumerate((left, right)):
        wanted = {**COLORS, **CASES[name][index]}
        packed = (not index and local) or name == "packed_original"
        require(report["complete"] == (PINK not in wanted.values()) and report["image"]["packed"] == packed
                and report["image"]["users"] == 1 and report["image"]["color_space"] == "sRGB", name+" status")
        require([s["number"] for s in report["items"]] == sorted(COLORS), name+" numbers")
        for item in report["items"]:
            n = item["number"]
            rgb = row["samples"][index][str(n)]
            require((item["v"], item["u"]) == divmod(n-1001, 10) and item["required"]
                    and item["label"] == ("Upper left" if n == 1011 else str(n)), name+" metadata")
            require(item["status"] == ("PACKED" if packed else "MISSING" if wanted[n] == PINK else "EXISTS"),
                    name+" wrong tile")
            require(len(rgb) == 3 and dist(rgb, [c/255 for c in wanted[n]]) < .008, f"{name} side {index} tile {n}")
            if packed and not index:
                require(row["hashes"][str(n)] == sha256(png(wanted[n])).hexdigest(), name+" packed bytes")
    if local:
        src = row["after"]["source"]
        n = 1011 if name == "vertical" else 1002
        require(src["tile"] == n and src["image_uid"] == left["image"]["uid"] and
                src["sha256"] == row["hashes"][str(n)] and src["packed"] and src["total"] == 4 and
                src["size"] == [2, 2] and len(row["after"]["group_uids"]) == 2, name+" copy receipt")
    else:
        require(not row["hashes"] and not row["after"] and state == initial, name+" baseline")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    receipt = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and receipt["restored"]
            and receipt["temp_clean"] and receipt["frames"] == list(CASES), "incomplete receipt")
    require(receipt["plan"]["copies"] == 4 and receipt["preview"]["restored"]
            and receipt["preview"]["recovery"] is None, "preview")
    events = receipt["events"]
    for name in ("target_file", "neighbor_file", "donor", "label", "original_label", "space", "new_user"):
        event = events[name]
        require(event["code"] == "RESTORE_CONFLICT" and event["details"]["recovery_started"] is False
                and not event["details"]["restored"], name)
    for name, code in dict(required="INCOMPLETE_UDIM", unknown="UNDECLARED_TILE", color="IMAGE_SETTINGS",
                           neighbor="INCOMPLETE_UDIM", stale="STALE_PLAN", decode="DECODE_FAILED",
                           interrupt="CANCELLED", consumed="UNKNOWN_RECOVERY", self_missing="INCOMPLETE_UDIM").items():
        require(events[name]["code"] == code, name)
    require(events["interrupt"]["details"]["restored"] and events["decode"]["details"]["restored"], "cancel")
    for n, rgb in COLORS.items():
        require((root/f"Tiles.{n}.png").read_bytes() == png(rgb), "original tile")
    for name, rgb in (("blue", COLORS[1001]), ("gray", (128, 128, 128)), ("green", GREEN)):
        require((root/(name+".png")).read_bytes() == png(rgb), "source")
    rows, frames = {}, {}
    for name, expected in CASES.items():
        row = read(root/(name+".json"))
        data = (root/("render-"+name+".png")).read_bytes()
        require(sha256(data).hexdigest() == row["sha256"] and
                data[16:24] == bytes.fromhex("0000002000000010"), name+" PNG")
        rows[name] = row
        check_case(name, row, rows["before"]["state"])
        pixels = raster(data)
        key = json.dumps(expected, sort_keys=True)
        require(frames.setdefault(key, pixels) == pixels, name+" raster")
    require(len(set(frames.values())) == 7, "expected seven distinct frames")
    return dict(pid=receipt["pid"], version=receipt["version"], build=receipt["build"], restored=True,
                samples={k: row["samples"] for k, row in rows.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--blender")
    mode.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_udim_edit.py")
    result = review(output)
    result["frames"] = len(result.pop("samples"))
    print(json.dumps(result, allow_nan=False))
