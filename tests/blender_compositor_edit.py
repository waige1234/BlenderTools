"""独立工厂后台。双场景共享合成树，逐次写到本次空目录。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def capture(scene, folder):
    outputs = success(bt.compositor_outputs(include_paths=True, check_files=True))
    check(not outputs["collisions"] and not outputs["unresolved"] and
          Path(outputs["render"]["still"]["path"]) == folder/"main.png", "main")
    files = {folder/"main.png"}
    for item in outputs["items"]:
        if item["kind"] == "OUTPUT_FILE":
            check(Path(item["directory"]) == folder and item["destination"]["path"], item)
            if item["candidate"]:
                files.add(Path(item["destination"]["path"]))
    check(not any(folder.iterdir()) and all(p.parent == folder for p in files), "output scope")
    check(bpy.context.scene == scene and bpy.ops.render.render.poll() and
          bpy.ops.render.render(write_still=True) == {"FINISHED"}, folder)
    check(set(folder.iterdir()) == files, "unexpected output")
    return dict(outputs=outputs, files={p.name: fx.pixels(p) for p in sorted(files)})


def probe(root, scene):
    tree, outer, inner, file = fx.setup(scene, root)
    alt = bpy.data.scenes.new("BT_Reference")
    alt.compositing_node_group = tree
    render = scene.render
    folder = root/"before"
    folder.mkdir()
    render.filepath, file.directory = str(folder/"main.png"), str(folder)
    original = render.filepath, file.directory, file.file_name
    rows = dict(before=capture(scene, folder))
    events = {}

    def state():
        snapshot = fx.state(scene, root)
        for key in ("files", "images", "dirty"):
            snapshot.pop(key)
        return dict(snapshot, fingerprints=[_tree(g) for g in (tree, outer, inner)])

    baseline = state()

    def reject(name, reply, code):
        failure(reply, code)
        events[name] = reply["error"]
        if code == "RESTORE_CONFLICT":
            check(not events[name]["details"]["recovery_started"], reply)

    def args(name="scratch", **changes):
        values = dict(scene_uid=scene.session_uid, tree_uid=tree.session_uid, path=["A", "Inner"],
                      node="Result", identifier="Socket_0", replacement=dict(node="Source", identifier="Socket_1"),
                      output_dir=str(root/name))
        return dict(values, **changes)

    def plan(name="scratch", **changes):
        before = fx.state(scene, root)
        reply = success(bt.plan_compositor_edit(**args(name, **changes)))
        check(fx.state(scene, root) == before and reply["scene_users"] == 2, "plan mutated scene")
        return json.loads(json.dumps(reply))

    def restore(token):
        reply = success(bt.restore_model(token=token))
        check(reply["restored"] and state() == baseline, "baseline mismatch")
        return reply["baseline"]

    scratch = root/"scratch"
    for name, code, updates in (
        ("wrong_tree", "IDENTITY_MISMATCH", dict(tree_uid=outer.session_uid)),
        ("inactive", "IDENTITY_MISMATCH", dict(scene_uid=alt.session_uid)),
        ("path", "NOT_FOUND", dict(path=["Inner"])),
        ("occupied", "UNSAFE_OUTPUT", dict(output_dir=str(folder))),
        ("primary", "UNSAFE_SOCKET", dict(path=[], replacement=None)),
        ("cycle", "LINK_CYCLE", dict(node="Flip", identifier="Color",
                                     replacement=dict(node="Flip", identifier="Color"))),
        ("empty", "NOT_LINKED", dict(path=[], node="Save", identifier="Item_3", replacement=None))):
        reject(name, bt.plan_compositor_edit(**args(**updates)), code)
    render.use_multiview = True
    reject("multiview", bt.plan_compositor_edit(**args()), "UNSAFE_OUTPUT")
    render.use_multiview = False
    reject("noop", bt.model(plan=plan(replacement=dict(node="Flip", identifier="Color"))), "NO_CHANGE")
    ready = plan()
    inner.nodes["Flip"].inputs["Fac"].default_value = .5
    reject("stale", bt.model(plan=ready), "STALE_PLAN")
    inner.nodes["Flip"].inputs["Fac"].default_value = 1
    scratch.mkdir()
    reject("race", bt.model(plan=ready), "UNSAFE_OUTPUT")
    scratch.rmdir()
    check(success(bt.model(plan=ready))["restored"] and not scratch.exists() and state() == baseline, "preview")
    for name, hook in (("cancel_stage", "links"), ("cancel", "_refresh")):
        with patch.object(edit, hook, side_effect=KeyboardInterrupt()):
            reject(name, bt.model(plan=ready, keep=True), "CANCELLED")
        check(events[name]["details"]["restored"] and not scratch.exists() and state() == baseline, name)

    def disturb():
        scene.compositing_node_group.nodes["Save"].file_name = "external_"

    with patch.object(edit, "_refresh", disturb):
        reject("during", bt.model(plan=ready), "RESTORE_CONFLICT")
    token = events["during"]["details"].pop("recovery")
    duplicate = scene.compositing_node_group
    check(duplicate.nodes["Save"].file_name == "external_", "external change lost")
    duplicate.nodes["Save"].file_name = ready["output"]["branches"][0]["prefix"]
    restore(token)

    real_restore = edit.restore

    def late(record):
        disturb()
        return real_restore(record)

    with patch.object(edit, "restore", late):
        reject("late", bt.model(plan=ready), "RESTORE_CONFLICT")
    scene.compositing_node_group.nodes["Save"].file_name = ready["output"]["branches"][0]["prefix"]
    restore(events["late"]["details"].pop("recovery"))

    token = success(bt.model(plan=ready, keep=True))["recovery"]
    copy = scene.compositing_node_group
    child = copy.nodes["A"].node_tree.nodes["Inner"].node_tree
    for name, owner, key, new in (
            ("source", inner.nodes["Flip"].inputs["Fac"], "default_value", .25),
            ("copy", child.nodes["Flip"].inputs["Fac"], "default_value", .75),
            ("user", alt, "compositing_node_group", copy),
            ("main_path", render, "filepath", str(root/"other.png")),
            ("file_path", copy.nodes["Save"], "directory", str(root/"other"))):
        old = getattr(owner, key)
        setattr(owner, key, new)
        reject(name, bt.restore_model(token=token), "RESTORE_CONFLICT")
        check(getattr(owner, key) == new and scene.compositing_node_group == copy, name)
        setattr(owner, key, old)
    target = child.nodes["Result"].inputs[0]
    child.links.new(child.nodes["Flip"].outputs[0], target)
    reject("link", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(target.links[0].from_node.name == "Flip", "link overwritten")
    child.links.new(child.nodes["Source"].outputs[0], target)
    moved = root/"reservation"
    check(not moved.exists() and scratch.parent == root and not any(scratch.iterdir()), "path swap scope")
    scratch.rename(moved)
    scratch.mkdir()
    reject("directory", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(scratch.exists() and not any(scratch.iterdir()), "directory removed")
    scratch.rmdir()
    moved.rename(scratch)
    extra = scratch/"unplanned.txt"
    with extra.open("x") as stream:
        stream.write("external")
    reject("foreign_file", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(extra.read_bytes() == b"external", "file lost")
    extra.unlink()
    restore(token)
    reject("used", bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    check(not scratch.exists(), "scratch")

    # 同一文件输出组经两个非目标实例出现，逐实例分配不同前缀。仅检查，不渲染。
    nested = outer.nodes.new("CompositorNodeOutputFile")
    nested.format.media_type = "IMAGE"
    nested.format.file_format = "PNG"
    nested.file_output_items.new("RGBA", "Nested")
    nested.directory = str(folder)
    outer.links.new(outer.nodes["Inner"].outputs[0], nested.inputs[0])
    multi = plan(path=[], replacement=dict(node="B", identifier="Socket_0"))
    preview = success(bt.model(plan=multi))
    check(preview["restored"] and len(preview["copies"]) == 3 and len(multi["output"]["branches"]) == 3
          and nested.directory == str(folder) and not scratch.exists(), "nested output")
    outer.nodes.remove(nested)
    check(state() == baseline, "nested restore")

    file_target = dict(path=[], node="Save", identifier="Item_2")
    for name, changes in (("main", {}), ("post", dict(path=["B", "Inner"])),
                          ("switch", dict(path=[], replacement=dict(node="B", identifier="Socket_0"))),
                          ("replace", dict(file_target, replacement=dict(node="Blue", identifier="Image"))),
                          ("disconnect", dict(file_target, replacement=None))):
        p = plan(name, **changes)
        applied = success(bt.model(plan=p, keep=True))
        token = applied.pop("recovery")
        duplicate = scene.compositing_node_group
        check(alt.compositing_node_group == tree and tree.users == 1 and duplicate != tree and
              duplicate.session_uid == applied["copies"][0] and file.directory == original[1] and
              file.file_name == original[2] and tree.nodes["Result"].inputs[0].links[0].from_node.name == "A",
              "shared root changed")
        for branch in ("A", "B"):
            changed = p["args"]["path"] == [branch, "Inner"]
            outside = duplicate.nodes[branch].node_tree
            inside = outside.nodes["Inner"].node_tree
            check((outside != outer) == changed and (inside != inner) == changed, "path isolation")
        row = capture(scene, root/name)
        rows[name] = dict(row, plan=p, applied=applied, baseline=restore(token))
        check(all(digest(root/name/k) == v["sha256"] for k, v in row["files"].items()), "file changed")

    # 恢复后另用空目录重渲，避免覆盖首轮静帧。
    dest = root/"after"
    dest.mkdir()
    render.filepath, file.directory = str(dest/"main.png"), str(dest)
    rows["after"] = capture(scene, dest)
    render.filepath, file.directory, file.file_name = original
    check(state() == baseline and not _changes._pending, "leftover state")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                cases=rows, baseline=baseline, events=events, nested=multi, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, success
    import BlenderTools as bt
    from BlenderTools import _compositor_edit as edit, _changes
    from BlenderTools._material_state import links, _tree
    import blender_compositor as fx
    import blender_materials
    fx.fx = blender_materials
    fx.bpy = blender_materials.bpy = bpy
    fx.check, fx.digest, fx.links = check, digest, links
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_CompositorEdit")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
