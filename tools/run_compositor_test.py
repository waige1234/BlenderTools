"""工厂后台验证场景合成树，或离线复核所有 PNG 和只读回执。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, raster, read, require
else:
    from run_material_test import _launch, raster, read, require


BLUE, RED = (0, 0, 255), (255, 0, 0)
YELLOW, CYAN = (255, 255, 0), (0, 255, 255)
GRAY = (188, 188, 188)
CASES = dict(before=(YELLOW, BLUE, CYAN), disabled=(BLUE, None, None), bypass=(BLUE, BLUE, RED),
             half=(GRAY, BLUE, GRAY), red=(CYAN, RED, CYAN), switch=(CYAN, BLUE, CYAN),
             muted=(YELLOW, None, None), unlinked=(YELLOW, BLUE, None), frame=(YELLOW, BLUE, CYAN),
             plain=(YELLOW, BLUE, CYAN), after=(YELLOW, BLUE, CYAN))


def check_png(raw, color):
    """对合成的纯色 RGB8 小图按行核验 PNG 五种滤波，独立于 Blender 像素回读。"""
    require(raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[16:29] == bytes.fromhex("00000020000000100802000000"), "PNG")
    data = raster(raw)
    require(len(data) == 16*97, "image size")
    for y in range(16):
        line = data[y*97:(y+1)*97]
        mode = line[0]
        require(mode <= 4, "invalid filter")
        for i, actual in enumerate(line[1:]):
            value = color[i % 3]
            left, up = (value if i >= 3 else 0), (value if y else 0)
            # 对纯色图，Paeth 在首行选左、首列选上，其余预测均等于当前色。
            predicted = (0, left, up, (left+up)//2, left or up)[mode]
            require(actual == (value-predicted) % 256, "unexpected RGB byte")


def validate(name, case, root):
    summary = case["summary"]
    active = name != "disabled"
    require(summary["current"] and summary["use_compositing"] == active and summary["active_layer"] == "Blue"
            and summary["scene_users"] == 2 and summary["layer_nodes"] == 2 and summary["file_nodes"] == 1
            and summary["group_instances"] == 4 and summary["graph"]["complete"]
            and summary["graph"]["output"] == "Result" and summary["view_transform"] == "Standard"
            and [v["name"] for v in summary["items"]] == ["Blue", "Red"]
            and summary["items"][1]["material_override"]["name"] == "Red", name+" scene")
    a, b = case["nodes"]["items"]
    require(a["tree"] == b["tree"] and a["path"] == ["A", "Inner"] and b["path"] == ["B", "Inner"]
            and (a["connection"], b["connection"]) ==
            (("UNUSED", "OUTPUT") if name == "switch" else ("OUTPUT", "UNUSED"))
            and a["file_connection"] == "UNUSED" and b["file_connection"] ==
            ("UNUSED" if name in ("unlinked", "muted") else "OUTPUT"), name+" branches")
    sources = [r["source"] for r in case["layers"]["items"]]
    require(all(r["status"] == "ENABLED" and r["scene"] == summary["scene"] for r in sources)
            and [r["layer"] for r in sources] == ["Red" if name == "red" else "Blue", "Red"], name+" layers")
    sockets = case["sockets"]["items"]
    require(any(r["kind"] == "BYPASS" for r in sockets) == (name == "bypass")
            and any(r["identifier"] == "Fac" and r["default"] == (.5 if name == "half" else 1) for r in sockets)
            and any(r["kind"] == "INTERFACE" and r["peer"]["path"] == ["B", "Inner"]
                    and r["peer"]["identifier"] == r["identifier"] for r in case["boundary"]["items"]), name+" pins")
    expected = CASES[name]
    main = "main_####.png" if name == "frame" else "main.png"
    prefix = {"frame": "take_0012_", "plain": "plain_"}.get(name, "take_0007_")
    files = {key: rgb for key, rgb in zip((main, "side/"+prefix+"Raw.png", "side/"+prefix+"Post.png"), expected)
             if rgb is not None}
    require(set(files) == set(case["files"]), name+" actual files")
    folder = root/name
    for stage in ("outputs", "written"):
        report = case[stage]
        result, raw, post, spare = report["items"]
        require(result["primary"] and result["candidate"] == active and result["source"]["node"] ==
                ("B" if name == "switch" else "A") and not spare["connected"] and not spare["candidate"]
                and raw["source"]["node"] == "Blue" and (post["source"] is None) == (name == "unlinked")
                and report["file_candidates"] == len(files)-1 and not report["collisions"]
                and not report["unresolved"], name+" outputs")
        paths = [report["render"]["still"]] + [r["destination"] for r in (raw, post, spare) if r["candidate"]]
        require({Path(i["path"]) for i in paths} == {folder/k for k in files}
                and all(i["status"] == ("EXISTS" if stage == "written" else "MISSING") for i in paths),
                name+" destinations")
        require(all(r["destination"]["status"] == "MISSING" for r in (raw, post, spare) if not r["candidate"]),
                name+" unexpected output")
        if name == "frame":
            require(Path(report["render"]["frame_path"]).name == "main_0012.png", "animation path")
    for filename, color in files.items():
        metadata = case["files"][filename]
        raw = (folder/filename).read_bytes()
        require(sha256(raw).hexdigest() == metadata["sha256"], name+" digest")
        require(all(len(metadata[k]) == 3 and all(abs(v*255-byte) < .01 for v, byte in zip(metadata[k], color))
                    for k in ("minimum", "maximum")), name+" host pixels")
        check_png(raw, color)
    return {folder/p for p in files}


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    data = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=data["pid"], code=0) and data["restored"], "host")
    cases = data["cases"]
    require(set(cases) == set(CASES) and data["empty"]["tree"] is None and
            "NO_COMPOSITOR" in data["empty"]["graph"]["warnings"], "coverage")
    control = data["control"]
    require(not control["current"] and not control["use_compositing"] and control["active_layer"] is None
            and control["tree"] == cases["before"]["summary"]["tree"]
            and all(r["source"]["scene"] == cases["before"]["summary"]["scene"]
                    for r in data["sources"]["items"]), "scene owner")
    require([r["instance_path"] for r in data["groups"]["items"]] == [["A", "Inner"], ["B", "Inner"]]
            and "DEPTH_LIMIT" in data["short"]["warnings"] and not data["short"]["complete"]
            and data["disabled_layer"]["items"][1]["source"]["status"] == "DISABLED", "paths")
    require(data["collision"]["collisions"] == 1 and data["collision"]["render"]["collision"]
            and data["template"]["unresolved"] == 2 and
            all(i["destination"]["status"] == "UNSAVED_RELATIVE" and not i["destination"]["path"]
                for i in data["relative"]["items"] if i["kind"] == "OUTPUT_FILE"), "path guards")
    first, second, viewer = data["multiple"]["items"]
    require(first["primary"] and not second["primary"] and first["identifier"] != second["identifier"]
            and viewer["kind"] == "VIEWER" and "MULTIPLE_IMAGE_OUTPUTS" in data["multiple"]["risks"], "root")
    require(data["present"]["items"][0]["image"]["status"] == "EXISTS"
            and data["missing"]["items"][0]["image"]["status"] == "MISSING", "input file")
    files = set()
    for name, row in cases.items():
        files.update(validate(name, row, root))
    require(files | {root/"receipt.json"} == {p for p in root.rglob("*") if p.is_file()}, "extra files")
    require(cases["before"]["summary"] == cases["after"]["summary"] and len(files) == 28, "restoration")
    return dict(pid=data["pid"], build=data["build"], version=data["version"],
                cases=len(cases), images=len(files), restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_compositor.py")
    print(json.dumps(review(output), allow_nan=False))
