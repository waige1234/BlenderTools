"""独立后台验证合成局部编辑，或复核完整静帧、回执、恢复与冲突证据。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_compositor_test import BLUE, CYAN, RED, YELLOW, check_png
    from .run_material_test import _launch, read, require
else:
    from run_compositor_test import BLUE, CYAN, RED, YELLOW, check_png
    from run_material_test import _launch, read, require


CASES = dict(before=(YELLOW, BLUE, CYAN), main=(BLUE, BLUE, CYAN), post=(YELLOW, BLUE, RED),
             switch=(CYAN, BLUE, CYAN), replace=(YELLOW, BLUE, BLUE), disconnect=(YELLOW, BLUE, None),
             after=(YELLOW, BLUE, CYAN))


def validate(root, name, row):
    folder = root/name
    outputs = row["outputs"]
    active = name not in ("before", "after")
    prefix = "branch_001_0007_" if active else "take_0007_"
    names = ["main.png", prefix+"Raw.png", prefix+"Post.png"]
    require(not outputs["collisions"] and not outputs["unresolved"] and outputs["frame"] == 7
            and Path(outputs["render"]["still"]["path"]) == folder/names[0], name+" main")
    main, raw, post, spare = outputs["items"]
    require(main["primary"] and main["source"]["node"] == ("B" if name == "switch" else "A")
            and raw["source"]["node"] == "Blue" and not spare["connected"]
            and (post["source"] or {}).get("node") == {"replace": "Blue", "disconnect": None}.get(name, "B"),
            name+" links")
    if active:
        plan, result = row["plan"], row["applied"]
        branch = {"main": "A", "post": "B"}.get(name)
        expected = [[], [branch], [branch, "Inner"]] if branch else [[]]
        require(plan["ready"] and plan["scene_users"] == 2 and plan["args"]["path"] == expected[-1]
                and [c["path"] for c in plan["copies"]] == expected
                and len(set(result["copies"])) == len(expected) and result["protected_verified"]
                and result["copies"][0] == outputs["tree"]["uid"] and not set(result["copies"]) & set(plan["originals"])
                and result["applied"] == plan["args"]["replacement"] and plan["output"] == result["output"]
                and row["baseline"] == dict(guard=plan["guard"], tree_uid=plan["args"]["tree_uid"]), name+" restore")
        require((plan["connection"], plan["file_connection"]) ==
                (("OUTPUT", "UNUSED") if name in ("main", "switch") else ("UNUSED", "OUTPUT")), name+" branch")
    files = {}
    for item, filename, rgb in zip((main, raw, post), names, CASES[name]):
        require(item["candidate"] == (rgb is not None), name+" candidate")
        if item is not main:
            require(Path(item["destination"]["path"]) == folder/filename, name+" destination")
        if rgb is None:
            continue
        path = folder/filename
        data = path.read_bytes()
        check_png(data, rgb)
        expected = [v/255 for v in rgb]
        require(row["files"][filename] == dict(sha256=sha256(data).hexdigest(), minimum=expected, maximum=expected),
                name+" disk and host")
        files[filename] = path
    require(set(row["files"]) == set(files) and set(folder.iterdir()) == set(files.values()), name+" files")
    return len(files)


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    data = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=data["pid"], code=0) and data["restored"], "host")
    events = data["events"]
    for key in ("cancel", "cancel_stage"):
        require(events[key]["code"] == "CANCELLED" and events[key]["details"]["restored"], key)
    conflicts = ("during", "late", "source", "copy", "user", "main_path", "file_path", "link", "directory", "foreign_file")
    for key in conflicts:
        event = events[key]
        require(event["code"] == "RESTORE_CONFLICT" and not event["details"]["recovery_started"]
                and not event["details"]["restored"], key)
    for key, code in dict(wrong_tree="IDENTITY_MISMATCH", inactive="IDENTITY_MISMATCH", occupied="UNSAFE_OUTPUT",
                          race="UNSAFE_OUTPUT", primary="UNSAFE_SOCKET", cycle="LINK_CYCLE", empty="NOT_LINKED",
                          path="NOT_FOUND", multiview="UNSAFE_OUTPUT", noop="NO_CHANGE", stale="STALE_PLAN",
                          used="UNKNOWN_RECOVERY").items():
        require(events[key]["code"] == code, key)
    branches = data["nested"]["output"]["branches"]
    require([b["path"] for b in branches] == [[], ["A"], ["B"]] and len({b["prefix"] for b in branches}) == 3,
            "nested outputs")
    cases = data["cases"]
    require(set(cases) == set(CASES) and {p.name for p in root.iterdir()} == set(CASES) | {"receipt.json"}, "scope")
    images = sum(validate(root, key, row) for key, row in cases.items())
    require(images == 20 and cases["before"]["outputs"]["tree"] == cases["after"]["outputs"]["tree"], "baseline")
    return dict(pid=data["pid"], build=data["build"], version=data["version"], cases=len(cases),
                conflicts=len(conflicts), images=images, restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_compositor_edit.py")
    print(json.dumps(review(output), allow_nan=False))
