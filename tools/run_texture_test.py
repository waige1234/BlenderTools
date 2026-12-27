"""第六阶段第三批。独立后台验证局部贴图，或用 --review 离线核对本次目录。"""

import argparse
from hashlib import sha256
import json
from math import dist
from pathlib import Path

if __package__:
    from .run_material_test import BLUE, GRAY, GREEN, PINK, _launch, png, raster, read, require
else:
    from run_material_test import BLUE, GRAY, GREEN, PINK, _launch, png, raster, read, require


LINEAR = (188/255,)*3
CASES = dict(before=BLUE, cancelled=BLUE, isolate=BLUE, gray=GRAY, disk=GRAY, offline=GRAY,
             external=LINEAR, confirmed=GRAY, restored=BLUE, linear=LINEAR, packed_priority=GREEN,
             packed=GREEN, missing=PINK, repair=GREEN, unrepaired=PINK, after=BLUE)
CONFLICTS = ("changed_bytes", "lost_donor", "original_file", "copy_space", "donor_space", "new_user", "custom", "dirty")


def check_row(label, row, baseline, hashes):
    expected = CASES[label]
    missing = label in ("missing", "repair", "unrepaired")
    isolated = label not in ("before", "cancelled", "restored", "missing", "unrepaired", "after")
    require(len(row["samples"]) == 2 and all(len(rgb) == 3 and dist(rgb, wanted) < .008
            for rgb, wanted in zip(row["samples"], (expected, PINK if missing else BLUE))), label+" pixels")
    state, report, blue = row["state"], row["textures"], row["blue"]
    require(report["complete"] and report["total"] == 4 and report["images"] == 3+isolated
            and report["mismatches"] == (expected == LINEAR) and report["missing"] == (missing or label == "offline")
            and report["connections"] == {"OUTPUT": 1, "UNUSED": 3}, label+" scan")
    require(blue["total"] == 2+isolated and blue["nodes"] == 1 and blue["image"]["users"] == 1
            and blue["image"]["missing"] == missing and blue["image"]["color_space"] == "sRGB", label+" sharing")
    if label == "missing":
        require(blue["image"]["has_data"], "missing should retain cache in this sample")
    original = baseline["slots"][0][1]
    require(row["original"] == original and (row["active"] != original) == isolated and
            state["slots"] == [["OBJECT" if isolated else "DATA", row["active"]], ["DATA", original]]
            and state["nodes"] == baseline["nodes"]+2*isolated and
            state["materials"] == baseline["materials"]+isolated and
            len(state["images"]) == len(baseline["images"])+isolated, label+" scope")
    a, = [r for r in report["items"] if r["path"] == ["A", "Inner"]]
    b, = [r for r in report["items"] if r["path"] == ["B", "Inner"]]
    image = a["image"]
    require(a["connection"] == "OUTPUT" and b["connection"] == "UNUSED" and
            b["image"]["uid"] == blue["image"]["uid"] and
            image["is_data"] == (expected == LINEAR) and image["space_match"] == (expected != LINEAR),
            label+" branch")
    if isolated:
        src = row["after"]["source"]
        file = "blue.png" if expected == BLUE else "green.png" if expected == GREEN else "gray.png"
        require(image["uid"] == src["image_uid"] and src["image_uid"] not in [i[0] for i in baseline["images"]]
                and image["status"] == "PACKED" and image["file"] == file and image["users"] == 1
                and src["packed"] and src["sha256"] == hashes[file] and src["size"] == [2, 2]
                and src["color_space"] == ("Non-Color" if label == "linear" else "sRGB")
                and row["after"]["group_uids"][-1] == a["tree"]["uid"], label+" image copy")
    else:
        require(not row["after"] and state == baseline and image["uid"] == blue["image"]["uid"], label+" restore")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    receipt = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and
            receipt["frames"] == list(CASES) and receipt["restored"], "incomplete run")
    require(receipt["plan"]["copies"] == 4 and receipt["preview"]["restored"] and
            not receipt["preview"]["recovery"], "preview")
    events = receipt["events"]
    for name in CONFLICTS:
        e = events[name]
        require(e["code"] == "RESTORE_CONFLICT" and e["details"]["recovery_started"] is False
                and not e["details"]["restored"], name)
    for name, code in dict(stale="STALE_PLAN", space="COLOR_SPACE", identity="IDENTITY_MISMATCH",
                           missing_donor="IMAGE_UNAVAILABLE", self_missing="IMAGE_UNAVAILABLE",
                           consumed="UNKNOWN_RECOVERY", interrupt="CANCELLED", decode="DECODE_FAILED").items():
        require(events[name]["code"] == code, name)
    require(events["interrupt"]["details"]["restored"] and events["decode"]["details"]["restored"], "cancel")
    hashes = {}
    for file, rgb in (("blue.png", (0, 0, 255)), ("gray.png", (128, 128, 128)), ("green.png", (0, 255, 0))):
        data = (root/file).read_bytes()
        require(data == png(rgb), "source changed")
        hashes[file] = sha256(data).hexdigest()
    frames, rows, unique = {}, {}, {}
    for label in CASES:
        row = read(root/(label+".json"))
        data = (root/("render-"+label+".png")).read_bytes()
        require(sha256(data).hexdigest() == row["sha256"] and
                data[16:24] == bytes.fromhex("0000002000000010"), "changed PNG")
        rows[label] = row
        check_row(label, row, rows["before"]["state"], hashes)
        frames[label] = raster(data)
        key = tuple(tuple(x) for x in row["samples"])
        require(unique.setdefault(key, frames[label]) == frames[label], label+" raster")
    require(frames["before"] == frames["after"] and len(set(frames.values())) == 6, "raster restore")
    return dict(pid=receipt["pid"], build=receipt["build"], version=receipt["version"], restored=True,
                samples={k: v["samples"] for k, v in rows.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--blender")
    mode.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_texture_edit.py")
    print(json.dumps(review(output), allow_nan=False))
