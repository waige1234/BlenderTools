"""两进程四槽布料试验。分两步修复全新副本，仅回放通过完整校验的本轮样例。"""

import argparse
import json
import math
import os
from pathlib import Path
import sys

if __package__:
    from .run_cache_package_test import _copy, _hashes, _host, _launch, _ok, read, require
else:
    from run_cache_package_test import _copy, _hashes, _host, _launch, _ok, read, require


MISSING = "blendcache_scene/NorthA_000008_00.bphys"
WRONG = "blendcache_scene/SouthB_000012_01.bphys"
SWAP = "blendcache_scene/SouthA_000012_00.bphys"


def _stamps(folder):
    result = {}
    for path in folder.rglob("*"):
        if path.is_file():
            s = path.stat()
            result[path.relative_to(folder).as_posix()] = (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
    return result


def run(blender, output):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    root = Path(output).resolve()
    root.mkdir()
    source = _launch(blender, root/"producer", "blender_cache_slots.py")/"result"
    m = _host(source.parent)["manifest"]
    donor = source/"good"
    ids = {r["name"]: r["slot_id"] for r in m["slots"]}
    damaged, partial, fixed = [root/k for k in ("damaged", "partial", "fixed")]
    damaged.mkdir()
    (damaged/"blendcache_scene").mkdir()
    trusted = _hashes(donor)
    for path in trusted:
        if path != MISSING:
            _copy(donor/(SWAP if path == WRONG else path), damaged/path)
    baseline = _hashes(damaged)
    before = {path: _stamps(path) for path in (donor, damaged)}

    def repair(src, dst, slot, remaining):
        args = dict(source=str(src), donor=str(donor), output_dir=str(dst), manifest=m, slot_ids=[ids[slot]])
        plan = _ok(bt.plan_cache_repair(**args))
        require(plan["ready"] and plan["remaining"] == remaining and plan["count"] == 1
                and plan["sample"][0]["slot_id"] == ids[slot], "selection")
        result = _ok(bt.repair_cache_copy(plan=plan))
        require(result["complete"] == (not remaining) and result["repaired"] == 1
                and result["remaining"] == remaining and result["slot_ids"] == [ids[slot]], "delivery")
        return result.pop("recovery"), result

    one, first = repair(damaged, partial, "NorthA", 1)
    intermediate = _hashes(partial)
    require(intermediate == dict(baseline, **{MISSING: trusted[MISSING]}), "unselected damage")
    stamp = _stamps(partial)
    two, second = repair(partial, fixed, "SouthB", 0)
    require(_hashes(fixed) == trusted and stamp == _stamps(partial), "second delivery")
    stamps = _stamps(fixed)
    require(len({s[:2] for path in (donor, damaged, partial, fixed) for s in _stamps(path).values()})
            == sum(len(x) for x in (trusted, baseline, intermediate, trusted)), "shared files")
    _launch(blender, root/"receiver", "blender_cache_slots.py")
    require(stamps == _stamps(fixed) and _hashes(fixed) == trusted, "replayed in place")
    other = fixed/SWAP
    stat = other.stat()
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns+2000000000))
    changed = _stamps(fixed)
    conflict = bt.restore_cache_copy(token=two)
    require(not conflict["ok"] and conflict["error"]["code"] == "RESTORE_CONFLICT"
            and changed == _stamps(fixed) and _hashes(fixed) == trusted, "external change")
    os.utime(other, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    def restore(token, folder, previous, target, expected):
        result = _ok(bt.restore_cache_copy(token=token))
        current = _stamps(folder)
        require(result["reverted"] == 1 and _hashes(folder) == expected
                and all(current[p] == s for p, s in previous.items() if p != target), "untouched files")
        return result

    undo2 = restore(two, fixed, stamps, WRONG, intermediate)
    undo1 = restore(one, partial, stamp, MISSING, baseline)
    require(all(_stamps(k) == v for k, v in before.items()) and _hashes(donor) == trusted
            and _hashes(damaged) == baseline, "inputs")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(first=first, second=second, intermediate=intermediate, baseline=baseline, trusted=trusted,
                       conflict=conflict["error"]["code"], restored=[undo2, undo1], isolated=True,
                       unselected_unchanged=True), stream, allow_nan=False)
    return review(root)


def _error(a, b):
    require(len(a) == len(b) == 16 and all(len(f) == 25 and all(len(v) == 3 and all(map(math.isfinite, v))
            for v in f) for f in a+b), "sample shape")
    return max(math.dist(p, q) for x, y in zip(a, b) for p, q in zip(x, y))


def review(output):
    root = Path(output).resolve(strict=True)
    src, dst = _host(root/"producer"), _host(root/"receiver")
    r = read(root/"receipt.json")
    m = src["manifest"]
    require(src["pid"] != dst["pid"] and src["build"] == dst["build"] == m["build"]
            and m == dst["manifest"], "process or bindings")
    good = _hashes(root/"producer"/"result"/"good")
    require(len(good) == 65 and good == src["files"] == dst["files"] == r["trusted"]
            == _hashes(root/"receiver"/"result"/"playback") and m["blend_sha256"] == good["scene.blend"],
            "trusted files")
    require(src["collisions"] == ["North", "South"], "disk path collision")
    ids = {}
    for row in m["slots"]:
        i, name = row["slot"], row["name"]
        require(i in (0, 1) and name == row["object"]+"AB"[i] and row["modifier"] == "Fabric"
                and row["active"] == (i == 1) and row["index"] == i and row["vertices"] == 25
                and row["frames"] == [good[f"blendcache_scene/{name}_{n:06d}_{i:02d}.bphys"]
                                      for n in range(1, 17)], "owner")
        ids[name] = row["slot_id"]
    require(set(ids) == {"NorthA", "SouthA", "NorthB", "SouthB"} and len(set(ids.values())) == 4, "slots")
    mid = dict(good, **{WRONG: good[SWAP]})
    bad = {k: v for k, v in mid.items() if k != MISSING}
    require(mid != good and mid == _hashes(root/"fixed") == r["intermediate"]
            and bad == _hashes(root/"partial") == _hashes(root/"damaged") == r["baseline"]
            and r["conflict"] == "RESTORE_CONFLICT" and r["isolated"] and r["unselected_unchanged"]
            and [x["reverted"] for x in r["restored"]] == [1, 1], "restored states")
    issues = [(ids["NorthA"], 8, "MISSING"), (ids["SouthB"], 12, "CONTENT_MISMATCH")]
    for i, name in enumerate(("damaged", "partial", "fixed")):
        state = dst["states"][name]
        require(state["complete"] == (i == 2) and state["checked_frames"] == 64
                and [(x["slot_id"], x["frame"], x["reason"]) for x in state["items"]] == issues[i:], "gate")
        if i < 2:
            result = r[("first", "second")[i]]
            require(result["slot_ids"] == [issues[i][0]] and result["repaired"] == 1
                    and result["remaining"] == 1-i and result["complete"] == bool(i), "repair")
    errors = {k: max(_error(src["original"][k], x["samples"][k]) for x in (src, dst)) for k in ids}
    contrast = {k: _error(dst["samples"][k+"A"], dst["samples"][k+"B"]) for k in ("North", "South")}
    require(max(errors.values()) <= 1e-5 and min(contrast.values()) > .5, "slot playback")
    return dict(pids=[src["pid"], dst["pid"]], build=m["build"], restored=True, frames=64,
                errors=errors, contrast=contrast, conflict=r["conflict"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
