"""只在新工厂后台的本次目录做点缓存写入对照。严禁对已有工程运行。"""

import json
import os
from pathlib import Path
import sys


def copy_file(source, target):
    check(source.is_file() and not source.is_symlink(), "source")
    with target.open("xb") as stream:
        stream.write(source.read_bytes())
    check(digest(source) == digest(target), "copy")


def branch(root, name):
    directory = root/name
    directory.mkdir()
    return directory/"scene.blend"


def files(root):
    return {p.relative_to(root).as_posix(): digest(p) for p in root.rglob("*") if p.is_file()}


def read(tool, **args):
    state = fx.snapshot()
    result = success(bt.call(tool, timeout=30, inspect_content=True, **args))
    check(fx.snapshot() == state, "query changed scene")
    return result


def impact(**args):
    return read("plan_cache_impact", **args)


def verify(baseline=None):
    return read("plan_cache_invalidation", baseline=baseline)


def sample(scene):
    samples = {}
    for frame in (32, 8, 16):
        scene.frame_set(frame)
        before = fx.snapshot()
        body = success(bt.simulation_result(object_uid=scene.objects["BallTest"].session_uid))
        cloth = success(bt.simulation_result(object_uid=scene.objects["Sheet"].session_uid, limit=25))
        samples[str(frame)] = dict(z=body["location"][2], vertices=[x["world"] for x in cloth["items"]])
        check(fx.snapshot() == before, "measurement changed state")
    return samples


def prepare(root, source, name, duplicate=False):
    path = branch(root, name)
    copy_file(source, path)
    scene = fx.reopen(path, digest(source))
    sheet = scene.objects["Sheet"]
    cloths = [sheet.modifiers["Fabric"].point_cache]
    if duplicate:
        peer = sheet.copy()
        peer.data = sheet.data.copy()
        scene.collection.objects.link(peer)
        peer.name = "Peer"
        peer.location.x = 8
        cloths.append(peer.modifiers["Fabric"].point_cache)
        cloths[-1].name = "fabric"
        scene.frame_set(1)
    check(not (path.parent/"blendcache_scene").exists(), "occupied")
    for slot in cloths:
        check(not (slot.is_baked or slot.use_external or slot.use_disk_cache), "unexpected existing cache")
        slot.use_disk_cache = True
        check(slot.use_disk_cache and slot.index == 0, "disk not enabled")
    return scene, path


def mutations(scene):
    obj = scene.objects["Sheet"]
    mod = obj.modifiers["Fabric"]
    pin = obj.vertex_groups["Pin"]
    baseline = verify()["snapshot"]
    changes = {}

    def compare(name):
        report = verify(baseline)
        changes[name] = report["changed"]
        check(name in report["changed"] and "INPUT_CHANGED" in report["risks"], report["changed"])

    gravity = scene.gravity.z
    scene.gravity.z = -4
    compare("clock_gravity")
    scene.gravity.z = gravity
    old = mod.settings.mass
    mod.settings.mass = old*2
    compare("cloth")
    mod.settings.mass = old
    pin.add([0], .25, "REPLACE")
    compare("pins")
    pin.add([0], 1, "REPLACE")
    z = obj.data.vertices[8].co.z
    obj.data.vertices[8].co.z = 3
    compare("geometry")
    obj.data.vertices[8].co.z = z
    rigid = scene.objects["BallTest"].rigid_body
    old = rigid.mass
    rigid.mass = old*3
    compare("systems")
    rigid.mass = old
    changes["restored"] = verify(baseline)["changed"]
    check(not set(changes["restored"])-{"flags"}, changes)
    return changes


