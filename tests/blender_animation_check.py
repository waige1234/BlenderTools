"""隔离工厂后台核对动作槽、接收时钟、反向 NLA 窄峰和任务恢复。"""

import json
import os
from pathlib import Path
import sys


def snapshot():
    return dict(context=fx.snapshot(), animations=[
        (a.name, [(s.identifier, s.handle) for s in a.slots],
         [(bag.slot_handle, c.data_path, c.array_index, c.mute,
           [(list(k.co), list(k.handle_left), list(k.handle_right), k.interpolation) for k in c.keyframe_points])
          for layer in a.layers for st in layer.strips for bag in st.channelbags for c in bag.fcurves])
        for a in bpy.data.actions],
        bindings=[(o.name, ad.action.name if ad.action else None, ad.action_slot_handle, ad.use_nla,
                   [(s.action.name, s.action_slot_handle, s.frame_start, s.frame_end, s.scale, s.repeat,
                     s.use_reverse, s.mute, s.use_animated_time) for t in ad.nla_tracks for s in t.strips])
                  for o in bpy.context.scene.objects if (ad := o.animation_data)])


def channel(action, name, values):
    slot = action.slots.new(id_type="OBJECT", name=name)
    bag = action.layers[0].strips[0].channelbags.new(slot=slot)
    add_curve(bag, "location", 0, [(t, y, "LINEAR") for t, y in values], "CONSTANT")
    return slot, bag.fcurves[0]


def playback(scene, obj):
    values = []
    for frame in (15, 15.5, 16, 23, 23.5, 24):
        scene.frame_set(int(frame), subframe=frame-int(frame))
        sampled = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        values.append([frame, sampled.matrix_world.translation.x])
    scene.frame_set(1)
    return values


def tasks(report, active, curve):
    step = dict(tool="animation_check", args=dict(limit=1, sample_limit=1))
    passing = dict(tool="animation_check", args=dict(uid=active.session_uid))
    missing = dict(tool="animation_check", args=dict(uid=2**40))
    failure(bt.start_task(run_id="invalid", steps=[step, dict(tool="animation_check", args=dict(sample_step=0))]),
            "INVALID_ARGUMENT")
    failure(bt.task_status(run_id="invalid"), "UNKNOWN_TASK")
    report["batch"] = bt.batch([step, passing])
    for key, steps in (("quality", [step, passing]), ("missing", [step, missing, passing])):
        success(bt.start_task(run_id=key, steps=steps))
        for _ in steps:
            if success(bt.advance_task(run_id=key))["terminal"]:
                break
        report[key] = success(bt.task_result(run_id=key, recheck=True))
        if key == "quality":
            for label, value in (("drift", 6), ("returned", 4)):
                curve.keyframe_points[2].co.y = value
                curve.update()
                report[label] = success(bt.task_result(run_id=key, recheck=True))
                if label == "drift":
                    report["changed"] = success(bt.animation_check(**step["args"]))
        success(bt.release_task(run_id=key))


