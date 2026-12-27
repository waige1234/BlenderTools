"""只在空工厂后台测试单帧渲染、分支隔离、冲突和自动恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def probe(root, scene):
    tree, outer, inner, file = fx.setup(scene, root)
    other = bpy.data.scenes.new("BT_Reference")
    other.compositing_node_group = tree
    occupied = root/"original"
    occupied.mkdir()
    scene.render.filepath = str(occupied/"main.png")
    file.directory = str(occupied)
    for name in ("main.png", "take_0007_Raw.png", "take_0007_Post.png"):
        with (occupied/name).open("xb") as stream:
            stream.write(b"original")
    events, cases = {}, {}

    def state():
        snapshot = fx.state(scene, root)
        for k in ("files", "images"):
            del snapshot[k]
        snapshot.update(fingerprints=[_tree(t) for t in (tree, outer, inner)],
                        workspace=bpy.context.workspace.name, camera=scene.camera.session_uid)
        return snapshot

    def args(name):
        return dict(scene_uid=scene.session_uid, output_dir=str(root/name))

    def plan(name):
        before = fx.state(scene, root)
        p = success(bt.plan_render_still(**args(name)))
        check(before == fx.state(scene, root) and p["ready"], p)
        return json.loads(json.dumps(p, allow_nan=False))

    def reject(name, reply, code):
        failure(reply, code)
        events[name] = reply["error"]

    def execute(p):
        return bt.render_still(plan=p, timeout=120)

    def render(name):
        before = state()
        p = plan(name)
        result = success(execute(p))
        check(state() == before and result["restored"] and result["directory"] == str(root/name), name)
        check({v.name for v in (root/name).iterdir()} == set(p["expected"]), "file set")
        check(other.compositing_node_group == tree and scene.compositing_node_group == tree, "shared root")
        cases[name] = dict(plan=p, result=result, files={n: fx.pixels(root/name/n) for n in p["expected"]})

    def control():
        for path in occupied.iterdir():
            check(path.read_bytes() == b"original", "original overwritten")

    scene.render.use_sequencer = True
    editor = scene.sequence_editor_create()
    check("CHECK_SEQUENCER" not in plan("empty_editor")["source_risks"], "empty sequencer")
    strip = editor.strips.new_effect(name="Test", type="COLOR", channel=1, frame_start=1, length=9)
    reject("sequencer", bt.plan_render_still(**args("test")), "UNSAFE_GRAPH")
    editor.strips.remove(strip)
    scene.sequence_editor_clear()
    scene.render.use_sequencer = False
    baseline = state()
    reject("occupied", bt.plan_render_still(**args("original")), "UNSAFE_OUTPUT")
    reject("file", bt.plan_render_still(**args("original/main.png")), "UNSAFE_OUTPUT")
    reject("noncurrent", bt.plan_render_still(scene_uid=other.session_uid, output_dir=str(root/"test")),
           "IDENTITY_MISMATCH")
    cam = scene.camera
    scene.camera = None
    reject("camera", bt.plan_render_still(**args("test")), "NO_RENDER_SOURCE")
    scene.camera = cam
    scene.render.use_border = True
    reject("border", bt.plan_render_still(**args("test")), "UNSUPPORTED_RENDER")
    scene.render.use_border = False
    p = plan("race")
    (root/"race").mkdir()
    reject("race", execute(p), "UNSAFE_OUTPUT")
    check(not any((root/"race").iterdir()), "occupied folder changed")
    p = plan("never")
    cam.data.ortho_scale = 5
    reject("stale", execute(p), "STALE_PLAN")
    cam.data.ortho_scale = 4
    reject("tampered", execute(dict(p, expected=[])), "STALE_PLAN")
    reject("batch", bt.batch([dict(tool="render_still", args=dict(plan=p))]), "WRITE_IN_BATCH")
    for name, hook, effect, code in (
            ("early", "_refresh", KeyboardInterrupt(), "CANCELLED"),
            ("cancelled", "_invoke", None, "CANCELLED"),
            ("exception", "_invoke", RuntimeError("test"), "RENDER_FAILED"),
            ("absent", "_invoke", None, "OUTPUT_MISMATCH")):
        owner = still.trees if hook == "_refresh" else still
        status = {"CANCELLED"} if name == "cancelled" else {"FINISHED"}
        with patch.object(owner, hook, side_effect=effect, return_value=status):
            reject(name, execute(p), code)
        check(events[name]["details"]["restored"] and state() == baseline and
              not events[name]["details"]["staging"], name)

    def disturb(host):
        scene.compositing_node_group.nodes["Save"].label = "external"
        return {"CANCELLED"}

    with patch.object(still, "_invoke", disturb):
        reject("conflict", execute(p), "RESTORE_CONFLICT")
    token = events["conflict"]["details"].pop("recovery")
    duplicate = scene.compositing_node_group
    check(duplicate != tree and duplicate.nodes["Save"].label == "external", "lost change")
    reject("blocked", bt.restore_still(token=token), "RESTORE_CONFLICT")
    duplicate.nodes["Save"].label = ""
    check(success(bt.restore_still(token=token))["restored"] and state() == baseline, "recovery")
    reject("used", bt.restore_still(token=token), "UNKNOWN_RECOVERY")

    # 与真正的宿主写入竞争。在本次独占目录里用空目录挡住主文件，已写出的旁路文件必须保留。
    def block_main(*unused):
        target = Path(scene.render.filepath)
        check(target.parent.parent == root and target.parent.name.startswith("bt-") and
              target.name == "main.png", "unexpected write")
        target.mkdir()

    handlers = bpy.app.handlers.render_pre
    handlers.append(block_main)
    try:
        reply = execute(plan("failure"))
    finally:
        handlers.remove(block_main)
    check(not reply["ok"] and reply["error"]["code"] in
          ("RENDER_FAILED", "UNSAFE_OUTPUT", "CANCELLED", "INVALID_RENDER"), reply)
    events["host_failure"] = reply["error"]
    detail = events["host_failure"]["details"]
    staging = Path(detail["staging"])
    check(detail["restored"] and detail["started"] and staging.parent == root and
          (staging/"main.png").is_dir() and not (root/"failure").exists() and state() == baseline, "host failure")
    control()

    # 真正渲染完成后推进测试时钟，证明超时不会再次调用操作符或交付本轮图像。
    clock = [0.]
    invoke = still._invoke

    def overrun(host):
        result = invoke(host)
        clock[0] = 121.
        return result

    timed = plan("timeout")
    with patch.object(core, "monotonic", lambda: clock[0]), patch.object(still, "_invoke", side_effect=overrun) as op:
        reject("timeout", execute(timed), "TIMEOUT")
        check(op.call_count == 1 and state() == baseline, "timeout")

    def late(*unused):
        (root/"late").mkdir()
        with (root/"late"/"foreign").open("xb") as stream:
            stream.write(b"external")

    hooks = bpy.app.handlers.render_post
    hooks.append(late)
    try:
        reject("late", execute(plan("late")), "UNSAFE_OUTPUT")
    finally:
        hooks.remove(late)
    check((root/"late"/"foreign").read_bytes() == b"external" and state() == baseline, "late conflict")
    check(not (root/"never").exists(), "unexpected output")
    render("before")
    nested = outer.nodes.new("CompositorNodeOutputFile")
    nested.name = "Nested"
    nested.directory = str(occupied)
    nested.format.media_type = "IMAGE"
    nested.format.file_format = "PNG"
    nested.format.color_mode, nested.format.color_depth = "RGB", "8"
    nested.file_output_items.new("RGBA", "Result")
    outer.links.new(outer.nodes["Inner"].outputs[0], nested.inputs[0])
    bpy.context.view_layer.update()
    render("nested")
    file.mute = True
    render("muted")
    file.mute = False
    scene.render.use_compositing = False
    render("disabled")
    scene.render.use_compositing = True
    outer.nodes.remove(nested)
    scene.compositing_node_group = None
    plain = plan("plain")
    plain_result = success(execute(plain))
    cases["plain"] = dict(plan=plain, result=plain_result, files={"main.png": fx.pixels(root/"plain"/"main.png")})
    check(not scene.compositing_node_group, "empty root changed")
    image = scene.render.image_settings
    image.color_depth, image.color_mode = "16", "RGBA"
    cases["rgba"] = dict(plan=plan("rgba"))
    cases["rgba"]["result"] = success(execute(cases["rgba"]["plan"]))
    cases["rgba"]["files"] = {"main.png": fx.pixels(root/"rgba"/"main.png")}
    image.color_depth, image.color_mode = "8", "RGB"
    scene.compositing_node_group = tree
    bpy.context.view_layer.update()
    render("after")
    control()
    check(baseline == state() and not still._pending, "leftover state")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                events=events, cases=cases, baseline=baseline, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _still as still, _core as core
    from BlenderTools._material_state import links, _tree
    from blender_phase_one import check, destination, digest, failure, success
    import blender_compositor as fx
    import blender_materials as bm
    fx.fx, fx.bpy, bm.bpy = bm, bpy, bpy
    fx.links, fx.digest, fx.check = links, digest, check
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Still")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
