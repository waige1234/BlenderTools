"""独立后台或工厂窗口烘焙执行验收。复核模式只读取已有结果。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import read, require, _launch
    from .run_viewport_test import launch
    from .run_render_test import decode
    from .run_image_exchange_test import png
else:
    from run_material_test import read, require, _launch
    from run_viewport_test import launch
    from run_render_test import decode
    from run_image_exchange_test import png


RED = bytes([255, 0, 0])*16
GREEN = bytes([0, 255, 0])*16
BLACK = bytes(48)


def _image(path, line, receipt=None):
    raw = path.read_bytes()
    pixels = decode(raw, 32, 16)
    require(pixels == line*16, str(path))
    if receipt is not None:
        require(receipt["file"] == path.name and len(raw) == receipt["bytes"]
                and receipt["sha256"] == sha256(raw).hexdigest(), "published file")
    return sha256(pixels).hexdigest()


def _window(root, report):
    stop, done = report["cancel"], report["complete"]
    require(stop["escape"] and stop["running"] and stop["started"] < stop["sent"] < stop["ended"]
            and not done["escape"], "running Esc")
    error = stop["result"]["error"]
    details = error["details"]
    require(error["code"] == "CANCELLED" and details["events"] == ["pre", "cancel"]
            and details["started"] and details["restored"] and not details["delivered"]
            and details["staging"] is None and details["phase"] == "BAKE", "cancel")
    result = done["result"]["data"]
    require(result["events"] == ["pre", "complete"] and result["restored"] and not result["resumed"]
            and result["delivered"] == ["complete.png"] and result["staging"] is None
            and {p.name for p in root.iterdir()} == {"receipt.json", "complete.png"}, "complete")
    return dict(escape=True, atlas=_image(root/"complete.png", RED+GREEN, result["files"][0]),
                cancelled=1, delivered=1)


def _background_review(root, report):
    events, results = report["events"], report["results"]
    require({k: v["code"] for k, v in events.items()} == dict(
        tamper="STALE_PLAN", pixels="STALE_PLAN", material="STALE_PLAN", uv="STALE_PLAN", disk="STALE_PLAN",
        window="BAKE_BLOCKED", again="STALE_PLAN", occupied="BAKE_BLOCKED", duplicate="BAKE_BLOCKED",
        during="RESTORE_CONFLICT", still_changed="RESTORE_CONFLICT", consumed="UNKNOWN_RECOVERY",
        save="BAKE_FAILED", partial="DELIVERY_FAILED", late="OUTPUT_OCCUPIED", resume_changed="SOURCE_CHANGED",
        damaged="INVALID_RENDER", published="UNKNOWN_RECOVERY"), "failure modes")
    calls = report["calls"]
    require([c["uv"] for c in calls] == ["Atlas", "Swap", "Atlas", "Atlas", "Atlas"]
            and [len(set(c["images"])) for c in calls] == [1, 1, 1, 2, 2]
            and all(c["object"] != report["base"]["active"] for c in calls), "isolated invocations")
    require(not events["during"]["details"]["restored"] and results["recover"]["restored"]
            and results["recover"]["staging"] is None, "recovery")
    saved, partial = (events[k]["details"] for k in ("save", "partial"))
    require(saved["phase"] == "SAVE" and not saved["delivered"] and saved["restored"]
            and partial["restored"] and partial["phase"] == "DELIVER" and partial["delivered"] == ["left.png"]
            and partial["remaining"] == ["right.png"], "partial")
    stage = root/Path(saved["staging"]).name
    require(stage.name.startswith("bt-bake-") and {p.name for p in stage.iterdir()} == {"kept.png"}
            and {f.name for f in root.iterdir()} == {"receipt.json", "atlas.png", "swap.png", "source.png",
                "held.png", "left.png", "right.png", "foreign.bin", "damaged.bin", stage.name}, "root")
    require((root/"source.png").read_bytes() == png((180, 70, 20))
            and (root/"held.png").read_bytes() == png((20, 70, 180))
            and (root/"foreign.bin").read_bytes() == b"external"
            and (root/"damaged.bin").read_bytes() == b"damaged", "external content")
    info = (root/"left.png").stat()
    require(report["first"] == [info.st_ino, info.st_mtime_ns, sha256((root/"left.png").read_bytes()).hexdigest()],
            "first file identity")
    require(results["resumed"]["resumed"] and results["resumed"]["delivered"] == ["left.png", "right.png"]
            and all(x["restored"] and x["staging"] is None for x in results.values()), "resume")
    a = _image(root/"atlas.png", RED+GREEN, results["atlas"]["files"][0])
    b = _image(root/"swap.png", GREEN+RED, results["swap"]["files"][0])
    c = _image(root/"left.png", RED+BLACK, results["resumed"]["files"][0])
    e = _image(root/"right.png", BLACK+GREEN, results["resumed"]["files"][1])
    require(_image(stage/"kept.png", RED+BLACK) == c, "retained")
    return dict(calls=len(calls), protections=len(events), atlas=a, swap=b, left=c, right=e, delivered=4, retained=1)


def review(folder, window=False):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    report = read(root/"receipt.json")
    require(report.get("restored") and read(folder/"exit.json") == dict(pid=report["pid"], code=0),
            report.get("error", "host"))
    details = (_window if window else _background_review)(root, report)
    return dict(pid=report["pid"], build=report["build"], restored=True, **details)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("--window", action="store_true", help="工厂窗口的原生 Esc 取消与完成回调")
    parser.add_argument("output")
    args = parser.parse_args()
    if args.blender:
        if args.window:
            launch(args.blender, args.output, bake=True)
        else:
            _launch(args.blender, args.output, "blender_bake_execution.py")
    print(json.dumps(review(args.output, args.window)))
