"""工厂后台模拟对照，离线核实点缓存、刚体接触、布料与毛发。"""

import argparse
from hashlib import sha256
import json
from math import dist, isfinite
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
else:
    from run_material_test import _launch, read, require


TOLERANCE = 1e-5


def _distance(left, right):
    errors = [dist(a, b) for a, b in zip(left, right, strict=True)]
    require(all(isfinite(e) for e in errors), "non-finite distance")
    return max(errors)


def _check_state(row, frame, baked):
    require(row["before"]["frame"] == [frame, 0] and row["original"] == 2
            and len(row["vertices"]) == 25 and isfinite(row["z"]), "sample")
    world, ps, spare, live, node = row["caches"]
    require(world["owner"]["kind"] == "RIGID_WORLD" and world["owner"]["scene"]["name"] == "BT_Physics"
            and ps["owner"]["system"] == "Fibers" and ps["owner"]["object"]["name"] == "Patch",
            "world/particle ownership")
    require(spare["owner"] == live["owner"] and spare["owner"]["object"]["name"] == "Sheet"
            and [spare["name"], live["name"]] == ["Spare", "Live"] and not spare["active"]
            and live["active"] and not spare["is_baked"] and not ps["is_baked"], "inactive slot")
    require(node["node_type"] == "GeometryNodeSimulationOutput" and node["status"] == "CONFIG_ONLY"
            and node["owner"]["object"]["name"] == "Zone", "node ownership")
    require(not any(c["playback_verified"] for c in row["caches"]), "overclaim")
    for slot in (world, live):
        require(slot["is_baked"] == baked and not slot["is_baking"] and slot["in_range"]
                and [slot["frame_start"], slot["frame_end"]] == [1, 32]
                and not slot["use_disk_cache"] and not slot["use_external"], "cache flags")


def measure(report):
    setup = report["setup"]
    require(report["base"] == report["after"] and report["restored"] and report["empty"] == 4, "restore")
    body = setup["physics"]
    require(body["bullet"] and body["world"]["enabled"] and body["fps"] == 24 and body["use_gravity"]
            and all(body["rna"].values()), "host support")
    bodies = [x for x in body["items"] if x["kind"] == "RIGID_BODY"]
    require([b["type"] for b in bodies] == ["ACTIVE", "PASSIVE"] and all(
        b["collision_shape"] == "BOX" and b["in_world_collection"] for b in bodies), "rigid bodies")
    cloth, = setup["cloth"]["items"]
    require(cloth["pin"] == dict(group="Pin", found=True, positive_vertices=5), "pin group")
    guides, hair = setup["hair"]["items"]
    require(guides["kind"] == "CURVES" and guides["surface"]["name"] == "Patch"
            and (guides["strands"], guides["points"]) == (2, 6) and report["guides"]["total"] == 6
            and hair["kind"] == "PARTICLE_HAIR" and hair["seed"] == 7 and hair["count"] == 12, "hair")
    seeds = report["seeds"]
    require(len(seeds) == 3 and all(len(s) == 12 for s in seeds) and all(
        x["keys"] == 4 and abs(dist(x["root"], x["tip"])-.8) <= TOLERANCE for s in seeds for x in s), "keys")
    roots = [[x["root"] for x in s] for s in seeds]
    changed = _distance(roots[0], roots[1])
    require(changed > .1 and seeds[0] == seeds[2], "seed replay")
    states = report["states"]
    frames = dict(start=1, jump16=16, step8=8, step16=16, step32=32, replay=8,
                  baked32=32, baked8=8, reload32=32, reload8=8, reload16=16)
    require(set(states) == set(frames), "state coverage")
    for key, frame in frames.items():
        _check_state(states[key], frame, key.startswith(("baked", "reload")))
    jump, step = states["jump16"], states["step16"]
    jump_error = _distance(jump["vertices"], step["vertices"])
    require(jump_error > .3 and jump["caches"][3]["is_frame_skip"]
            and not step["caches"][3]["is_frame_skip"] and jump["z"] == 2, "jump")
    z = [states[name]["z"] for name in ("start", "step8", "step16", "step32")]
    require(z[0] == 2 and 1 < z[1] < 2 and max(abs(v-.5) for v in z[2:]) < .001, "contact")
    pins = states["start"]["vertices"][:5]
    pin_error = max(_distance(pins, row["vertices"][:5]) for row in states.values())
    require(pin_error <= TOLERANCE and step["vertices"][-1][2] < 1.2, "deformation")
    errors = []
    for key, frame in frames.items():
        if key.startswith(("baked", "reload", "replay")):
            original = states["step"+str(frame)]
            errors.extend((abs(states[key]["z"]-original["z"]),
                           _distance(original["vertices"], states[key]["vertices"])))
    require(max(errors) <= TOLERANCE and report["calls"] in (["body"], ["body", "cloth"]), "playback")
    zone = {k: state["zone_x"] for k, state in states.items()}
    require(all(isfinite(x) for x in zone.values()) and all(
        abs(zone[k]-frames[k]*.125) <= TOLERANCE for k in ("start", "step8", "step16", "step32", "replay")),
        "node accumulation")
    require(abs(zone["step16"]-zone["jump16"]) > 1 and abs(zone["step32"]-zone["reload32"]) > 1,
            "unbaked node replay")
    return dict(z=z, jump_z=jump["z"], jump_error=jump_error, pin_error=pin_error, zone=zone,
                corner_z=step["vertices"][-1][2], playback_error=max(errors), seed_error=changed,
                reloaded_outdated=states["reload8"]["caches"][0]["is_outdated"],
                bake_calls=report["calls"], samples=len(states))


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    report = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=report["pid"], code=0), "host exit")
    names = ("original.blend", "simulation.blend")
    require({p.name for p in root.iterdir()} == {*names, "receipt.json"}, "unexpected output")
    require([sha256((root/n).read_bytes()).hexdigest() for n in names] == report["files"], "file changed")
    return dict(pid=report["pid"], build=report["build"], restored=True, **measure(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    if args.blender:
        _launch(args.blender, args.output, "blender_physics.py")
    print(json.dumps(review(args.output), allow_nan=False))
