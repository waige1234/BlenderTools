"""隔离工厂后台。等待测试启动器对本进程发出一次真实渲染中断。"""

import json
import os
from pathlib import Path
import sys


def probe(root, scene):
    _, _, sun, _, _, _ = fixture.setup(scene)
    scene.cycles.samples = 2048
    scene.render.resolution_x, scene.render.resolution_y = 400, 300
    scene.render.filepath = str(root/"original.png")
    baseline = fixture.snapshot(scene)
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(root/"target")))
    events = []

    def started(*args):
        events.append("pre")
        with (root/"started").open("x") as stream:
            stream.write(str(os.getpid()))

    def cancelled(*args):
        events.append("cancel")

    handlers = bpy.app.handlers
    handlers.render_pre.append(started)
    handlers.render_cancel.append(cancelled)
    try:
        reply = bt.render_still(plan=plan, timeout=180)
    finally:
        handlers.render_cancel.remove(cancelled)
        handlers.render_pre.remove(started)
    failure(reply, "CANCELLED")
    check(events == ["pre", "cancel"] and reply["error"]["details"]["started"] and
          reply["error"]["details"]["restored"], reply)
    check(fixture.snapshot(scene) == baseline and bpy.context.active_object == sun, "scene changed")
    check(set(root.iterdir()) == {root/"started"}, "unexpected partial output")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), events=events, error=reply["error"], restored=True)


if __name__ == "__main__":
    import bpy
    import bmesh
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_render as fixture
    import blender_materials as bm
    from blender_phase_one import check, destination, failure, success
    fixture.bpy = bm.bpy = bpy
    fixture.bmesh, fixture.bm = bmesh, bm
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Interrupt")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
