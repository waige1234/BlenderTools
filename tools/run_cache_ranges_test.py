"""跨进程对照不同帧段、连续及跳帧回放。仅使用本次工厂样例。"""

import argparse
import json
import math
from pathlib import Path
import sys

if __package__:
    from .run_cache_slots_test import _hashes, _host, _launch, _ok, _stamps, read, require
else:
    from run_cache_slots_test import _hashes, _host, _launch, _ok, _stamps, read, require


RANGES = {"NorthA": (1, 12), "NorthB": (5, 16), "SouthA": (8, 19), "SouthB": (14, 22)}
SEEK = [16, 12, 8, 11, 12, 12, 19, 22, 16, 24, 4, 12, 13, 14, 15, 16, 1, 5, 7, 20, 21, 22, 23]


def file(name, n):
    return f"blendcache_scene/{name}_{n:06d}_{'AB'.index(name[-1]):02d}.bphys"


def run(blender, output):
    return _run_missing(blender, output, "blender_cache_ranges.py", "ends",
                        {"NorthB": [12]}, {"NorthA": [12], "SouthB": [22]}, review)


def _run_missing(blender, output, script, remaining_case, first_slots, second_slots, reviewer):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    root = Path(output).resolve()
    root.mkdir()
    source = _launch(blender, root/"producer", script)/"result"
    m = _host(source.parent)["manifest"]
    ids = {r["name"]: r["slot_id"] for r in m["slots"]}
    good, bad = source/"good", source/"damaged"
    partial, fixed = root/"partial", root/"fixed"
    baseline = _stamps(source)

    def files(groups):
        return {file(name, n) for name, frames in groups.items() for n in frames}

    def repair(origin, dest, names, expected, remaining):
        selected = [ids[k] for k in names]
        plan = _ok(bt.plan_cache_repair(source=str(origin), donor=str(good), output_dir=str(dest),
                                       slot_ids=selected, manifest=m))
        require(plan["ready"] and plan["remaining"] == remaining and plan["count"] == len(files(names)), "plan")
        result = _ok(bt.repair_cache_copy(plan=plan))
        require(result["complete"] == (not remaining) and result["remaining"] == remaining
                and result["slot_ids"] == selected and result["repaired"] == len(files(names))
                and _hashes(dest) == _hashes(expected), "selection")
        return result.pop("recovery"), result, _stamps(dest)

    one, first, stamp1 = repair(bad, partial, first_slots, source/remaining_case, len(files(second_slots)))
    two, second, stamp2 = repair(partial, fixed, second_slots, good, 0)
    require(stamp1 == _stamps(partial), "changed first copy")
    _launch(blender, root/"receiver", script)
    require(stamp2 == _stamps(fixed) and _hashes(fixed) == _hashes(good), "changed second copy")

    def restore(dest, token, stamps, changed, expected):
        result = _ok(bt.restore_cache_copy(token=token))
        after = _stamps(dest)
        require(result["reverted"] == len(changed) and _hashes(dest) == _hashes(expected)
                and after == {k: v for k, v in stamps.items() if k not in changed}, "rollback or unselected files")
        return result

    undo2 = restore(fixed, two, stamp2, files(second_slots), partial)
    undo1 = restore(partial, one, stamp1, files(first_slots), bad)
    require(baseline == _stamps(source), "original files")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(dict(first=first, second=second, restored=[undo2, undo1], untouched=True), f, allow_nan=False)
    return reviewer(root)


def distance(a, b):
    require(len(a) == len(b) == 25 and all(len(p) == 3 and all(map(math.isfinite, p)) for p in a+b), "shape")
    return max(map(math.dist, a, b))


