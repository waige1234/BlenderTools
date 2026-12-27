"""独立后台执行单帧验收，或在原目录复核输出、部分文件、冲突及恢复回执。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_compositor_test import BLUE, CYAN, YELLOW, check_png
    from .run_material_test import _launch, raster, read, require
else:
    from run_compositor_test import BLUE, CYAN, YELLOW, check_png
    from run_material_test import _launch, raster, read, require


MAIN = "main.png"
ROOT = {MAIN: YELLOW, "branch_001_0007_Raw.png": BLUE, "branch_001_0007_Post.png": CYAN}
NESTED = {"branch_002_0007_Result.png": YELLOW, "branch_003_0007_Result.png": CYAN}
CASES = dict(before=ROOT, nested={**ROOT, **NESTED}, muted={MAIN: YELLOW, **NESTED},
             disabled={MAIN: BLUE}, plain={MAIN: BLUE}, rgba={MAIN: BLUE}, after=ROOT)


def _rgba(raw):
    require(raw[16:29] == bytes.fromhex("00000020000000101006000000"), "RGBA16 header")
    data = raster(raw)
    require(len(data) == 257*16, "RGBA16 size")
    for y in range(16):
        row = data[y*257:(y+1)*257]
        require(row[0] < 5, "PNG filter")
        for i, byte in enumerate(row[1:]):
            value = 255 if i % 8 >= 4 else 0
            left, up = (value if i >= 8 else 0), (value if y else 0)
            predicted = (0, left, up, (left+up)//2, left or up)[row[0]]
            require(byte == (value-predicted) % 256, "RGBA16 blue")


def _case(root, name, row):
    folder = root/name
    plan, result = row["plan"], row["result"]
    colors = CASES[name]
    require(plan["ready"] and not plan["blockers"] and result["restored"] and
            result["frame"] == plan["frame"] == 7 and Path(result["directory"]) == folder
            and result["scene_uid"] == plan["args"]["scene_uid"] and result["copies"] == len(plan["copies"])
            and set(plan["expected"]) == set(row["files"]) == set(colors) == {f.name for f in folder.iterdir()},
            name+" scope")
    paths = [item["path"] for item in plan["copies"]]
    expected = [] if name in ("plain", "rgba") else [[], ["A"], ["B"]] if name in (
        "nested", "muted", "disabled") else [[]]
    require(paths == expected and plan["size"] == [32, 16], name+" paths")
    require([r["file"] for r in result["files"]] == plan["expected"], name+" manifest")
    for item in result["files"]:
        file = item["file"]
        raw = (folder/file).read_bytes()
        color = colors[file]
        if name == "rgba":
            _rgba(raw)
        else:
            check_png(raw, color)
        actual = row["files"][file]
        require(sha256(raw).hexdigest() == item["sha256"] == actual["sha256"] and item["bytes"] == len(raw)
                and item["size"] == [32, 16] and (item["bits"], item["channels"]) ==
                ((16, 4) if name == "rgba" else (8, 3)), name+" receipt")
        for key in ("minimum", "maximum"):
            require(max(abs(a-b/255) for a, b in zip(actual[key], color, strict=True)) < .0001, name+" pixels")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    receipt = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and receipt["restored"], "exit")
    cases, events = receipt["cases"], receipt["events"]
    require(set(cases) == set(CASES), "case coverage")
    for name, row in cases.items():
        _case(root, name, row)
    require(cases["before"]["plan"]["guard"] == cases["after"]["plan"]["guard"], "restore")
    for file in ROOT:
        require(raster((root/"before"/file).read_bytes()) == raster((root/"after"/file).read_bytes()), "after")
    expected = dict(sequencer="UNSAFE_GRAPH", occupied="UNSAFE_OUTPUT", file="UNSAFE_OUTPUT", noncurrent="IDENTITY_MISMATCH",
                    camera="NO_RENDER_SOURCE", border="UNSUPPORTED_RENDER", race="UNSAFE_OUTPUT",
                    stale="STALE_PLAN", tampered="STALE_PLAN", batch="WRITE_IN_BATCH", early="CANCELLED",
                    cancelled="CANCELLED", exception="RENDER_FAILED", absent="OUTPUT_MISMATCH",
                    conflict="RESTORE_CONFLICT", blocked="RESTORE_CONFLICT", used="UNKNOWN_RECOVERY",
                    timeout="TIMEOUT", late="UNSAFE_OUTPUT", host_failure="RENDER_FAILED")
    require({k: v["code"] for k, v in events.items()} == expected, "event coverage")
    for name in ("early", "cancelled", "exception", "absent", "host_failure", "late", "timeout"):
        detail = events[name]["details"]
        require(detail["restored"] and detail["started"] == (name != "early"), name)
    require(all(not events[k]["details"]["recovery_started"] for k in ("conflict", "blocked")), "conflicts")
    retained = set()
    for name in ("host_failure", "late", "timeout"):
        detail = events[name]["details"]
        path = Path(detail["staging"])
        require(path.parent == root and path.name.startswith("bt-") and not path.is_symlink()
                and {p.name for p in path.iterdir()} == set(ROOT), "staging")
        retained.add(path.name)
        for key, color in ROOT.items():
            if key == MAIN and name == "host_failure":
                require((path/key).is_dir() and not any((path/key).iterdir()), "blocked main")
            else:
                check_png((path/key).read_bytes(), color)
    require(len(retained) == 3 and {p.name for p in root.iterdir()} ==
            set(CASES) | retained | {"original", "race", "late", "receipt.json"}, "unexpected files")
    original = root/"original"
    require({p.name for p in original.iterdir()} == {MAIN, "take_0007_Raw.png", "take_0007_Post.png"}
            and all(p.read_bytes() == b"original" for p in original.iterdir()) and not any((root/"race").iterdir())
            and list((root/"late").iterdir()) == [root/"late"/"foreign"]
            and (root/"late"/"foreign").read_bytes() == b"external", "external files")
    return dict(pid=receipt["pid"], version=receipt["version"], build=receipt["build"], restored=True,
                cases=len(cases), delivered=sum(map(len, CASES.values())), retained=8, events=len(events))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_still.py")
    print(json.dumps(review(output)))
