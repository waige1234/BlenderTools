"""仅在独立工厂后台生成两个可信样例及受控的错帧对照。"""

import json
import os
from pathlib import Path
import sys


def setup():
    import bpy
    import BlenderTools as bt
    import blender_cache as runner
    import blender_physics as fx
    from blender_phase_one import check, digest, success

    for mod in (runner, fx):
        mod.bpy, mod.bt, mod.check, mod.digest, mod.success = bpy, bt, check, digest, success
    runner.fx = fx
    return runner, fx


def trusted(root, source, name, gravity):
    scene, path = runner.prepare(root, source, name+"_work")
    scene.gravity.z = gravity
    scene.frame_set(1)
    cache = scene.rigidbody_world.point_cache
    sheet = scene.objects["Sheet"]
    check(not cache.use_disk_cache and sheet.modifiers["Fabric"].point_cache.use_disk_cache,
          "body in memory, sheet on disk")
    check(not (path.parent/"blendcache_scene").exists(), "occupied before bake")
    with bpy.context.temp_override(point_cache=cache):
        check(bpy.ops.ptcache.bake.poll() and bpy.ops.ptcache.bake(bake=True) == {"FINISHED"}, "bake")
    samples = runner.sample(scene)
    saved = runner.branch(root, name)
    signature = fx.store(saved)
    cache_dir = saved.parent/"blendcache_scene"
    cache_dir.mkdir()
    for frame in range(1, 33):
        file = f"Fabric_{frame:06d}_00.bphys"
        runner.copy_file(path.parent/cache_dir.name/file, cache_dir/file)
    guard = runner.files(saved.parent)
    scene = fx.reopen(saved, signature)
    state = fx.snapshot()
    row = success(bt.cloth())["items"][0]
    manifest = success(bt.cache_manifest(object_uid=row["object"]["uid"],
                                         modifier_uid=row["modifier"]["persistent_uid"], timeout=30))
    check(state == fx.snapshot() and manifest["blend_sha256"] == signature, "source changed")
    check(success(bt.cache_package(directory=str(saved.parent), manifest=manifest))["complete"], "bad source")
    replay = runner.sample(scene)
    check(guard == runner.files(saved.parent), "source files changed")
    return dict(manifest=manifest, samples=samples, replay=replay)


def run(root):
    base = fx.snapshot()
    original = root/"original.blend"
    initial = fx.store(original)
    scene = bpy.data.scenes.new("BT_Package")
    bpy.context.window.scene = scene
    fx.build(scene)
    scene.rigidbody_world.point_cache.name = "Rigid"
    scene.objects["Sheet"].modifiers["Fabric"].point_cache.name = "Fabric"
    source = root/"source.blend"
    fixture = fx.store(source)
    good = trusted(root, source, "good", -9.81)
    variant = trusted(root, source, "variant", -4.0)
    damaged = runner.branch(root, "damaged")
    runner.copy_file(root/"good"/"scene.blend", damaged)
    cache = damaged.parent/"blendcache_scene"
    cache.mkdir()
    # 仅在本次已知生成的对照中测量错帧形变。接收器不允许加载不匹配的包。
    for frame in range(1, 33):
        if frame == 8:
            continue
        name = f"Fabric_{frame:06d}_00.bphys"
        origin = "variant" if frame == 16 else "good"
        runner.copy_file(root/origin/cache.name/name, cache/name)
    guard = runner.files(damaged.parent)
    mismatch = success(bt.cache_package(directory=str(damaged.parent), manifest=good["manifest"]))
    check([(x["frame"], x["reason"]) for x in mismatch["items"]] ==
          [(8, "MISSING"), (16, "CONTENT_MISMATCH")], mismatch)
    scene = fx.reopen(damaged, good["manifest"]["blend_sha256"])
    flags = success(bt.plan_cache_invalidation(inspect_content=True))["items"][3]
    control = runner.sample(scene)
    fx.reopen(original, initial)
    check(base == fx.snapshot() and guard == runner.files(damaged.parent) and digest(source) == fixture, "reset")
    return dict(good=good, variant=variant, mismatch=mismatch, control=control, flags=flags,
                before=base, after=fx.snapshot(), restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, digest, success
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    runner, fx = setup()
    report = run(root)
    report.update(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
