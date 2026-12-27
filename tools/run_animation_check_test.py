"""动画和交换约束的独立工厂后台及窗口验收。--review 仅读取保留证据。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from . import run_tasks_test as tasks
else:
    from run_material_test import _launch, read, require
    import run_tasks_test as tasks


def _verdict(r, status, *rules):
    require(r["status"] == status and r["passed"] is (None if status == "EMPTY" else status == "PASS")
            and {x["rule"] for x in r["failures"]} == set(rules)
            and sum(r["violations"].values()) == len(rules), "verdict "+str(rules))
    for issue in r["failures"]:
        key = issue["rule"]
        limit, actual = r["rules"][key], r["metrics"][key[4:]]
        require(issue["limit"] == limit and issue["actual"] == actual
                and (actual < limit if key.startswith("min_") else actual > limit), "limit "+key)
    return r["items"]


def _animation(path):
    src = path/"result"
    r = read(src/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"]) and r["before"] == r["after"]
            and r["before_checks"] == r["after_checks"] and r["restored_playback"] == r["playback"]
            and sha256((src/"original.blend").read_bytes()).hexdigest() == r["original"], "restore")
    require(not _verdict(r["empty"], "EMPTY"), "empty")
    good, = _verdict(r["good"], "PASS")
    require(good["counts"]["keys"] == 2 and good["action_slots"] == 2, "bound slot only")
    for owner in ("DATA", "SHAPE_KEYS"):
        row, = _verdict(r[owner], "PASS")
        require(row["owner_kind"] == owner and row["object_total"] == len(set(row["object_uids"])) == 2
                and row["counts"]["keys"] == 1, "shared data")
    frames = r["reference"]
    require([x["action_frame"] for x in frames["items"]] == [5, 2.25, 5, 2.25, 1]
            and frames["inverse"]["items"] == [15.5, 23.5]
            and r["playback"] == [[15, 0], [15.5, 4], [16, 0], [23, 0], [23.5, 4], [24, 0]], "actual peaks")
    require(set(r["formats"]) == {"FBX", "GLTF", "GLB", "USD"}, "profiles")
    for fmt, report in r["formats"].items():
        active, nla = _verdict(report, "FAIL", "max_off_grid")
        m = report["metrics"]
        require(report["format"] == fmt and not report["blockers"] and active == good
                and [x["slot"] for x in r["bindings"]["items"]] == [active["slot"], nla["slot"]]
                and active["action"] == nla["action"] and active["slot"] != nla["slot"]
                and nla["slot"] == r["clip"]["items"][0]["slot"]
                and nla["slot"]["handle"] == r["curves"]["items"][0]["slot_handle"]
                and nla["counts"]["keys"] == r["curves"]["items"][0]["keyframe_total"] == 5, "slot "+fmt)
        require((m["owners"], m["bindings"], m["actions"], m["slots"], m["keys"], m["in_range"]) ==
                (2, 2, 1, 2, 7, 11) and m["off_grid"] == m["receiver_off_grid"] == m["receiver_collisions"] == 2
                and [(e["action_frame"], e["scene_frame"], e["conflicts_with_scene_frame"]) for e in nla["examples"]]
                == [(2.25, 15.5, 16), (2.25, 23.5, 24)], "sample grid "+fmt)
    base = r["formats"]["FBX"]
    require([x for p in r["pages"] for x in p["items"]] == base["items"]
            and [p["next_offset"] for p in r["pages"]] == [1, None, None]
            and all(p["report_digest"] == base["report_digest"] and p["metrics"] == base["metrics"]
                    for p in r["pages"]), "pagination")
    _verdict(r["strict"], "FAIL", "max_multi_slot_actions", "max_strips", "max_reverse", "max_scaled",
             "max_repeated", "max_off_grid", "max_receiver_collisions")
    _verdict(r["half"], "FAIL", "max_receiver_collisions")
    _verdict(r["fast"], "PASS")
    _verdict(r["fractional"], "FAIL", "max_receiver_off_grid", "max_off_grid")
    _verdict(r["budget"], "FAIL", "max_off_grid", "max_samples", "min_sample_hz", "max_end_off_grid")
    require(r["half"]["metrics"]["off_grid"] == 0 and r["half"]["metrics"]["receiver_collisions"] == 2
            and r["fast"]["metrics"]["receiver_collisions"] == 0 and r["fast"]["grid"]["count"] == 51
            and r["fractional"]["receiver_hz"] == 30/1.001 and r["budget"]["grid"]["count"] == 13, "clock")
    require(r["usd"]["blockers"] == ["USD_STEP_UNSUPPORTED"] and r["axes"]["blockers"] == ["GLTF_AXES_UNSUPPORTED"]
            and all(x["status"] == "FAIL" for x in (r["usd"], r["axes"])), "format blockers")
    _verdict(r["unassigned"], "FAIL", "max_unassigned", "min_curves", "min_in_range")
    _verdict(r["shared"], "FAIL", "max_shared_slots", "max_off_grid")
    _verdict(r["broken"], "FAIL", "max_invalid_curves", "max_empty_curves", "max_muted_curves")
    _verdict(r["muted"], "FAIL", "max_disabled")
    _verdict(r["animated"], "FAIL", "max_unknown_mapping")
    require(r["muted"]["metrics"]["skipped_keys"] == 5 and r["animated"]["items"][1]["reason"] == "ANIMATED_TIME"
            and r["remap"]["blockers"] == ["TIME_REMAP"] and r["remap"]["metrics"]["events"] == 0, "mapping")
    quality, missing = r["quality"], r["missing"]
    require(quality["task"]["state"] == "SUCCEEDED" and quality["complete"] and quality["matches"]
            and r["batch"]["ok"] and [x["data"]["status"] for x in quality["items"]] == ["FAIL", "PASS"]
            and [x["data"] for x in quality["items"]] == [x["data"] for x in r["batch"]["results"]]
            and missing["task"]["state"] == "FAILED" and not missing["complete"] and missing["matches"]
            and missing["task"]["error"]["code"] == "NOT_FOUND" and missing["task"]["failed_index"] == 1
            and missing["items"] == quality["items"][:1], "execution")
    first = quality["items"][0]["data"]
    require(all(r[k]["integrity_verified"] for k in ("quality", "missing", "drift", "returned"))
            and [i["matches"] for i in r["drift"]["items"]] == [False, True] and r["returned"] == quality
            and first["items"] == r["changed"]["items"] and first["metrics"] == r["changed"]["metrics"]
            and first["report_digest"] != r["changed"]["report_digest"], "drift")
    return dict(pid=r["pid"], build=r["build"], restored=True, peaks=frames["inverse"]["items"],
                collisions=[r[k]["metrics"]["receiver_collisions"] for k in ("strict", "half", "fast")])


def review(output):
    root = Path(output).resolve(strict=True)
    animation = _animation(root/"animation")
    hosts = tasks.review(root/"tasks")
    for mode in ("background", "window"):
        cases = read(root/"tasks"/mode/"result"/"receipt.json")["cases"]
        require({"quality", "rig_quality", "anim_quality", "anim_missing"} <= cases.keys(), "required cases")
    runs = [animation, hosts["background"], hosts["window"]]
    require(len({x["pid"] for x in runs}) == 3 and len({x["build"] for x in runs}) == 1, "independent hosts")
    return dict(animation=animation, **hosts)


def run(blender, output):
    root = Path(output).resolve()
    root.mkdir()
    _launch(blender, root/"animation", "blender_animation_check.py")
    _animation(root/"animation")
    tasks.run(blender, root/"tasks")
    return review(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
