"""两进程缓存包对照。只在不存在的新目录创建渲染无关的工厂样例。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__:
    from .run_material_test import _launch, read, require
    from .run_cache_test import _error
else:
    from run_material_test import _launch, read, require
    from run_cache_test import _error


def _hashes(path):
    return {p.relative_to(path).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in path.rglob("*") if p.is_file()}


def _copy(src, dst):
    with dst.open("xb") as stream:
        stream.write(src.read_bytes())


def _ok(result):
    require(result["ok"], str(result.get("error")))
    return result["data"]


def run(blender, output):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    root = Path(output).resolve()
    root.mkdir()
    source = _launch(blender, root/"producer", "blender_cache_package.py")/"result"
    data = read(source/"receipt.json")
    baseline = _hashes(source)
    m = data["good"]["manifest"]
    fixed, swapped = root/"fixed", root/"swapped"
    swapped.mkdir()
    _copy(source/"good"/"scene.blend", swapped/"scene.blend")
    folder = swapped/"blendcache_scene"
    folder.mkdir()
    for frame in range(1, 33):
        name = f"Fabric_{frame:06d}_00.bphys"
        _copy(source/("variant" if frame == 16 else "good")/folder.name/name, folder/name)
    args = dict(source=str(source/"damaged"), donor=str(source/"good"), output_dir=str(fixed), manifest=m)
    wrong = _ok(bt.plan_cache_repair(**dict(args, donor=str(swapped))))
    require(not wrong["ready"] and "DONOR_MISMATCH" in wrong["blockers"], "wrong donor")
    plan = _ok(bt.plan_cache_repair(**args))
    require(plan["ready"] and plan["count"] == 2, "plan")
    result = _ok(bt.repair_cache_copy(plan=plan))
    token = result.pop("recovery")
    require(result["complete"] and result["repaired"] == 2, "repair")
    healthy = _hashes(fixed)
    require(healthy == _hashes(source/"good"), "different output")
    require(not bt.repair_cache_copy(plan=plan)["ok"], "output reuse")
    _launch(blender, root/"receiver", "blender_cache_replay.py")
    note = fixed/"user-note"
    with note.open("xb") as stream:
        stream.write(b"external")
    identities = {p: (p.stat().st_ino, p.stat().st_mtime_ns) for p in fixed.rglob("*") if p.is_file()}
    conflict = bt.restore_cache_copy(token=token)
    require(not conflict["ok"] and conflict["error"]["code"] == "RESTORE_CONFLICT"
            and note.read_bytes() == b"external" and all(
                (p.stat().st_ino, p.stat().st_mtime_ns) == v for p, v in identities.items()), "restore conflict")
    note.rename(root/"retained-note")
    require(healthy == _hashes(fixed), "changed during conflict")
    restored = _ok(bt.restore_cache_copy(token=token))
    require(restored["restored"] and restored["reverted"] == 2 and _hashes(fixed) == _hashes(source/"damaged")
            and bt.restore_cache_copy(token=token)["error"]["code"] == "UNKNOWN_RECOVERY", "rollback")
    require(_hashes(source) == baseline, "source modified")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(before=baseline, healthy=healthy, repaired=result, restored=restored,
                       conflict=conflict["error"]["code"], donor=wrong["blockers"]), stream, allow_nan=False)
    return review(root)


def _host(root):
    result = read(root/"result"/"receipt.json")
    require(read(root/"exit.json") == dict(code=0, pid=result["pid"])
            and result["before"] == result["after"] and result["restored"], "host")
    return result


def review(output):
    root = Path(output).resolve(strict=True)
    src, dst = _host(root/"producer"), _host(root/"receiver")
    r = read(root/"receipt.json")
    source = root/"producer"/"result"
    require(src["build"] == dst["build"] and src["pid"] != dst["pid"]
            and src["good"]["manifest"] == dst["manifest"], "independent process")
    require(_hashes(source) == r["before"] and r["healthy"] == _hashes(source/"good")
            == dst["files"] == _hashes(root/"receiver"/"result"/"playback"), "package identity")
    require(_hashes(root/"fixed") == _hashes(source/"damaged") and r["restored"]["reverted"] == 2
            and r["conflict"] == "RESTORE_CONFLICT" and (root/"retained-note").read_bytes() == b"external"
            and r["donor"] == ["DONOR_MISMATCH"], "restoration evidence")
    clean, variant = r["healthy"], _hashes(source/"variant")
    damaged = _hashes(source/"damaged")
    eight, sixteen = [f"blendcache_scene/Fabric_{n:06d}_00.bphys" for n in (8, 16)]
    require(len(clean) == 33 and clean[sixteen] != variant[sixteen]
            and dst["manifest"]["blend_sha256"] == clean["scene.blend"]
            and dst["manifest"]["frames"] == [clean[f"blendcache_scene/Fabric_{i:06d}_00.bphys"]
                                                for i in range(1, 33)], "trusted inventory")
    wrong = dict(clean, **{sixteen: variant[sixteen]})
    require(_hashes(root/"swapped") == wrong and damaged == {k: v for k, v in wrong.items() if k != eight},
            "wrong-frame fixture")
    rejected = dst["rejected"]
    require("PROJECT_MISMATCH" in rejected["wrong"]["issues"]
            and [(x["frame"], x["reason"]) for x in rejected["swapped"]["items"]] == [(16, "CONTENT_MISMATCH")]
            and rejected["damaged"] == src["mismatch"] and [x["frame"] for x in src["mismatch"]["items"]] == [8, 16],
            "localization")
    errors, repaired = {}, []
    for k in ("32", "8", "16"):
        base = src["good"]["samples"][k]
        errors[k] = _error(base, src["control"][k])
        for check in (src["good"]["replay"][k], dst["samples"][k]):
            repaired.extend((_error(base, check), abs(base["z"]-check["z"])))
    require(errors["32"] == 0 and errors["8"] > .00001 and errors["16"] > .1 and max(repaired) <= .00001
            and _error(src["control"]["16"], src["variant"]["samples"]["16"]) <= .00001, "playback")
    return dict(pids=[src["pid"], dst["pid"]], build=src["build"], restored=True,
                before=errors, after=max(repaired), checked_frames=32, repaired=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
