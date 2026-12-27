"""只在全新目录测试布料缓存缺口、子帧和访问顺序，或只读复核已有证据。"""

import argparse
import json
from math import floor
from pathlib import Path

if __package__:
    from .run_cache_ranges_test import RANGES, _hashes, _host, _run_missing, distance, file, read, require
else:
    from run_cache_ranges_test import RANGES, _hashes, _host, _run_missing, distance, file, read, require


MIDDLE = {"NorthB": [10, 11, 12]}
HEAD = {"NorthA": [1], "SouthA": [8, 9, 10]}
TOL = 1e-5


def run(blender, output):
    return _run_missing(blender, output, "blender_cache_gaps.py", "head", MIDDLE, HEAD, review)


def _plans(src, dst, ids):
    reports = dst["plans"]
    for case, faults in (("damaged", dict(HEAD, **MIDDLE)), ("partial", HEAD), ("fixed", {})):
        plan = reports[case]
        if faults:
            control = "head" if case == "partial" else case
            require(src["controls"][control]["report"] == plan, "different preflight")
        require(plan["complete"] == (not faults) and plan["error_count"] == sum(map(len, faults.values()))
                and plan["checked_frames"] == 45 and not plan["playback_verified"]
                and [x["frame"] for x in plan["items"]] == src["orders"]["seek"], "gate")
        for row in plan["slots"]:
            name = row["name"]
            require(row["slot_id"] == ids[name] and row["gap_count"] == int(name in faults), "gap count")
            if name in faults:
                gap, = row["gap_sample"]
                require((gap["start"], gap["end"], gap["count"]) ==
                        (faults[name][0], faults[name][-1], len(faults[name]))
                        and gap["location"] == ("HEAD" if name in HEAD else "INTERIOR"), "gap span")
        for item in plan["items"]:
            n = item["frame"]
            for name, (start, end) in RANGES.items():
                key = ids[name]
                if n < start or n > end:
                    expected = "BEFORE_START" if n < start else "AFTER_END"
                elif n % 1:
                    adjacent = [t for t in (floor(n), floor(n)+1) if t in faults.get(name, ())]
                    expected = "BRACKET_GAP" if adjacent else "BRACKET_MATCH"
                    if adjacent:
                        require([e["frame"] for e in item["risks"][key]["unavailable"]] == adjacent, "neighbors")
                else:
                    expected = "MISSING" if n in faults.get(name, ()) else "MATCH"
                require(item["states"][key] == expected, "subframe status")
    require(reports["damaged"]["items"][1]["risks"][ids["NorthB"]]["prior_match"] == 9
            and reports["damaged"]["items"][1]["risks"][ids["NorthB"]]["next_match"] == 13
            and not any(x["risks"] for x in reports["fixed"]["items"]), "brackets")


