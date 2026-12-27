"""独立工厂后台验收烘焙预检，离线核对目标来源、保护、恢复与实际 PNG。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_image_exchange_test import png
    from .run_material_test import _launch, read, require
    from .run_render_test import decode
else:
    from run_image_exchange_test import png
    from run_material_test import _launch, read, require
    from run_render_test import decode


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    report = read(root/"receipt.json")
    require(report["restored"] and read(folder/"exit.json") == dict(pid=report["pid"], code=0), "host")
    require({p.name for p in root.iterdir()} == {"atlas.png", "swap.png", "repeat.png", "reference.png",
                                                 "receipt.json"}, "unexpected output")
    require((root/"reference.png").read_bytes() == png((20, 70, 180)), "external image")
    plans, runs = report["plans"], report["runs"]
    errors = dict(missing_uv="MISSING_UV", no_folder="UNSAFE_OUTPUT", wrong_count="OUTPUT_COUNT",
                  duplicate="DUPLICATE_OUTPUT", selection="ACTIVE_SELECTION", transfer="UNSUPPORTED_SETTINGS",
                  hidden="NOT_RENDERABLE", outside="OUTSIDE_UV", collapsed="DEGENERATE_UV", empty_slot="EMPTY_SLOT",
                  inactive_node="NO_ACTIVE_IMAGE_NODE", unselected="INACTIVE_TARGET", feedback="TARGET_IN_SHADER",
                  empty_target="NO_TARGET_IMAGE", missing_file="IMAGE_MISSING", source_collision="OUTPUT_OCCUPIED",
                  occupied="OUTPUT_OCCUPIED")
    require(set(plans) == set(errors) | {"source", "default", "different_layers", "truncated", "split",
                                         "external", "packed"}, "cases")
    for name, data in plans.items():
        require(data["scope"] == "ISOLATED_COPY" and not data["in_place_allowed"]
                and data["ready"] == (name not in errors) and not data["output"]["reserved"], name)
        if name in errors:
            require(errors[name] in data["blockers"], name)
    source = plans["source"]
    image, = source["images"]
    require([r["link"] for r in source["slots"]["items"]] == ["DATA", "OBJECT"]
            and all(r["faces"] == 1 and r["image_uid"] == image["uid"] and r["node"] == "Target"
                    for r in source["slots"]["items"]), "assigned targets")
    require(source["uv"]["active"] == source["uv"]["render"] == "Swap"
            and source["uv"]["target"] == "Atlas" and source["uv"]["diagnostic"]["islands"] == 1
            and plans["different_layers"]["uv"]["active"] == "Atlas"
            and plans["different_layers"]["uv"]["target"] == "Swap", "UV")
    require({"SHARED_MESH", "SHARED_MATERIAL", "SHARED_IMAGE", "UNSAVED_PIXELS", "EXISTING_CONTENT",
             "SAME_TARGET_MULTIPLE_SLOTS"} <= set(source["warnings"]) and source["mesh_user_count"] == 2
            and all(m["objects"] == 2 for m in source["materials"]) and image["references_total"] == 2
            and image["size"] == [32, 16] and image["slots"] == [0, 1], "sharing")
    require(plans["truncated"]["images"][0]["references_truncated"]
            and image["pixels"]["status"] == "VARIED" and image["dirty"]
            and plans["default"]["images"][0]["pixels"]["status"] == "NOT_REQUESTED"
            and plans["missing_file"]["images"][1]["pixels"]["status"] == "NOT_LOADED"
            and plans["external"]["images"][1]["status"] == "EXISTS"
            and plans["packed"]["images"][1]["status"] == "PACKED", "content")
    require(source["output"]["permission"] == "ALLOWED" and len(source["output"]["files"]) == 1
            and len(plans["split"]["output"]["files"]) == 2, "destination")
    ids = {uid for group in report["before"]["ids"] for uid, _ in group}
    require(set(runs) == {"cancel", "atlas", "swap", "repeat"} and runs["cancel"]["cancelled"], "runs")
    for name, run in runs.items():
        new = {run["copy"], run["mesh"], run["target"], *run["materials"]}
        require(len(new) == 5 and not ids.intersection(new) and run["status"] == ["FINISHED"] and run["restored"]
                and run["before"] != run["after"] and run["source"] == report["before"]["image"][-1]
                == image["pixels"]["sha256"], "isolation "+name)
        if name != "cancel":
            raw = (root/(name+".png")).read_bytes()
            rgb = decode(raw, 32, 16)
            red, green = bytes([255, 0, 0])*16, bytes([0, 255, 0])*16
            require(sha256(raw).hexdigest() == run["sha256"]
                    and rgb == (green+red if name == "swap" else red+green)*16, "pixels "+name)
    require(runs["cancel"]["after"] == runs["atlas"]["after"] == runs["repeat"]["after"]
            != runs["swap"]["after"], "buffer comparison")
    return dict(pid=report["pid"], build=report["build"], restored=True, plans=len(plans), blocked=len(errors),
                bakes=len(runs), delivered=3, cancelled_before_save=1, pixels_per_image=512,
                source=image["pixels"]["sha256"], atlas=runs["atlas"]["after"], swap=runs["swap"]["after"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output if args.review else _launch(args.blender, args.output, "blender_bake.py"))))
