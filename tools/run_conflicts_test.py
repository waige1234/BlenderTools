"""复核第九阶段切换失败、恢复冲突及文件重开。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
else:
    from run_material_test import _launch, read, require


def check_mode(mode):
    empty, camera, mesh = mode["attempts"]
    for row, active in zip((empty, camera, mesh), (None, "Camera", "Cube")):
        before = row["before"]
        declared = row["declared"]
        require(declared["name"] == "object.mode_set" and declared["registered"]
                and declared["poll"] is row["poll"], "probe vs operator")
        require(row["requested"] == "EDIT" and before["active"] == active
                and before["selected"] == ([active] if active else [])
                and before["mode"] == "OBJECT" and row["poll"] is bool(active), "operator context")
    require(empty["result"] == "POLL_BLOCKED" and empty["before"] == empty["after"], "poll")
    require(camera["result"] == "TypeError" and all(k in camera["message"] for k in ("EDIT", "OBJECT"))
            and camera["before"] == camera["after"], "mode enum")
    error = mode["rejected"]
    require(mesh["result"] == "FINISHED" and mesh["after"] == dict(mesh["before"], mode="EDIT_MESH")
            and mode["returned"] == mesh["before"] and error["code"] == "WRONG_MODE"
            and error["details"]["case_index"] == 0 and error["details"]["tool"] == "asset_check",
            "mode control")
    return [x["result"] for x in mode["attempts"]]


def check_shared(r):
    base, split = r["base"], r["split"]
    a, _, b, _ = base["names"]
    x, _, y, _ = split["names"]
    require(len({a, b, x, y}) == 4 and base["vertices"] == [8]*4
            and len(base["points"]) == 4 and base["points"] == [base["points"][0]]*4, "two meshes")
    for key, count, names, sharing in (
            ("base", 2, [a, a, b, b], 4), ("split", 4, [x, a, y, b], 0),
            ("joined", 4, [x, a, y, y], 2), ("partial", 3, [a, a, y, y], 4)):
        require(r[key] == dict(base, names=names, count=count, owners=[names.index(n) for n in names],
                               users=[names.count(n) for n in names], sharing=sharing), "owners "+key)
    require(r["conflict"] == r["retry"] == "RESTORE_CONFLICT" and r["consumed"] == "UNKNOWN_RECOVERY"
            and r["guarded"] == r["joined"] and r["partial"] == r["protected"], "external reference")
    moved = list(base["points"][0])
    moved[0] += 3
    require(r["changed"] == dict(base, points=[moved, moved]+base["points"][2:])
            and base == r["restored"] == r["reopened"], "shared edit and reload")
    return [r[k]["sharing"] for k in ("base", "split", "joined", "partial", "restored")]


def review(output):
    path = Path(output)
    data = path/"result"
    r = read(data/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"]) and r["before"] == r["after"],
            "factory restoration")
    for name in ("original", "shared"):
        require(sha256((data/(name+".blend")).read_bytes()).hexdigest() == r[name], "file "+name)
    return dict(pid=r["pid"], build=r["build"], version=r["version"], modes=check_mode(r["mode"]),
                sharing=check_shared(r), restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    if args.blender:
        _launch(args.blender, args.output, "blender_conflicts.py")
    print(json.dumps(review(args.output), allow_nan=False))
