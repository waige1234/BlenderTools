"""工厂测试。只在源进程对本轮构造的缺帧和换帧对照做求值。接收进程拒绝残缺包。"""

import json
import math
import os
from pathlib import Path
import sys


RANGES = {"NorthA": (1, 12), "NorthB": (5, 16), "SouthA": (8, 19), "SouthB": (14, 22)}
ORDERS = {"linear": list(range(1, 25)),
          "seek": [16, 12, 8, 11, 12, 12, 19, 22, 16, 24, 4, 12, 13, 14, 15, 16, 1, 5, 7, 20, 21, 22, 23]}
MIDDLE = "NorthB_000012_01.bphys"
ENDS = ("NorthA_000012_00.bphys", "SouthB_000022_01.bphys")


def clone(root, label, saved, missing=(), swap=False):
    path = runner.branch(root, label)
    runner.copy_file(saved, path)
    copy_frames(saved.parent, path.parent, missing, swap)
    return path


def copy_frames(src, dst, missing=(), swap=False):
    cache = dst/"blendcache_scene"
    cache.mkdir()
    for key, (start, end) in RANGES.items():
        for n in range(start, end+1):
            name = f"{key}_{n:06d}_{'AB'.index(key[-1]):02d}.bphys"
            if name not in missing:
                origin = ENDS[0] if swap and name == MIDDLE else name
                runner.copy_file(src/cache.name/origin, cache/name)


def sample(scene, suffix, order, baked):
    for obj in slots.OBJECTS:
        pc = scene.objects[obj].modifiers["Fabric"].point_cache
        if pc.name != obj+suffix:
            pc = slots.switch(scene, obj, "AB".index(suffix))
        check(pc.name == obj+suffix and pc.is_baked == pc.use_disk_cache == baked
              and (pc.frame_start, pc.frame_end) == RANGES[pc.name], "slot binding")
    points = {obj+suffix: [] for obj in slots.OBJECTS}
    for n in order:
        base = math.floor(n)
        scene.frame_set(base, subframe=n-base)
        check(scene.frame_current == base and scene.frame_subframe == n-base, "wrong sample time")
        for obj in slots.OBJECTS:
            data = success(bt.simulation_result(object_uid=scene.objects[obj].session_uid, limit=25))
            check(len(data["items"]) == 25, "vertex count")
            points[obj+suffix].append([p["world"] for p in data["items"]])
    return points


def replay(path, signature, *, baked=True, passes="AB", orders=ORDERS):
    files = runner.files(path.parent)
    result = {}
    for key, order in orders.items():
        result[key] = {}
        for suffix in passes:
            scene = fx.reopen(path, signature)
            check(scene.frame_current == 1, "cold start")
            result[key].update(sample(scene, suffix, order, baked))
            check(files == runner.files(path.parent), "cache rewritten")
    return result


def manifest(path, signature):
    scene = fx.reopen(path, signature)
    state = fx.snapshot()
    m = success(bt.cache_slots_manifest(timeout=30))
    check(state == fx.snapshot() and scene.frame_current == 1 and signature == m["blend_sha256"], "source")
    check({s["name"]: (s["frame_start"], s["frame_end"]) for s in m["slots"]} == RANGES, "ranges")
    return m


def inspect(path, m, frames=ORDERS["seek"]):
    state = fx.snapshot()
    result = success(bt.plan_cache_playback(directory=str(path.parent), manifest=m, frames=frames,
                                            limit=100, timeout=30))
    check(state == fx.snapshot(), "inspection changed scene")
    return result


def produce(root):
    scene, work, fixture, _ = slots.build(root, RANGES)
    saved = runner.branch(root, "good")
    signature = fx.store(saved)
    copy_frames(work.parent, saved.parent)
    original = {}
    for suffix in "BA":
        original.update(sample(scene, suffix, ORDERS["linear"], True))
    guard = runner.files(saved.parent)
    m = manifest(saved, signature)
    check(inspect(saved, m)["complete"], "trusted")
    clean = replay(saved, signature)
    # 同一初始工程的活动 B 槽，保留内存模式，在没有磁盘缓存的目录分别冷启动。
    unbaked = runner.branch(root, "compute")
    runner.copy_file(work, unbaked)
    computed = replay(unbaked, fixture, baked=False, passes="B")
    check(list(unbaked.parent.iterdir()) == [unbaked], "unexpected disk output")
    # 受控负例仅来自刚完成的同一批烘焙。不使用外部工程，不放宽接收门槛。
    missing = clone(root, "damaged", saved, (*ENDS, MIDDLE))
    ends = clone(root, "ends", saved, ENDS)
    swapped = clone(root, "swap", saved, swap=True)
    controls = {}
    for key, path in (("damaged", missing), ("ends", ends), ("swap", swapped)):
        report = inspect(path, m)
        check(not report["complete"], "control was not rejected")
        controls[key] = dict(report=report, samples=replay(path, signature))
    check(guard == runner.files(saved.parent), "trusted bytes")
    return dict(manifest=m, original=original, samples=clean, computed=computed, controls=controls, files=guard)


def receive(root, orders=ORDERS):
    parent = root.parent.parent
    src = parent/"producer"/"result"
    source = json.loads((src/"receipt.json").read_bytes())
    m = source["manifest"]
    check(source["pid"] != os.getpid() and m["build"] == bpy.app.build_hash.decode()
          and source["restored"] and source["orders"] == orders, "producer")
    plans = {key: inspect(path/"scene.blend", m, orders["seek"]) for key, path in
             (("damaged", src/"damaged"), ("partial", parent/"partial"), ("fixed", parent/"fixed"))}
    check([p["complete"] for p in plans.values()] == [False, False, True], "unsafe delivery")
    path = clone(root, "playback", parent/"fixed"/"scene.blend")
    check(inspect(path, m, orders["seek"])["complete"], "copy")
    files = runner.files(path.parent)
    received = manifest(path, m["blend_sha256"])
    check(m == received, "changed binding")
    samples = replay(path, m["blend_sha256"], orders=orders)
    check(files == runner.files(path.parent), "playback files")
    return dict(manifest=received, samples=samples, plans=plans, files=files)


def main(script, producer, orders):
    global bpy, bt, slots, check, success, runner, fx
    import bpy
    import BlenderTools as bt
    import blender_cache_slots as slots
    from blender_phase_one import check, destination, success
    from blender_cache_package import setup
    root = destination(script)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile"
          and root.parent.name in ("producer", "receiver"), "profile")
    runner, fx = setup()
    slots.check, slots.success = check, success
    slots.bt, slots.bpy, slots.runner, slots.fx = bt, bpy, runner, fx
    before = fx.snapshot()
    original = root/"original.blend"
    initial = fx.store(original)
    report = producer(root) if root.parent.name == "producer" else receive(root, orders)
    fx.reopen(original, initial)
    after = fx.snapshot()
    check(before == after, "factory state")
    report.update(before=before, after=after, restored=True, pid=os.getpid(), orders=orders,
                  build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    main(__file__, produce, ORDERS)
