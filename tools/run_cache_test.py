"""独立点缓存预检、真实连带烘焙和磁盘副本复读。"""

import argparse
from hashlib import sha256
import json
from math import dist, isfinite
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from .run_physics_test import TOLERANCE
else:
    from run_material_test import _launch, read, require
    from run_physics_test import TOLERANCE


def _manifest(root, report):
    observed = {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                for p in root.rglob("*") if p.is_file() and p != root/"receipt.json"}
    require(observed == report["files"] and len(observed) == 171, "changed files")
    for name in ("world", "cloth", "duplicate", "occupied"):
        require(observed[name+"/scene.blend"] == observed["source.blend"], "source overwrite")
    require(observed["gap/scene.blend"] == observed["world_copy/scene.blend"], "replay input")
    for name in ("world", "cloth"):
        for frame in range(1, 33):
            key = f"/blendcache_scene/Fabric_{frame:06d}_00.bphys"
            item = observed[name+key]
            require(item == observed[name+"_copy"+key], "copy differs")
            with (root/(name+key)).open("rb") as stream:
                require(stream.read(8) == b"BPHYSICS", "header")
            if name == "world":
                require(observed.get("gap"+key) == (None if frame == 16 else item), "gap fixture")
    marker = root/"occupied"/"blendcache_scene"
    require((marker/"Fabric_000016_00.bphys").read_bytes() == (root/"sentinel.bin").read_bytes() == b"foreign"
            and (marker/"Other_000016_00.bphys").read_bytes() == b"other", "sentinels")


def _changes(report):
    checks = report["mutations"]
    require(set(checks) == {"clock_gravity", "pins", "cloth", "geometry", "systems", "restored"}, "input cases")
    for key, fields in checks.items():
        require(set(fields)-{"flags"} == ({key} if key != "restored" else set()), key)
    aliases = [row for row in report["duplicate"]["items"] if row["disk"]]
    require(len(aliases) == 2 and aliases[0]["name"] != aliases[1]["name"]
            and aliases[0]["disk"]["first"].casefold() == aliases[1]["disk"]["first"].casefold()
            and all("CACHE_PATH_COLLISION" in row["risks"] for row in aliases), "case collision")
    require({"CACHE_FILES_PRESENT", "BAD_CACHE_HEADER", "UNBAKED_DISK_FILES_AT_RISK"}
            <= set(report["occupied"]["blockers"]) and report["changed"] == ["disk"], "occupancy")


def _error(a, b):
    require(len(a["vertices"]) == len(b["vertices"]) == 25, "point count")
    errors = [dist(v, w) for v, w in zip(a["vertices"], b["vertices"])]
    require(all(isfinite(e) for e in errors), "non-finite")
    return max(errors)


def measure(case, world):
    before = case["before"]
    target = 0 if world else 3
    rows = before["items"]
    require(before["target"] == target and before["collateral_count"] == 2
            and "POSSIBLE_COLLATERAL" in before["blockers"] and not before["in_place_allowed"]
            and rows[target]["role"] == "TARGET" and rows[2]["role"] == "INACTIVE_SLOT"
            and rows[4]["role"] == "SEPARATE_NODE_CACHE" and "INACTIVE_TARGET" in case["inactive"], "target")
    require(rows[3-target]["potential_effect"] == ("BAKE_RISK" if world else "EVALUATION_RISK"), "impact")
    require(not any(r.get("is_baked") for r in rows) and rows[3]["disk"]["present"] == 0, "fresh")
    require(set(case["after"]["changed"]) == {"disk", "flags"}, "unexpected change")
    for stage in ("after", "restored"):
        body, hair, spare, live, node = case[stage]["items"]
        require(body["is_baked"] == world and live["is_baked"] and live["active"]
                and not (spare["is_baked"] or hair["is_baked"]) and node["status"] == "CONFIG_ONLY",
                "collateral flags")
        disk = live["disk"]
        require(disk["expected"] == disk["present"] == 32 and disk["missing"] == 0
                and live["risks"] == ["ALREADY_BAKED", "CACHE_FILES_PRESENT"], "disk manifest")
    points = []
    heights = []
    for frame, expected in (("32", .5), ("8", 1.578424), ("16", .499891)):
        a, b = case["samples"][frame], case["replay"][frame]
        require(abs(a["z"]-expected) <= .001 and abs(b["z"]-(expected if world else 2)) <= .001, "height")
        points.append(_error(a, b))
        heights.append(abs(a["z"]-b["z"]))
    require(max(points) <= TOLERANCE and (max(heights) <= TOLERANCE if world else max(heights) > 1.49),
            "replay")
    return dict(cloth=max(points), rigid=max(heights))


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    r = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=r["pid"], code=0) and r["restored"]
            and r["before"] == r["after"], "host restoration")
    _manifest(root, r)
    _changes(r)
    world = r["world"]
    live = world["gap"]["items"][3]
    require(live["is_baked"] and "CACHE_FRAMES_MISSING" in live["risks"]
            and live["disk"]["missing_sample"] == [16] and live["disk"]["present"] == 31, "missing frame")
    errors = {k: _error(world["samples"][k], v) for k, v in world["gap_replay"].items()}
    require(errors["16"] > TOLERANCE and max(errors["8"], errors["32"]) <= TOLERANCE, "gap effect")
    return dict(pid=r["pid"], build=r["build"], restored=True, removed_on_open=r["removed_on_open"],
                world=measure(world, True), cloth=measure(r["cloth"], False), missing=errors["16"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    if args.blender:
        _launch(args.blender, args.output, "blender_cache.py")
    print(json.dumps(review(args.output), allow_nan=False))
