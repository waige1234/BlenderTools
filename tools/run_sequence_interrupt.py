"""隔离中断第二帧。复核停止证据后在新后台重建测试样例并续渲。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_still_interrupt import launch
    from .run_material_test import _launch, read, require
    from .run_render_test import decode
else:
    from run_still_interrupt import launch
    from run_material_test import _launch, read, require
    from run_render_test import decode


def _first(folder, *, stopped):
    p = folder/"stop"
    result = p/"result"
    data = read(result/"receipt.json")
    sent, status = read(p/"signal.json"), read(p/"exit.json")
    require(status["pid"] == sent["pid"] == data["pid"] == int((result/"started").read_text())
            and sent["sent"] and sent["sender"] != data["pid"] and status["code"] in (0, 1), "interrupt")
    require(data["events"] == [["pre", 1, "BT_Camera"], ["pre", 2, "Perspective"], ["cancel", 2, "Perspective"]]
            and data["stopped"] and data["restored"] and data["result"]["error"]["code"] == "CANCELLED", "events")
    error = data["result"]["error"]["details"]
    require(error["resume"] == data["resume"] and error["rendered"] == [1] and error["frame"] == 2
            and error["restored"] and error["cause"]["staging"] is None, "checkpoint")
    frames = result/"frames"
    if stopped:
        require({p.name for p in frames.iterdir()} == {"frame_000001"}, "unexpected partial output")
    image = frames/"frame_000001"/"main.png"
    info = image.stat()
    require([info.st_ino, info.st_mtime_ns, sha256(image.read_bytes()).hexdigest()] == data["first"], "first image")
    return data


def review(output):
    folder = Path(output).resolve(strict=True)
    first = _first(folder, stopped=False)
    second = read(folder/"resume"/"result"/"receipt.json")
    require(read(folder/"resume"/"exit.json") == dict(pid=second["pid"], code=0) and
            first["pid"] != second["pid"] and first["build"] == second["build"], "processes")
    require(second["events"] == [["pre", 2, "Perspective"], ["pre", 3, "BT_Camera"]] and
            second["restored"] and second["first"] == first["first"] and not second["stopped"], "resume")
    data = second["result"]["data"]
    require(data["rendered"] == [2, 3] and data["skipped"] == [1] and data["restored"]
            and data["resume"]["source"] == first["resume"]["source"]
            and data["resume"]["completed"]["1"] == first["resume"]["completed"]["1"], "prior frame")
    frames = folder/"stop"/"result"/"frames"
    require({p.name for p in frames.iterdir()} == {f"frame_{i:06d}" for i in (1, 2, 3)}, "output")
    images, lit = [], []
    for i in (1, 2, 3):
        frame = frames/f"frame_{i:06d}"
        require({f.name for f in frame.iterdir()} == {"main.png"}, "files")
        pixels = decode((frame/"main.png").read_bytes(), 240, 160)
        images.append(sha256(pixels).hexdigest())
        lit.append(sum(max(pixels[j:j+3]) >= 20 for j in range(0, len(pixels), 3)))
    require(images[0] == images[2] and 0 < lit[1] < lit[0], "camera framing")
    return dict(build=first["build"], pids=[first["pid"], second["pid"]], lit=lit, images=images,
                cancelled=2, rendered=[2, 3], skipped=[1], restored=True)


def run(blender, output):
    folder = Path(output).absolute()
    folder.mkdir()
    launch(blender, folder/"stop", sequence=True)
    _first(folder, stopped=True)
    _launch(blender, folder/"resume", "blender_sequence_interrupt.py")
    return review(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output)))