def _compare(src, dst):
    original = src["original"]
    controls = src["controls"]
    peak = {"linear": 0, "seek": 0}
    missing, computed = {}, {}
    swap = 0
    for key, order in src["orders"].items():
        computed[key] = {}
        for name, (start, end) in RANGES.items():
            base = original[name]
            require(len(base) == 24, "linear reference")
            for i, n in enumerate(order):
                target = base[n-1]
                require(target == base[min(end, max(start, n))-1], "outside behavior")
                for run in (src, dst):
                    points = run["samples"][key][name]
                    require(len(points) == len(order), "steps")
                    peak[key] = max(peak[key], distance(target, points[i]))
                if name.endswith("B"):
                    value = distance(target, src["computed"][key][name][i])
                    computed[key][name] = max(computed[key].get(name, 0), value)
                for case, data in controls.items():
                    points = data["samples"][key][name][i]
                    delta = distance(target, points)
                    if case == "swap" and name == "NorthB" and n == 12:
                        require(distance(points, original["NorthA"][11]) <= 1e-5 and delta > .05, "wrong read")
                        swap = max(delta, swap)
                    elif case == "damaged" and name == "NorthB" and n == 12:
                        require(delta > 1e-5, "middle gap")
                        missing[name] = max(delta, missing.get(name, 0))
                    elif case != "swap" and name in ("NorthA", "SouthB") and n >= end:
                        require(delta > .02 and distance(points, base[end-2]) <= 1e-5, "last frame hold")
                        missing[name] = max(delta, missing.get(name, 0))
                    else:
                        require(delta <= 1e-5, f"unexpected effect {case} {name} {key} {i}")
    repeated = src["computed"]["seek"]["NorthB"]
    history = distance(repeated[1], repeated[4])
    require(max(peak.values()) <= 1e-5 and max(computed["linear"].values()) <= 1e-5
            and min(computed["seek"].values()) > .1 and history > .01
            and distance(repeated[4], repeated[5]) <= 1e-5, "uncached history")
    return dict(errors=peak, gaps=missing, swap=swap, recompute=computed, history=history)


def review(output):
    root = Path(output).resolve(strict=True)
    src, dst = _host(root/"producer"), _host(root/"receiver")
    source = root/"producer"/"result"
    m, r = src["manifest"], read(root/"receipt.json")
    require(src["pid"] != dst["pid"] and src["build"] == dst["build"] == m["build"] and m == dst["manifest"]
            and src["orders"] == dst["orders"] == dict(linear=list(range(1, 25)), seek=SEEK), "hosts")
    ids = {s["name"]: s["slot_id"] for s in m["slots"]}
    good = _hashes(source/"good")
    require(len(good) == 46 and good == src["files"] == dst["files"] == _hashes(root/"receiver"/"result"/"playback")
            and good["scene.blend"] == m["blend_sha256"] and set(ids) == set(RANGES), "verified playback")
    require(_hashes(source/"compute") == {"scene.blend": _hashes(source/"work")["scene.blend"]}, "unbaked")
    for s in m["slots"]:
        name = s["name"]
        start, end = RANGES[name]
        require((start, end) == (s["frame_start"], s["frame_end"]) and s["frames"] ==
                [good[file(name, n)] for n in range(start, end+1)], "inventory")
    partial = {k: v for k, v in good.items() if k not in (file("NorthA", 12), file("SouthB", 22))}
    damaged = {k: v for k, v in partial.items() if k != file("NorthB", 12)}
    swapped = dict(good)
    swapped[file("NorthB", 12)] = good[file("NorthA", 12)]
    require(_hashes(source/"swap") == swapped != good and _hashes(source/"ends") == _hashes(root/"fixed") == partial
            and _hashes(source/"damaged") == _hashes(root/"partial") == damaged, "fixtures or restored bytes")
    require(r["untouched"] and [row["reverted"] for row in r["restored"]] == [2, 1]
            and r["first"]["slot_ids"] == [ids["NorthB"]] and r["first"]["remaining"] == 2
            and r["second"]["slot_ids"] == [ids["NorthA"], ids["SouthB"]] and r["second"]["complete"], "repair")
    plans = dst["plans"]
    require(plans["damaged"] == src["controls"]["damaged"]["report"]
            and plans["partial"] == src["controls"]["ends"]["report"]
            and src["controls"]["swap"]["report"]["counts"]["CONTENT_MISMATCH"] == 4, "negative controls")
    for k, count, requests in (("damaged", 3, 10), ("partial", 2, 6), ("fixed", 0, 0)):
        plan = plans[k]
        require(plan["complete"] == (not count) and plan["error_count"] == count and plan["checked_frames"] == 45
                and plan["counts"].get("MISSING", 0) == requests and not plan["playback_verified"]
                and [x["frame"] for x in plan["items"]] == SEEK, "gate")
        for w in plan["windows"]:
            for n in range(w["start"], w["end"]+1):
                require(w["slots"] == [ids[name] for name, (a, b) in RANGES.items() if a <= n <= b], "overlap")
    require(plans["damaged"]["items"][1]["risks"][ids["NorthB"]]["next_match"] == 13
            and plans["partial"]["items"][9]["risks"][ids["SouthB"]]["prior_match"] == 21
            and all(not x["risks"] for x in plans["fixed"]["items"]), "neighbors")
    return dict(pids=[src["pid"], dst["pid"]], build=m["build"], restored=True, frames=45, **_compare(src, dst))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
