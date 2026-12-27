"""仅接收启动器本轮生成的已知样例。拒绝未通过逐文件检查的分支。"""

import json
import os
from pathlib import Path
import sys


def run(root):
    # 只读上一进程的可信清单与临时包。只在接收进程新建的目录回放。
    parent = root.parent.parent
    source = parent/"producer"/"result"
    report = json.loads((source/"receipt.json").read_bytes())
    manifest = report["good"]["manifest"]
    check(report["pid"] != os.getpid() and report["restored"]
          and manifest["build"] == bpy.app.build_hash.decode(), "producer or build")
    before = fx.snapshot()
    rejected = {}
    for name, path in (("damaged", source/"damaged"), ("wrong", source/"variant"),
                       ("swapped", parent/"swapped")):
        result = success(bt.cache_package(directory=str(path), manifest=manifest))
        check(not result["complete"], "unverified package")
        rejected[name] = result
    check(before == fx.snapshot(), "preflight changed host")
    repaired = parent/"fixed"
    check(success(bt.cache_package(directory=str(repaired), manifest=manifest))["complete"], "delivery")
    original = root/"original.blend"
    initial = fx.store(original)
    saved = runner.branch(root, "playback")
    runner.copy_file(repaired/"scene.blend", saved)
    directory = saved.parent/"blendcache_scene"
    directory.mkdir()
    for i in range(1, 33):
        file = f"Fabric_{i:06d}_00.bphys"
        runner.copy_file(repaired/directory.name/file, directory/file)
    guard = runner.files(saved.parent)
    check(success(bt.cache_package(directory=str(saved.parent), manifest=manifest))["complete"], "copy")
    scene = fx.reopen(saved, manifest["blend_sha256"])
    row, = success(bt.cloth())["items"]
    received = success(bt.cache_manifest(object_uid=row["object"]["uid"],
                                         modifier_uid=row["modifier"]["persistent_uid"]))
    check(received == manifest, "different binding")
    samples = runner.sample(scene)
    fx.reopen(original, initial)
    after = fx.snapshot()
    check(before == after and guard == runner.files(saved.parent), "restore")
    return dict(pid=os.getpid(), build=manifest["build"], before=before, after=after, restored=True,
                rejected=rejected, samples=samples, manifest=received, files=guard)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, success
    from blender_cache_package import setup
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    runner, fx = setup()
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(run(root), stream, allow_nan=False)
