"""仅在启动器的两个独立工厂进程创建、检查和回放本次的多槽样例。"""

import json
import os
from pathlib import Path
import sys


OBJECTS = ("North", "South")


def switch(scene, name, slot):
    mod = scene.objects[name].modifiers["Fabric"]
    mod.point_cache.point_caches.active_index = slot
    scene.frame_set(1)
    pc = mod.point_cache
    check(pc.name == name+"AB"[slot], "active cache")
    return pc


def sample(scene):
    result = {}
    for slot in (1, 0):
        for name in OBJECTS:
            pc = switch(scene, name, slot)
            check(pc.is_baked and pc.use_disk_cache and pc.index == slot, "baked")
            result[pc.name] = []
        for frame in range(1, 17):
            scene.frame_set(frame)
            for name in OBJECTS:
                obj = scene.objects[name]
                data = success(bt.simulation_result(object_uid=obj.session_uid, limit=25))
                check(len(data["items"]) == 25, "vertices")
                result[obj.modifiers["Fabric"].point_cache.name].append([p["world"] for p in data["items"]])
    return result


def copy_frames(src, dst):
    cache = dst/"blendcache_scene"
    cache.mkdir()
    for name in OBJECTS:
        for i, suffix in enumerate("AB"):
            for frame in range(1, 17):
                file = f"{name}{suffix}_{frame:06d}_{i:02d}.bphys"
                runner.copy_file(src/cache.name/file, cache/file)


def build(root, ranges):
    scene = bpy.data.scenes.new("BT_Slots")
    bpy.context.window.scene = scene
    scene.frame_end = max(end for _, end in ranges.values())
    fx.extra(scene)
    north = scene.objects["Sheet"]
    north.name = "North"
    south = north.copy()
    south.data = north.data.copy()
    south.name = "South"
    south.location.x = 3
    scene.collection.objects.link(south)
    for obj in (north, south):
        mod = obj.modifiers["Fabric"]
        mod.point_cache.name = obj.name+"A"
        pc = mod.point_cache
        pc.frame_start, pc.frame_end = ranges[pc.name]
        with bpy.context.temp_override(point_cache=mod.point_cache):
            check(bpy.ops.ptcache.add.poll() and bpy.ops.ptcache.add() == {"FINISHED"}, "add")
        mod.point_cache.name = obj.name+"B"
        pc = mod.point_cache
        pc.frame_start, pc.frame_end = ranges[pc.name]
    scene.frame_set(1)
    path = runner.branch(root, "work")
    fixture = fx.store(path)
    scene = fx.reopen(path, fixture)
    # 仅在空的工作目录构造冲突。检查后重开未烘焙基线，不在冲突布局中烘焙。
    for name in OBJECTS:
        pc = scene.objects[name].modifiers["Fabric"].point_cache
        pc.name = "Overlap"
        pc.use_disk_cache = True
    state = fx.snapshot()
    report = success(bt.plan_cache_invalidation())
    collisions = [r["owner"]["object"]["name"] for r in report["items"] if "CACHE_PATH_COLLISION" in r["risks"]]
    check(state == fx.snapshot() and collisions == list(OBJECTS) and not list(path.parent.rglob("*.bphys")),
          ("path isolation", collisions))
    scene = fx.reopen(path, fixture)
    for name in OBJECTS:
        for i, scale in enumerate((.55, 1.0)):
            pc = switch(scene, name, i)
            scene.objects[name].modifiers["Fabric"].settings.time_scale = scale
            pc.use_disk_cache = True
            with bpy.context.temp_override(point_cache=pc):
                check(bpy.ops.ptcache.bake.poll() and bpy.ops.ptcache.bake(bake=True) == {"FINISHED"}, "bake")
    scene.frame_set(1)
    return scene, path, fixture, collisions


def produce(root):
    ranges = {name+suffix: (1, 16) for name in OBJECTS for suffix in "AB"}
    scene, path, _, collisions = build(root, ranges)
    saved = runner.branch(root, "good")
    signature = fx.store(saved)
    copy_frames(path.parent, saved.parent)
    original = sample(scene)
    return saved, signature, dict(original=original, collisions=collisions)


def receive(root):
    parent = root.parent.parent
    data = json.loads((parent/"producer"/"result"/"receipt.json").read_bytes())
    m = data["manifest"]
    check(data["pid"] != os.getpid() and data["restored"] and m["build"] == bpy.app.build_hash.decode(), "source")
    before = fx.snapshot()
    states = {key: success(bt.cache_package(directory=str(parent/key), manifest=m))
              for key in ("damaged", "partial", "fixed")}
    check(before == fx.snapshot() and [states[k]["total"] for k in states] == [2, 1, 0]
          and [states[k]["complete"] for k in states] == [False, False, True], "gate")
    saved = runner.branch(root, "playback")
    runner.copy_file(parent/"fixed"/saved.name, saved)
    copy_frames(parent/"fixed", saved.parent)
    check(success(bt.cache_package(directory=str(saved.parent), manifest=m))["complete"], "copy")
    return saved, m["blend_sha256"], dict(states=states, expected=m)


def run(root):
    before = fx.snapshot()
    original = root/"original.blend"
    initial = fx.store(original)
    saved, signature, data = (produce if root.parent.name == "producer" else receive)(root)
    files = runner.files(saved.parent)
    scene = fx.reopen(saved, signature)
    state = fx.snapshot()
    m = success(bt.cache_slots_manifest(timeout=30))
    check(state == fx.snapshot() and m["blend_sha256"] == signature and m == data.pop("expected", m), "binding")
    check(len(m["slots"]) == 4 and success(bt.cache_package(directory=str(saved.parent), manifest=m))["complete"],
          "manifest")
    samples = sample(scene)
    fx.reopen(original, initial)
    check(before == fx.snapshot() and files == runner.files(saved.parent), "restore")
    return dict(data, pid=os.getpid(), build=m["build"], version=bpy.app.version_string, before=before,
                after=fx.snapshot(), restored=True, manifest=m, samples=samples, files=files)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, success
    from blender_cache_package import setup
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile"
          and root.parent.name in ("producer", "receiver"), "profile")
    runner, fx = setup()
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(run(root), stream, allow_nan=False)
