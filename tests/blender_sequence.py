"""独立短序列。用共享合成树检验标记、分支文件、缺帧和中断保护。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def files(folder):
    return {p.relative_to(folder).as_posix(): [p.stat().st_ino, p.stat().st_mtime_ns, digest(p)]
            for p in folder.rglob("*") if p.is_file()}


def relocate(root, old, new):
    check(old.resolve().is_relative_to(root) and new.resolve().is_relative_to(root)
          and not new.exists() and not old.is_symlink(), "move scope")
    old.rename(new)


def probe(root, scene):
    tree, outer, inner, node = fx.setup(scene, root)
    other = bpy.data.scenes.new("BT_Reference")
    other.compositing_node_group = tree
    first = scene.camera
    second = first.copy()
    second.name = "Right"
    scene.collection.objects.link(second)
    second.location.x = 3
    for n, fr, cam in (("start", 3, first), ("pan", 5, second), ("back", 7, first)):
        scene.timeline_markers.new(n, frame=fr).camera = cam
    scene.frame_set(9)
    scene.camera = second
    scene.render.filepath = str(root/"original.png")
    bpy.context.view_layer.update()
    frames = [2, 4, 5, 7]
    events, records = {}, {}
    calls = []

    def state():
        context = fx.state(scene, root)
        del context["files"], context["images"]
        return dict(context, camera=scene.camera.session_uid, groups=[_tree(t) for t in (tree, outer, inner)],
                    filepath=scene.render.filepath, workspace=bpy.context.workspace.name,
                    layout=sorted((m.frame, m.name, m.camera.name) for m in scene.timeline_markers if m.camera))

    def args(folder, **opts):
        return dict(dict(scene_uid=scene.session_uid, frames=frames, output_dir=str(folder)), **opts)

    def plan(folder, **opts):
        before, paths = state(), files(root)
        p = success(bt.plan_render_sequence(**args(folder, **opts)))
        check(before == state() and files(root) == paths, "preflight changed state")
        return json.loads(json.dumps(p, allow_nan=False))

    def reject(name, reply, code):
        failure(reply, code)
        events[name] = reply["error"]

    def execute(p):
        calls.clear()
        return bt.render_sequence(plan=p, timeout=120)

    def run(name, p, expected):
        reply = success(execute(p))
        check(reply["rendered"] == expected and [row[0] for row in calls] == expected and
              reply["restored"] and state() == base, name)
        records[name] = dict(plan=p, reply=reply, calls=list(calls))
        return reply["resume"]

    def capture(*unused):
        check(scene.compositing_node_group != tree and other.compositing_node_group == tree,
              "root not isolated")
        calls.append([scene.frame_current, scene.camera.name])

    for name in ("frames", "occupied", "fault", "late"):
        (root/name).mkdir()
    output = root/"frames"
    base = state()
    reject("duplicate", bt.plan_render_sequence(**args(output, names=["a", "A", "b", "c"])), "DUPLICATE_OUTPUT")
    reject("repeated", bt.plan_render_sequence(**args(output, frames=[2, 2])), "INVALID_ARGUMENT")
    amb = scene.timeline_markers.new("conflict", frame=5)
    amb.camera = first
    reject("ambiguous", bt.plan_render_sequence(**args(output)), "AMBIGUOUS_CAMERA")
    scene.timeline_markers.remove(amb)
    scene.camera = second
    check(state() == base, "marker fixture")
    p = plan(output)
    check(p["ready"] and p["missing"] == frames, p)
    reject("tamper", execute(dict(p, missing=[])), "STALE_PLAN")
    scene.timeline_markers["pan"].frame = 6
    reject("stale", execute(p), "STALE_PLAN")
    scene.timeline_markers["pan"].frame = 5
    scene.camera = second
    check(state() == base, "marker restored")
    occupied = root/"occupied"
    (occupied/"frame_000007").mkdir()
    with (occupied/"frame_000007"/"foreign").open("xb") as stream:
        stream.write(b"existing")
    blocked = plan(occupied)
    check(blocked["blockers"] == ["OCCUPIED"], blocked)
    reject("occupied", execute(blocked), "RENDER_BLOCKED")
    check(len(list(occupied.iterdir())) == 1, "early output")

    def resize(s, *unused):
        if s == scene:
            scene.render.resolution_percentage = 50 if scene.frame_current == 7 else 100

    handlers = bpy.app.handlers
    handlers.render_pre.append(capture)
    try:
        check(state() == base and p["original"]["camera"]["uid"] == base["camera"], "preflight baseline")
        handlers.frame_change_post.append(resize)
        try:
            reject("dynamic", execute(p), "FRAME_MISMATCH")
        finally:
            handlers.frame_change_post.remove(resize)
        check(not calls and not any(output.iterdir()) and state() == base, "late preflight")
        proof = run("first", p, frames)
        original = files(output)
        check(len(original) == 12, "main and two branches")
        run("skip", plan(output, resume=proof), [])
        check(files(output) == original, "complete frame changed")
        scene.camera.data.ortho_scale = 5
        reject("source", bt.plan_render_sequence(**args(output, resume=proof)), "SOURCE_CHANGED")
        scene.camera.data.ortho_scale = 4

        partial = output/"frame_000004"/"branch_001_0004_Post.png"
        saved = root/"saved.png"
        relocate(root, partial, saved)
        damaged = plan(output, resume=proof)
        check(damaged["blockers"] == ["PARTIAL"], damaged)
        reject("partial", execute(damaged), "RENDER_BLOCKED")
        check(not partial.exists(), "unrequested branch repair")
        with partial.open("xb") as stream:
            stream.write(b"damaged")
        damaged = plan(output, resume=proof)
        check(damaged["blockers"] == ["CHANGED"], damaged)
        reject("damaged", execute(damaged), "RENDER_BLOCKED")
        check(partial.read_bytes() == b"damaged", "external bytes changed")
        relocate(root, partial, root/"damaged.bin")
        relocate(root, saved, partial)
        missing = output/"frame_000005"
        relocate(root, missing, root/"held")
        gap = plan(output, resume=proof)
        check(gap["missing"] == [5] and gap["complete"] == [2, 4, 7], "gap")
        def change_prior(s, *unused):
            if s == scene and scene.frame_current == 7:
                relocate(root, partial, saved)

        handlers.frame_change_post.append(change_prior)
        try:
            reject("during", execute(gap), "OUTPUT_CHANGED")
        finally:
            handlers.frame_change_post.remove(change_prior)
        check(not calls and saved.exists() and not missing.exists() and state() == base, "prior changed")
        relocate(root, saved, partial)
        prior = files(output)
        check(all(v[2] == original[k][2] for k, v in prior.items()), "prior contents")
        run("repair", plan(output, resume=proof), [5])
        after = files(output)
        check(all(after[k] == v for k, v in prior.items()), "existing records changed")

        def late(*unused):
            target = root/"late"/"frame_000004"
            if scene.frame_current == 2:
                target.mkdir()
                with (target/"foreign").open("xb") as stream:
                    stream.write(b"late")

        handlers.render_post.append(late)
        try:
            reject("late", execute(plan(root/"late")), "UNSAFE_OUTPUT")
        finally:
            handlers.render_post.remove(late)
        check([c[0] for c in calls] == [2] and state() == base, "late occupancy")

        fault = root/"fault"
        invoke = still._invoke

        def interrupt(host):
            if scene.frame_current == 4:
                raise KeyboardInterrupt()
            return invoke(host)

        with patch.object(still, "_invoke", interrupt):
            reject("interrupt", execute(plan(fault)), "CANCELLED")
        recovery = events["interrupt"]["details"]
        check(recovery["rendered"] == [2] and recovery["frame"] == 4 and state() == base, recovery)
        restart = plan(fault, resume=recovery["resume"])

        def disturb(host):
            scene.compositing_node_group.nodes["Save"].label = "external"
            return {"CANCELLED"}

        with patch.object(still, "_invoke", disturb):
            reject("conflict", execute(restart), "RESTORE_CONFLICT")
        token = events["conflict"]["details"].pop("recovery")
        reject("blocked", bt.restore_sequence(token=token), "RESTORE_CONFLICT")
        duplicate = scene.compositing_node_group
        check(duplicate != tree and duplicate.nodes["Save"].label == "external" and
              scene.frame_current == 4, "conflict overwritten")
        duplicate.nodes["Save"].label = ""
        success(bt.restore_sequence(token=token))
        reject("used", bt.restore_sequence(token=token), "UNKNOWN_RECOVERY")
        check(state() == base, "manual recovery")
        run("restart", plan(fault, resume=recovery["resume"]), [4, 5, 7])
    finally:
        handlers.render_pre.remove(capture)
    check(state() == base and not seq._pending and not still._pending, "pending or baseline")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                baseline=base, events=events, records=records, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _sequence as seq, _still as still
    from BlenderTools._material_state import links, _tree
    from blender_phase_one import check, destination, digest, failure, success
    import blender_compositor as fx
    import blender_materials as bm
    fx.fx, fx.bpy, bm.bpy = bm, bpy, bpy
    fx.links, fx.digest, fx.check = links, digest, check
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Sequence")
    bpy.context.window.scene = scene
    try:
        receipt = probe(root, scene)
    finally:
        bpy.context.window.scene = original
    check(bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
