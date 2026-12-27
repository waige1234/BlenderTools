"""短序列合成与续渲测试。独立解码所有交付和留存的 PNG，复算逐帧回执。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from .run_render_test import decode
else:
    from run_material_test import _launch, read, require
    from run_render_test import decode


def _frame(folder, n, proof):
    files = {"main.png": ("ffff00", "ffffff"), f"branch_001_{n:04d}_Raw.png": ("0000ff", "000000"),
             f"branch_001_{n:04d}_Post.png": ("00ffff", "ffffff")}
    require({p.name for p in folder.iterdir()} == files.keys(), "branch files")
    rows = []
    for filename, (left, right) in files.items():
        raw = (folder/filename).read_bytes()
        line = bytes.fromhex(left)*16 + bytes.fromhex(right if n == 5 else left)*16
        require(decode(raw, 32, 16) == line*16, str(folder/filename))
        rows.append(dict(file=filename, bytes=len(raw), size=[32, 16], bits=8, channels=3,
                         sha256=sha256(raw).hexdigest()))
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    require(proof["files"] == sha256(encoded).hexdigest(), "receipt")


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    data = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=data["pid"], code=0) and data["restored"], "host")
    events = data["events"]
    require({k: v["code"] for k, v in events.items()} == dict(
        duplicate="DUPLICATE_OUTPUT", repeated="INVALID_ARGUMENT", ambiguous="AMBIGUOUS_CAMERA",
        stale="STALE_PLAN", tamper="STALE_PLAN", source="SOURCE_CHANGED", dynamic="FRAME_MISMATCH",
        occupied="RENDER_BLOCKED", partial="RENDER_BLOCKED", damaged="RENDER_BLOCKED",
        during="OUTPUT_CHANGED", late="UNSAFE_OUTPUT", interrupt="CANCELLED", conflict="RESTORE_CONFLICT",
        blocked="RESTORE_CONFLICT", used="UNKNOWN_RECOVERY"), "errors")
    for case, blocker in (("occupied", "OCCUPIED"), ("partial", "PARTIAL"), ("damaged", "CHANGED")):
        require(events[case]["details"]["blockers"] == [blocker], case)
    for case, n, rendered in (("dynamic", 7, []), ("during", 4, []), ("late", 4, [2]), ("interrupt", 4, [2])):
        details = events[case]["details"]
        require(details["frame"] == n and details["rendered"] == rendered and details["restored"], case)
    require(not events["conflict"]["details"]["restored"], "external edit")
    records = data["records"]
    frames = [2, 4, 5, 7]
    cameras = ["BT_Camera", "BT_Camera", "Right", "BT_Camera"]
    for case, missing in (("first", frames), ("skip", []), ("repair", [5]), ("restart", [4, 5, 7])):
        record = records[case]
        plan, reply = record["plan"], record["reply"]
        require(plan["ready"] and plan["missing"] == reply["rendered"] == missing
                and reply["skipped"] == plan["complete"] == [n for n in frames if n not in missing], case)
        require([r["marker"]["frame"] for r in plan["items"]] == [3, 3, 5, 7]
                and [r["camera"]["name"] for r in plan["items"]] == cameras
                and record["calls"] == [[n, c] for n, c in zip(frames, cameras) if n in missing], "camera")
        require(reply["restored"] and reply["frame"] == 9 and reply["camera"]["name"] == "Right"
                and reply["resume"]["source"] == plan["source"], "return")
        for n in reply["skipped"]:
            require(reply["resume"]["completed"][str(n)] == plan["args"]["resume"]["completed"][str(n)],
                    "skipped proof")
    first = records["first"]["reply"]["resume"]
    require(first == records["skip"]["reply"]["resume"] == records["repair"]["plan"]["args"]["resume"]
            and records["restart"]["plan"]["args"]["resume"] == events["interrupt"]["details"]["resume"],
            "resume chain")
    _frame(root/"held", 5, first["completed"]["5"])
    for name, case in (("frames", "repair"), ("fault", "restart")):
        require({p.name for p in (root/name).iterdir()} == {f"frame_{n:06d}" for n in frames}, name)
        for n in frames:
            _frame(root/name/f"frame_{n:06d}", n, records[case]["reply"]["resume"]["completed"][str(n)])
    _frame(root/"late"/"frame_000002", 2, events["late"]["details"]["resume"]["completed"]["2"])
    require((root/"late"/"frame_000004"/"foreign").read_bytes() == b"late"
            and (root/"occupied"/"frame_000007"/"foreign").read_bytes() == b"existing"
            and (root/"damaged.bin").read_bytes() == b"damaged"
            and sum(p.is_file() for p in root.rglob("*")) == 34, "preservation")
    return dict(pid=data["pid"], build=data["build"], cameras=cameras, frames=10, decoded=30,
                refusals=len(events), restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output if args.review else _launch(args.blender, args.output, "blender_sequence.py"))))
