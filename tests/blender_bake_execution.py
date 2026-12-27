"""工厂后台验证真实副本烘焙、变更冲突、部分保存和部分交付。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def fingerprint(path):
    stat = path.stat()
    return [stat.st_ino, stat.st_mtime_ns, digest(path)]


def probe(scene, root):
    obj, peer, image = fx.setup(scene)
    node = obj.material_slots[1].material.node_tree.nodes["Target"]
    shader = next(n for n in obj.material_slots[0].material.node_tree.nodes if n.type == "EMISSION")
    events, results, calls = {}, {}, []

    def snapshot():
        return fx.snapshot(scene, obj, peer, image)

    base = snapshot()

    def plan(*names, layer="Atlas", **kwargs):
        before = snapshot()
        data = success(bt.plan_bake_execution(object_uid=obj.session_uid, output_dir=str(root), uv_layer=layer,
                                              filenames=list(names), timeout=60, **kwargs))
        check(snapshot() == before, "preflight changed scene")
        return json.loads(json.dumps(data, allow_nan=False))

    def reject(name, reply, code):
        failure(reply, code)
        events[name] = reply["error"]
        return reply["error"].get("details", {})

    invoke = run._invoke

    def observe(host, options, interactive):
        active = bpy.context.active_object
        targets = [s.material.node_tree.nodes.active.image for s in active.material_slots]
        check(not interactive and active != obj and active.data != obj.data and active.data.users == 1
              and all(s.material != t.material for s, t in zip(obj.material_slots, active.material_slots))
              and all(i not in [s.material.node_tree.nodes.active.image for s in obj.material_slots] for i in targets)
              and list(bpy.context.selected_objects) == [active], "isolation")
        calls.append(dict(object=active.session_uid, mesh=active.data.session_uid, uv=options["uv_layer"],
                          images=[i.session_uid for i in targets]))
        return invoke(host, options, interactive)

    def bake(data, callback=observe):
        with patch.object(run, "_invoke", callback):
            return bt.bake(plan=data, timeout=60)

    initial = plan("atlas.png")
    check(initial["ready"], initial)
    reject("tamper", bake(dict(initial, guard="changed")), "STALE_PLAN")
    image.pixels[0] = 1
    reject("pixels", bake(initial), "STALE_PLAN")
    image.pixels[0] = 0
    shader.inputs["Strength"].default_value = 2
    reject("material", bake(initial), "STALE_PLAN")
    shader.inputs["Strength"].default_value = 1
    uv = obj.data.uv_layers["Atlas"].uv
    uv[0].vector = (.125, 0)
    reject("uv", bake(initial), "STALE_PLAN")
    uv[0].vector = (0, 0)
    reject("window", bake(plan("window.png", interactive=True)), "BAKE_BLOCKED")
    check(not calls and not list(root.iterdir()) and snapshot() == base, "late write")
    results["atlas"] = success(bake(initial))
    original = fingerprint(root/"atlas.png")
    reject("again", bake(initial), "STALE_PLAN")
    reject("occupied", bake(plan("atlas.png")), "BAKE_BLOCKED")
    check(fingerprint(root/"atlas.png") == original and len(calls) == 1, "overwrite")
    results["swap"] = success(bake(plan("swap.png", layer="Swap")))
    check(snapshot() == base, "restored")

    def change(host, options, interactive):
        status = observe(host, options, interactive)
        shader.inputs["Strength"].default_value = 2
        return status

    conflict = reject("during", bake(plan("conflict.png"), change), "RESTORE_CONFLICT")
    token = conflict.pop("recovery")
    reject("still_changed", bt.restore_bake(token=token), "RESTORE_CONFLICT")
    check(shader.inputs["Strength"].default_value == 2 and bpy.context.active_object != obj
          and not (root/"conflict.png").exists(), "lost edit")
    shader.inputs["Strength"].default_value = 1
    results["recover"] = success(bt.restore_bake(token=token))
    reject("consumed", bt.restore_bake(token=token), "UNKNOWN_RECOVERY")
    check(snapshot() == base, "conflict recovery")

    # 外部图已载入。只替换本样例创建的路径，保持缓存，检验字节变化。
    source = root/"source.png"
    with source.open("xb") as stream:
        stream.write(png((20, 70, 180)))
    loaded = bpy.data.images.load(str(source), check_existing=False)
    try:
        node.image = loaded
        check(loaded.pixels[2] > 0, "load")
        cached = plan("one.png", "two.png")
        check(cached["ready"], cached["blockers"])
        source.rename(root/"held.png")
        with source.open("xb") as stream:
            stream.write(png((180, 70, 20)))
        reject("disk", bake(cached), "STALE_PLAN")
        check(len(calls) == 3 and loaded.has_data, "unexpected retry")
    finally:
        node.image = image
        check(not loaded.users, "loaded references")
        bpy.data.images.remove(loaded)

    second = bpy.data.images.new("Separate", 32, 16, alpha=False)
    try:
        node.image = second
        split = snapshot()
        reject("duplicate", bake(plan("Left.png", "left.png")), "BAKE_BLOCKED")
        save = delivery._save

        def fail_save(target, path, owner):
            if path.name == "failed.png":
                raise OSError("injected")
            save(target, path, owner)

        with patch.object(delivery, "_save", fail_save):
            failed = reject("save", bake(plan("kept.png", "failed.png")), "BAKE_FAILED")
        check(snapshot() == split and failed["restored"] and not failed["delivered"]
              and [f.name for f in Path(failed["staging"]).iterdir()] == ["kept.png"], "partial save")

        move = delivery._move

        def occupy(src, dst):
            if dst.name == "right.png":
                with dst.open("xb") as stream:
                    stream.write(b"external")
            move(src, dst)

        with patch.object(delivery, "_move", occupy):
            partial = reject("partial", bake(plan("left.png", "right.png")), "DELIVERY_FAILED")
        check(snapshot() == split and partial["restored"] and partial["delivered"] == ["left.png"]
              and partial["remaining"] == ["right.png"], partial)
        left = fingerprint(root/"left.png")
        token = partial.pop("resume")
        reject("late", bt.resume_bake(token=token), "OUTPUT_OCCUPIED")
        check((root/"right.png").read_bytes() == b"external", "overwritten")
        (root/"right.png").rename(root/"foreign.bin")
        image.pixels[0] = 1
        reject("resume_changed", bt.resume_bake(token=token), "SOURCE_CHANGED")
        image.pixels[0] = 0
        pending = Path(partial["staging"])/"right.png"
        pending.rename(root/"pending.png")
        with pending.open("xb") as stream:
            stream.write(b"damaged")
        reject("damaged", bt.resume_bake(token=token), "INVALID_RENDER")
        pending.rename(root/"damaged.bin")
        (root/"pending.png").rename(pending)
        with patch.object(run, "_invoke", side_effect=AssertionError("repeated bake")):
            results["resumed"] = success(bt.resume_bake(token=token))
        check(left == fingerprint(root/"left.png") and not pending.parent.exists(), "first changed")
        reject("published", bt.resume_bake(token=token), "UNKNOWN_RECOVERY")
        check(snapshot() == split, "split restoration")
    finally:
        node.image = image
        check(second.users == 0, "extra user")
        bpy.data.images.remove(second)
    check(snapshot() == base and not (run._running or run._conflicts or run._pending), "final recovery")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                events=events, results=results, calls=calls, base=base, first=left, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_bake as fx
    from blender_phase_one import check, destination, digest, failure, success
    from BlenderTools._material_state import _tree
    from BlenderTools import _bake_execute as run, _bake_delivery as delivery
    from tools.run_image_exchange_test import png
    fx.bpy, fx._tree = bpy, _tree
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("BT_BakeExecution")
    bpy.context.window.scene = scene
    try:
        report = probe(scene, root)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