def bake_case(root, source, kind):
    scene, path = prepare(root, source, kind)
    obj = scene.objects["Sheet"]
    mod = obj.modifiers["Fabric"]
    target = dict(object_uid=obj.session_uid, modifier_uid=mod.persistent_uid)
    prior = files(root)
    before = impact(**(target if kind == "cloth" else {}))
    inactive = impact(**target, slot=0)
    base = verify()
    check(files(root) == prior and not verify(base["snapshot"])["changed"], "read side effect")
    check("INACTIVE_TARGET" in inactive["blockers"] and "POSSIBLE_COLLATERAL" in before["blockers"], "scope")
    check(before["target"] is not None and before["total"] == 5 and before["items"][3]["disk"]["present"] == 0
          and not (path.parent/"blendcache_scene").exists(), "private directory required")
    # 本例明确允许整个新建样例参与计算。不得将单项目标当作单项写入保证。
    check(all(not (r["use_external"] or r["is_baked"] or r["is_baking"])
              for r in before["items"] if r["model"] == "POINT_CACHE"), "unexpected cache")
    cache = mod.point_cache if kind == "cloth" else scene.rigidbody_world.point_cache
    with bpy.context.temp_override(point_cache=cache):
        check(bpy.ops.ptcache.bake.poll(), "context")
        check(bpy.ops.ptcache.bake(bake=True) == {"FINISHED"}, "operator")
    after = verify(base["snapshot"])
    samples = sample(scene)
    saved = branch(root, kind+"_copy")
    signature = fx.store(saved)
    cache_dir = path.parent/"blendcache_scene"
    check({f.name for f in cache_dir.iterdir()} == {f"Fabric_{i:06d}_00.bphys" for i in range(1, 33)}, "manifest")
    for name, skip in [(kind+"_copy", None)] + ([("gap", 16)] if kind == "world" else []):
        if skip:
            copy_file(saved, branch(root, name))
        dest = root/name/cache_dir.name
        dest.mkdir()
        for i in range(1, 33):
            if i != skip:
                file = f"Fabric_{i:06d}_00.bphys"
                copy_file(cache_dir/file, dest/file)
    guard = files(root)
    scene = fx.reopen(saved, signature)
    mismatch = bt.plan_cache_invalidation(baseline=base["snapshot"], inspect_content=True)
    check(not mismatch["ok"] and mismatch["error"]["code"] == "BASELINE_MISMATCH", "cross-file baseline")
    restored = verify()
    replay = sample(scene)
    result = dict(before=before, inactive=inactive["blockers"], after=after,
                  samples=samples, restored=restored, replay=replay)
    if kind == "world":
        scene = fx.reopen(root/"gap"/saved.name, signature)
        result.update(gap=verify(), gap_replay=sample(scene))
    check(files(root) == guard, "replay changed files")
    return result


def run(root):
    baseline = fx.snapshot()
    original = root/"original.blend"
    initial = fx.store(original)
    scene = bpy.data.scenes.new("BT_Cache")
    bpy.context.window.scene = scene
    fx.build(scene)
    scene.rigidbody_world.point_cache.name = "Rigid"
    scene.objects["Sheet"].modifiers["Fabric"].point_cache.name = "Fabric"
    source = root/"source.blend"
    signature = fx.store(source)
    changes = mutations(scene)
    scene, _ = prepare(root, source, "duplicate", True)
    duplicate = impact()
    page = impact(limit=1)
    check(page["blockers"] == duplicate["blockers"] and page["truncated"]
          and "CACHE_PATH_COLLISION" in page["blockers"], "undetected alias")
    scene, path = prepare(root, source, "occupied")
    old = verify()["snapshot"]
    folder = path.parent/"blendcache_scene"
    folder.mkdir()
    occupied = folder/"Fabric_000016_00.bphys"
    with occupied.open("xb") as stream:
        stream.write(b"foreign")
    unrelated = folder/"Other_000016_00.bphys"
    with unrelated.open("xb") as stream:
        stream.write(b"other")
    backup = root/"sentinel.bin"
    copy_file(occupied, backup)
    guard = files(root)
    conflict = impact()
    difference = verify(old)
    check("CACHE_FILES_PRESENT" in conflict["blockers"] and "BAD_CACHE_HEADER" in conflict["blockers"]
          and "disk" in difference["changed"] and files(root) == guard, "occupied")
    check("UNBAKED_DISK_FILES_AT_RISK" in difference["risks"], "removal warning")
    # 独立复现宿主切文件时清理匹配文件。只恢复本次构造的占位样本。
    scene = fx.reopen(source, signature)
    removed = not occupied.exists()
    check(unrelated.read_bytes() == b"other" and not scene.objects["Sheet"].modifiers[0].point_cache.use_disk_cache,
          "unrelated file or wrong context")
    if removed:
        copy_file(backup, occupied)
    check(files(root) == guard, "sentinel recovery")
    world = bake_case(root, source, "world")
    cloth = bake_case(root, source, "cloth")
    check(digest(source) == signature and occupied.read_bytes() == b"foreign", "source modified")
    fx.reopen(original, initial)
    final = fx.snapshot()
    check(final == baseline, "factory restoration")
    return dict(before=baseline, after=final, restored=True, files=files(root), duplicate=duplicate,
                removed_on_open=removed,
                occupied=conflict, changed=difference["changed"], mutations=changes, world=world, cloth=cloth)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_physics as fx
    from blender_phase_one import check, destination, digest, success
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    fx.bpy, fx.bt, fx.check, fx.success, fx.digest = bpy, bt, check, success, digest
    data = run(root)
    data.update(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(data, stream, allow_nan=False)
