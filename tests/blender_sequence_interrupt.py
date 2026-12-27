"""工厂后台序列中断与独立进程补渲。只在测试启动器的 stop / resume 目录中运行。"""

import json
import os
from pathlib import Path
import sys


def probe(root, scene):
    stage = root.parent.name
    check(stage in ("stop", "resume"), "unknown stage")
    first = root.parent.parent/"stop"/"result"
    output = first/"frames"
    first_file = output/"frame_000001"/"main.png"
    check(first.resolve() == first and output.resolve() == output, "unexpected path")
    a, b, _, _, _, _ = fixture.setup(scene)
    scene.render.resolution_x, scene.render.resolution_y = 240, 160
    scene.render.filepath = "//sequence_source.png"
    for frame, camera, samples in ((1, a, 4), (2, b, 1536), (3, a, 4)):
        scene.timeline_markers.new("Camera"+str(frame), frame=frame).camera = camera
        scene.cycles.samples = samples
        check(scene.cycles.keyframe_insert("samples", frame=frame), "sampling key")
    scene.frame_set(1)
    baseline = fixture.snapshot(scene)
    resume = None
    if stage == "stop":
        output.mkdir()
    else:
        prior = json.loads((first/"receipt.json").read_bytes())
        resume = prior["resume"]
        check(prior["stopped"] and prior["first"] == fingerprint(first_file), "lost first frame")
    args = dict(scene_uid=scene.session_uid, output_dir=str(output), frames=[1, 2, 3],
                source_id="bt-sequence-interrupt-v1", resume=resume)
    plan = success(bt.plan_render_sequence(**args))
    check(plan["ready"] and plan["complete"] == ([] if stage == "stop" else [1]), plan)
    events = []

    def started(*args):
        events.append(["pre", scene.frame_current, scene.camera.name])
        if stage == "stop" and scene.frame_current == 2:
            with (root/"started").open("x") as stream:
                stream.write(str(os.getpid()))

    def cancelled(*args):
        events.append(["cancel", scene.frame_current, scene.camera.name])

    handlers = bpy.app.handlers
    handlers.render_pre.append(started)
    handlers.render_cancel.append(cancelled)
    try:
        reply = bt.render_sequence(plan=plan, timeout=240)
    finally:
        handlers.render_cancel.remove(cancelled)
        handlers.render_pre.remove(started)
    check(fixture.snapshot(scene) == baseline, "scene restoration")
    if stage == "stop":
        failure(reply, "CANCELLED")
        detail = reply["error"]["details"]
        check(detail["frame"] == 2 and detail["rendered"] == [1] and detail["restored"]
              and detail["cause"]["started"] and detail["cause"]["staging"] is None, reply)
        check([p.name for p in output.iterdir()] == ["frame_000001"], "partial output")
    else:
        detail = success(reply)
        check(detail["rendered"] == [2, 3] and detail["skipped"] == [1] and detail["restored"] and
              prior["first"] == fingerprint(first_file), "completed frame rewritten")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), events=events, stopped=stage == "stop",
                first=fingerprint(first_file), resume=detail["resume"], restored=True, result=reply)


def fingerprint(path):
    stat = path.stat()
    return [stat.st_ino, stat.st_mtime_ns, digest(path)]


if __name__ == "__main__":
    import bpy
    import bmesh
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    import blender_render as fixture
    import blender_materials as bm
    from blender_phase_one import check, destination, digest, failure, success
    fixture.bpy = bm.bpy = bpy
    fixture.bmesh, fixture.bm = bmesh, bm
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("BT_SequenceInterrupt")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