def exercise(report):
    scene = bpy.data.scenes.new("BT_Animation")
    bpy.context.window.scene = scene
    scene.frame_start, scene.frame_end = 1, 26
    scene.render.fps, scene.render.fps_base = 24, 1
    report["empty"] = success(bt.animation_check())
    a, b = [bpy.data.objects.new(name, None) for name in ("A_Active", "B_NLA")]
    for obj in (a, b):
        scene.collection.objects.link(obj)
    action = bpy.data.actions.new("Shared")
    action.layers.new(name="Motion").strips.new(type="KEYFRAME")
    first, _ = channel(action, "Active", [(1, 0), (5, 1)])
    second, curve = channel(action, "Peak", [(1, 0), (2, 0), (2.25, 4), (2.5, 0), (5, 0)])
    ad = a.animation_data_create()
    ad.action = action
    ad.action_slot = first
    report["good"] = success(bt.animation_check())
    ad2 = b.animation_data_create()
    track = ad2.nla_tracks.new()
    st = track.strips.new("Cycle", 10, action)
    st.action_slot = second
    st.extrapolation = "NOTHING"
    st.action_frame_end, st.action_frame_start = 5, 1
    st.frame_start, st.frame_end = 10, 14
    st.scale, st.repeat, st.use_reverse = 2, 2, True
    bpy.context.view_layer.update()
    report["playback"] = playback(scene, b)
    report["before_checks"] = snapshot()
    report["reference"] = success(bt.nla_time(uid=b.session_uid, track_index=0, strip_index=0,
                                             frames=[10, 15.5, 18, 23.5, 26], action_frame=2.25))
    report["bindings"] = success(bt.action_bindings(action_uid=action.session_uid))
    report["curves"] = success(bt.fcurves(action_uid=action.session_uid, slot_handle=second.handle))
    report["clip"] = success(bt.plan_animation_export(object_uid=b.session_uid, format="FBX"))
    report["formats"] = {fmt: success(bt.animation_check(format=fmt)) for fmt in ("FBX", "GLTF", "GLB", "USD")}
    report["pages"] = [success(bt.animation_check(limit=1, offset=i)) for i in range(3)]
    for key, args in (
        ("strict", dict(rules=dict(max_multi_slot_actions=0, max_strips=0, max_scaled=0,
                                   max_repeated=0, max_reverse=0, max_receiver_collisions=0))),
        ("half", dict(sample_step=.5, rules=dict(max_receiver_collisions=0))),
        ("fast", dict(sample_step=.5, receiver_fps=48, rules=dict(max_receiver_collisions=0, max_receiver_off_grid=0))),
        ("fractional", dict(receiver_fps=30, receiver_fps_base=1.001, rules=dict(max_receiver_off_grid=0))),
        ("budget", dict(sample_step=2, rules=dict(min_sample_hz=24, max_samples=12))),
        ("usd", dict(format="USD", sample_step=2)),
        ("axes", dict(format="GLB", axis_forward="X", axis_up="Z")),
    ):
        report[key] = success(bt.animation_check(**args))
    check(snapshot() == report["before_checks"], "mutation")
    tasks(report, a, curve)
    report["after_checks"] = snapshot()
    check(snapshot() == report["before_checks"], "key restore")
    report["restored_playback"] = playback(scene, b)
    st.mute = True
    report["muted"] = success(bt.animation_check(rules=dict(max_disabled=0)))
    st.mute = False
    st.use_animated_time = True
    report["animated"] = success(bt.animation_check())
    st.use_animated_time = False
    scene.render.frame_map_new = 200
    report["remap"] = success(bt.animation_check())
    scene.render.frame_map_new = scene.render.frame_map_old
    ad.action_slot = None
    report["unassigned"] = success(bt.animation_check(uid=a.session_uid))
    ad.action_slot = second
    report["shared"] = success(bt.animation_check(rules=dict(max_shared_slots=0)))
    ad.action_slot = first
    bag = action.layers[0].strips[0].channelbags[0]
    bad = bag.fcurves.new("missing_channel", index=0)
    bad.mute = True
    report["broken"] = success(bt.animation_check(uid=a.session_uid, rules=dict(max_muted_curves=0)))
    mesh = bpy.data.meshes.new("SharedData")
    mesh.from_pydata([(0, 0, 0)], [], [])
    for name in ("C_Data", "D_Instance"):
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
    mesh["amount"] = 1.
    check(mesh.keyframe_insert(data_path='["amount"]', frame=1), "data key")
    obj.shape_key_add(name="Basis")
    key = obj.shape_key_add(name="Smile")
    check(key.keyframe_insert(data_path="value", frame=1), "shape key")
    for owner in ("DATA", "SHAPE_KEYS"):
        report[owner] = success(bt.animation_check(owner=owner))


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _tasks
    from blender_animation import add_curve
    from blender_phase_one import check, failure, success, destination
    from blender_cache_package import setup
    _, fx = setup()
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    path = root/"original.blend"
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                  original=fx.store(path))
    fx.reopen(path, report["original"])
    report["before"] = snapshot()
    exercise(report)
    check(not _tasks._records and _tasks._active is None and not bpy.app.timers.is_registered(_tasks._tick)
          and _tasks._before_load not in bpy.app.handlers.load_pre, "task leak")
    fx.reopen(path, report["original"])
    report["after"] = snapshot()
    check(report["before"] == report["after"], "factory restoration")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False)
