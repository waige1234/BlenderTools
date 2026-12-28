"""独立工厂窗口验收临时取景与实际 CPU 渲染。不会控制现有窗口。"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import struct
import zlib

if __package__:
    from .run_material_test import read, require
    from .run_render_test import decode
else:
    from run_material_test import read, require
    from run_render_test import decode


def launch(blender, output, *, bake=False, tasks=False, record_calls=False):
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    for folder in ("prefs", "temp", "result"):
        (root/folder).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER_")}
    temp = str(root/"temp")
    env.update(BLENDER_USER_RESOURCES=str(root/"prefs"), TEMP=temp, TMP=temp, TMPDIR=temp)
    require(not (tasks and bake), "choose one window scenario")
    name = "blender_tasks.py" if tasks else ("blender_bake_window.py" if bake else "blender_viewport.py")
    script = Path(__file__).resolve().parents[1]/"tests"/name
    args = [exe, "--factory-startup", "--disable-autoexec", "--offline-mode", "--no-window-focus",
            "-noaudio", "-p", "30", "30", "940", "720", "--threads", "2",
            "--python-exit-code", "1", "--python", script, "--", root/"result"]
    if record_calls:
        if __package__:
            from .run_material_test import _record_calls
        else:
            from run_material_test import _record_calls
        _record_calls(args)
    if bake:
        args.insert(1, "--enable-event-simulate")
    with (root/"log.txt").open("xb") as log:
        process = subprocess.Popen(args, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
        code = process.wait(timeout=240)
    with (root/"exit.json").open("x") as stream:
        json.dump(dict(pid=process.pid, code=code), stream)
    require(code == 0, "inspect retained log before continuing")
    return root


def _viewport(path, size):
    # 样例的帧缓冲编码固定为单 IDAT、RGB8、逐行无滤波。
    w, h = size
    require(0 < w*h <= 16000000 and w > 0, "region size")
    raw = path.read_bytes()
    require(raw[:8] == b"\x89PNG\r\n\x1a\n", "signature")
    pos = 8
    for tag in (b"IHDR", b"IDAT", b"IEND"):
        count = int.from_bytes(raw[pos:pos+4], "big")
        end = pos+8+count
        require(raw[pos+4:pos+8] == tag and end+4 <= len(raw)
                and zlib.crc32(raw[pos+4:end]) == int.from_bytes(raw[end:end+4], "big"), "chunk")
        if tag == b"IHDR":
            require(raw[pos+8:end] == struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0), "size")
        if tag == b"IDAT":
            stream = zlib.decompressobj()
            pixels = stream.decompress(raw[pos+8:end], (w*3+1)*h+1)
            require(stream.eof and not stream.unused_data and len(pixels) == (w*3+1)*h
                    and not any(pixels[::w*3+1]), "rows")
        pos = end+4
    require(count == 0 and pos == len(raw), "trailing bytes")
    # 深色轮廓的外接框对实心视图抗锯齿变化比逐像素摘要稳定。
    stride = w*3+1
    left, top, right, bottom = w, h, 0, 0
    for y in range(h):
        row = pixels[y*stride+1:(y+1)*stride]
        for x in range(0, len(row), 3):
            if row[x] < 16 and row[x+1] < 16 and row[x+2] < 16:
                left, top = min(left, x//3), min(top, y)
                right, bottom = max(right, x//3+1), max(bottom, y+1)
    require(left < right and top < bottom, "empty silhouette")
    return [left, top, right, bottom]


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    report = read(root/"receipt.json")
    require(report.get("restored") and read(folder/"exit.json") == dict(pid=report["pid"], code=0),
            report.get("error", "host"))
    cases = report["cases"]
    names = "before ortho persp scene tracked local marker back zoom offset bound follow after".split()
    require(set(cases) == set(names) and len(list(root.iterdir())) == 5*len(names)+1, "cases")
    errors = dict(identity="NO_VIEWPORT", wrong="NO_VIEW_CAMERA", lock="UNSAFE_VIEW", stale="STALE_PLAN",
                  tamper="STALE_PLAN", cancel="CANCELLED", busy="BUSY", frame="RESTORE_CONFLICT",
                  external="RESTORE_CONFLICT")
    errors.update({"used_"+s: "UNKNOWN_RECOVERY" for s in ("ortho", "persp", "scene", "local", "zoom", "offset")})
    require({k: v["code"] for k, v in report["errors"].items()} == errors
            and report["errors"]["cancel"]["details"]["restored"], "conflict tests")
    a, b = report["before"]["camera"], report["forecast"]["camera"]["uid"]
    require(a != b and report["forecast"]["marker"]["frame"] == 5, "distinct cameras")
    reference, lit, boxes = {}, {}, {}
    for name in names:
        case = cases[name]
        view = case["view"]
        space = view["items"][0]
        frame = 5 if name in ("tracked", "marker") else 7 if name == "back" else 2
        scene = b if frame == 5 else a
        local = name in ("local", "marker", "back", "zoom", "offset", "bound")
        bound = b if local else scene
        camera_view = name not in ("before", "after", "ortho", "persp", "bound")
        require(view["frame"] == frame and view["render_camera"]["uid"] == scene
                and view["prediction"]["camera"]["uid"] == scene and space["settings"]["local"] == local
                and space["viewport_render_camera"]["uid"] == bound and not space["risks"]
                and space["local_render_override"] == (scene != bound)
                and space["regions"] == [case["size"]], name)
        require((space["viewing_camera"]["uid"] == bound if camera_view else space["viewing_camera"] is None)
                and space["matches_render"] == ((scene == bound) if camera_view else None), "viewing "+name)
        boxes[name] = _viewport(root/(name+"_view.png"), case["size"])
        for mode in ("", "off", "on", "outside"):
            suffix = "_"+mode if mode else ""
            raw = (root/(name+suffix+".png")).read_bytes()
            require(sha256(raw).hexdigest() == case[mode or "pixels"]["sha256"], "file")
            image = decode(raw, 120, 80)
            target = "B" if (scene if mode == "outside" else bound) == b else "A"
            require(reference.setdefault(target, image) == image, name+suffix)
            lit[target] = sum(max(image[i:i+3]) >= 20 for i in range(0, len(image), 3))
    require(lit["A"] > lit["B"] > 0 and cases["before"]["view"] == cases["after"]["view"], "restore")
    for pair in ("before after", "before bound", "scene follow", "local marker", "marker back", "tracked local"):
        x, y = pair.split()
        require(max(abs(i-j) for i, j in zip(boxes[x], boxes[y])) <= 2, pair)
    widths = {k: v[2]-v[0] for k, v in boxes.items()}
    require(widths["before"] < widths["ortho"] < widths["persp"] and
            widths["scene"] > widths["local"] and widths["zoom"] > widths["local"]
            and abs(widths["offset"]-widths["local"]) <= 2
            and boxes["offset"][0] < boxes["local"][0]-20, "framing")
    return dict(pid=report["pid"], build=report["build"], restored=True, lit=lit, boxes=boxes,
                cases=len(names), renders=len(names)*4, protections=len(errors),
                images={k: sha256(v).hexdigest() for k, v in reference.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output if args.review else launch(args.blender, args.output))))