def _compare(src, dst):
    routes = src["orders"]
    grid = routes["forward"]
    expected = sorted([i/4 for i in range(93)] + [n+d for n in (1, 2, 8, 9, 10, 11, 13)
                                                for d in (-1/32, 1/32) if 1 < n+d < 2 or n >= 8])
    require(grid == expected and routes["reverse"] == grid[::-1] and len(routes["seek"]) == 31
            and set(routes["seek"]) <= set(grid) and set(src["original"]) == set(RANGES), "grid")
    index = {t: i for i, t in enumerate(grid)}
    errors = {name: {} for name in RANGES}
    clean = {}
    compute = {}
    history = 0
    for key, order in routes.items():
        clean[key] = 0
        compute[key] = {}
        for name in RANGES:
            ref = src["original"][name]
            require(len(ref) == len(grid), "baseline")
            traces = [r["samples"] for r in (src, dst, *src["controls"].values())]
            if name.endswith("B"):
                traces.append(src["computed"])
                compute[key][name] = 0
            require(all(len(t[key][name]) == len(order) for t in traces), "route length")
            for i, t in enumerate(order):
                j = index[t]
                for run in (src, dst):
                    clean[key] = max(clean[key], distance(run["samples"][key][name][i], ref[j]))
                for case in ("damaged", "head"):
                    data = src["controls"][case]["samples"]
                    points = data[key][name][i]
                    delta = distance(points, ref[j])
                    history = max(history, distance(points, data["forward"][name][j]))
                    if case == "damaged" and key == "forward":
                        errors[name][t] = delta
                    if name == "SouthA" and 9 <= t < 11:
                        require(delta > TOL and distance(points, ref[index[11]]) <= TOL, "head propagation")
                    elif name == "NorthB" and case == "damaged" and 9 < t < 13:
                        require(delta > 0, "interior propagation")
                    else:
                        require(delta <= TOL, f"unexpected deviation {case} {key} {name} {t}")
                if name.endswith("B"):
                    p = src["computed"][key][name][i]
                    compute[key][name] = max(compute[key][name], distance(p, ref[j]))
                    if key == "forward":
                        require(distance(p, ref[index[floor(t)]]) <= TOL, "unbaked integer hold")
    repeated = [p for n, p in zip(routes["seek"], src["computed"]["seek"]["NorthB"]) if n == 10.5]
    require(len(repeated) == 5 and distance(repeated[1], repeated[2]) <= TOL, "immediate repeat")
    revisit = max(distance(a, b) for a in repeated for b in repeated)
    peaks = {name: max(values.values()) for name, values in errors.items()}
    require(max(clean.values()) <= TOL and history <= TOL and revisit > .1 and peaks["NorthB"] > .0005
            and min(compute["forward"].values()) > .05 and min(compute["reverse"].values()) > .4
            and min(compute["seek"].values()) > .4, "history or playback")
    spans = {}
    for name, values in errors.items():
        affected = [t for t, value in values.items() if value > TOL]
        if affected:
            spans[name] = dict(first=affected[0], last=affected[-1], count=len(affected),
                               peak_frame=max(values, key=values.get))
    require(spans["NorthB"]["first"] < 10 and spans["NorthB"]["last"] > 12
            and spans["SouthA"]["first"] == 9, "subframe edges")
    return dict(errors=clean, damage_peak=peaks, damage_order=history, above_tolerance=spans,
                compute=compute, revisit=revisit)


def review(output):
    root = Path(output).resolve(strict=True)
    src, dst = _host(root/"producer"), _host(root/"receiver")
    source = root/"producer"/"result"
    m, r = src["manifest"], read(root/"receipt.json")
    require(src["pid"] != dst["pid"] and src["build"] == dst["build"] == m["build"] and m == dst["manifest"]
            and src["orders"] == dst["orders"], "host mismatch")
    ids = {s["name"]: s["slot_id"] for s in m["slots"]}
    good = _hashes(source/"good")
    require(len(good) == 46 and good == src["files"] == dst["files"] == _hashes(root/"receiver"/"result"/"playback")
            and good["scene.blend"] == m["blend_sha256"] and set(ids) == set(RANGES), "trusted hashes")
    for row in m["slots"]:
        name = row["name"]
        start, end = RANGES[name]
        require((start, end) == (row["frame_start"], row["frame_end"]) and
                row["frames"] == [good[file(name, n)] for n in range(start, end+1)], "slot")
    head = dict(good)
    for name, frames in HEAD.items():
        for n in frames:
            del head[file(name, n)]
    bad = dict(head)
    for n in MIDDLE["NorthB"]:
        del bad[file("NorthB", n)]
    require(_hashes(source/"compute") == {"scene.blend": _hashes(source/"work")["scene.blend"]}
            and _hashes(root/"fixed") == _hashes(source/"head") == head
            and _hashes(root/"partial") == _hashes(source/"damaged") == bad, "restoration or control bytes")
    require(r["untouched"] and [x["reverted"] for x in r["restored"]] == [4, 3]
            and r["first"]["slot_ids"] == [ids["NorthB"]] and r["first"]["remaining"] == 4
            and r["second"]["slot_ids"] == [ids[name] for name in HEAD] and r["second"]["complete"], "repair")
    _plans(src, dst, ids)
    return dict(pids=[src["pid"], dst["pid"]], build=m["build"], restored=True, **_compare(src, dst))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
