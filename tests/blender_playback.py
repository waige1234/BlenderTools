"""仅由 run_playback_test 在专用工厂窗口启动，按帧采集动画播放器与依赖图时间。"""

import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns, monotonic
import traceback

import bpy

sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from blender_phase_one import check
from BlenderTools import _clip_ramps, _clip_envelopes
import exchange_fixture as fixture
import blender_clip_variants as variants


def build(spec):
    rig = fixture._skeleton(bpy)
    mesh = fixture._skin(bpy, rig)
    mesh.select_set(True)
    bpy.context.view_layer.update()
    rig, mesh = variants._skeleton(bpy, rig, mesh, "COMBINED")
    for p in rig.pose.bones:
        p.rotation_mode = "QUATERNION"
    mesh.shape_key_add(name="Basis")
    key = mesh.shape_key_add(name="Rise", from_mix=False)
    key.data[2].co.z += .25
    key.data[5].co.x -= .125
    pairs = [(rig, mesh)]
    for _ in range(1, spec["copies"]):
        r, m = rig.copy(), mesh.copy()
        m.data = mesh.data.copy()
        m.parent = r
        m.modifiers[0].object = r
        for o in (r, m):
            bpy.context.scene.collection.objects.link(o)
        pairs.append((r, m))
    bindings = {}
    for mode, rows in spec["schedules"].items():
        impl = _clip_envelopes if "owned" in spec["schedules"] and mode != "corners" else _clip_ramps
        lookup = {(path, i): spans for path, i, spans in rows}
        bindings[mode] = []
        for shape in (False, True):
            action = bpy.data.actions.new("BT_"+mode)
            slot = action.slots.new(id_type="KEY" if shape else "OBJECT", name=mode)
            bag = action.layers.new(name="Play").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
            for path, index, points in spec["curves"]:
                if path.startswith("key_blocks") != shape:
                    continue
                curve = bag.fcurves.new(path, index=index)
                curve.keyframe_points.add(len(points))
                for p, (t, y, interp) in zip(curve.keyframe_points, points, strict=True):
                    p.co = t, y
                    p.interpolation = interp
                curve.keyframe_points.sort()
                check([[p.co.x, p.co.y, p.interpolation] for p in curve.keyframe_points] == points, "stored keys")
                impl.state(curve, lookup.pop((path, index), ()), True, lambda ok: check(ok, "modifier"))
            bindings[mode].append((action, slot))
        check(not lookup, "unknown channel")
    return pairs, bindings


def subframes(scene, bindings, ratio):
    # 两个窄峰、三个近键窗口和宽峰等量取点。计时与播放器回调完全分离。
    ranges = [(14., 14.+14/4096), (14.5, 14.5+14/4096)]
    ranges += [(t-.00025, t+.00025) for t in (14.75, 14.875, 15.)]
    ranges.append((16., 16.25))
    times = [(a+(b-a)*(i+.5)/24)*ratio for a, b in ranges for i in range(24)]
    frames = [(int(t), t-int(t)) for t in times]
    curves = [curve for action, _ in bindings
              for curve in action.layers[0].strips[0].channelbags[0].fcurves]
    check(len(curves) == 12, "test curve count")
    scene.frame_set(23)
    begin = perf_counter_ns()
    for f, sub in frames:
        scene.frame_set(f, subframe=sub)
    elapsed = perf_counter_ns()-begin
    begin = perf_counter_ns()
    for curve in curves:
        evaluate = curve.evaluate
        for t in times:
            evaluate(t)
    return dict(count=len(times), scene_ns=elapsed, curves_ns=perf_counter_ns()-begin)


def main():
    split = sys.argv.index("--")
    flags = sys.argv[1:split]
    root = Path(sys.argv[split+1]).resolve(strict=True)
    check({"--factory-startup", "--disable-autoexec", "--offline-mode", "--no-window-focus"} <= set(flags)
          and Path(flags[flags.index("--python")+1]).samefile(__file__)
          and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root/"prefs"
          and not bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty
          and not bpy.data.actions and not (root/"playback.json").exists(), "isolated factory window required")
    spec = json.loads((root/"input.json").read_bytes())
    scene = bpy.context.scene
    uid = scene.session_uid
    check(bpy.app.build_hash.decode() == spec["build"] and bpy.context.mode == "OBJECT"
          and bpy.context.active_object.name == "Cube" and len(bpy.context.selected_objects) == 1
          and bpy.context.active_object.data.users == 1 and 1 <= spec["copies"] <= 32, "initial state")
    pairs, bindings = build(spec)
    scene.render.fps, scene.render.fps_base = 60, 1.
    scene.frame_start, scene.frame_end = 23, 38
    scene.sync_mode = "NONE"
    order = list(bindings)
    check(order in (["ramp", "clock", "preview"], ["clock", "corners", "preview"],
                    ["corners", "owned", "preview"], ["baseline", "owned", "preview"]), "profiles")
    queue = [mode for j in range(10) for mode in order[j % 3:]+order[:j % 3]]
    report = dict(pid=os.getpid(), build=spec["build"], copies=len(pairs), runs=[])
    if "--threads" in flags:
        report["threads"] = int(flags[flags.index("--threads")+1])
        check(scene.render.threads == report["threads"], "fixed thread count")
    state = dict(active=False, pre=None, samples=[], deadline=monotonic()+180)
    handlers = bpy.app.handlers
    poses = {}

    def pre(s, *_):
        if state["active"] and s.session_uid == uid:
            state["pre"] = perf_counter_ns()

    def post(s, *_):
        end = perf_counter_ns()
        if state["active"] and s.session_uid == uid and state["pre"] is not None:
            state["samples"].append((s.frame_current, end, end-state["pre"]))
            state["pre"] = None

    def play(op, **args):
        win = bpy.context.window_manager.windows[0]
        with bpy.context.temp_override(window=win, screen=win.screen):
            check(op.poll(), str(op)+" unavailable")
            result = op(**args)
            check(result == {"FINISHED"}, str(op)+" returned "+str(result))
            if "sync" in args:
                check(win.screen.is_animation_playing == state["active"], "playback status")

    def stop(error=None):
        state["active"] = False
        for collection, callback in ((handlers.frame_change_pre, pre), (handlers.frame_change_post, post)):
            if callback in collection:
                collection.remove(callback)
        if bpy.context.window_manager.windows[0].screen.is_animation_playing:
            play(bpy.ops.screen.animation_play, sync=False)
        if error:
            report["error"] = error
        report["restored"] = not error and pre not in handlers.frame_change_pre and post not in handlers.frame_change_post
        with (root/"playback.json").open("x", encoding="utf8") as out:
            json.dump(report, out, indent=2)
        # 只退出本次创建的、没有加载任何文件的独立进程。
        if (not bpy.data.filepath and bpy.context.scene.session_uid == uid
                and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root/"prefs"):
            bpy.context.preferences.view.use_save_prompt = False
            play(bpy.ops.wm.quit_blender)

    def bind(mode):
        for rig, mesh in pairs:
            for owner, (act, slot) in zip((rig, mesh.data.shape_keys), bindings[mode], strict=True):
                ad = owner.animation_data_create()
                ad.action, ad.action_slot = act, slot
                check(ad.action == act and ad.action_slot == slot, "binding")

    def paired():
        # 同一窗口中交替 AB、BA。两种完整方案逐次调用宿主，轮次间不复用求值读数。
        modes = ["baseline", "owned"]
        results = []
        # 每轮的相邻两对次序相反。保留原始数据，离线按两对合计耗时复核调度波动。
        for j in range(42):
            pair = {}
            for mode in modes:
                bind(mode)
                pair[mode] = subframes(scene, bindings[mode], spec["ratio"])
            results.append(pair)
            modes.reverse()
        report["paired"] = results

    def advance():
        check(monotonic() < state["deadline"] and not bpy.data.filepath and scene.session_uid == uid, "session changed")
        if state["active"]:
            if len(state["samples"]) < 49:
                return .02
            state["active"] = False
            play(bpy.ops.screen.animation_play, sync=False)
            samples = state["samples"][1:49]
            check(all((b[0]-a[0]) % 16 == 1 for a, b in zip(samples, samples[1:])), "skipped frame")
            report["runs"].append(dict(mode=state["mode"], samples=samples,
                fps=47e9/(samples[-1][1]-samples[0][1]), eval_us=median(v[2] for v in samples)/1000))
            return .04
        if not queue:
            if "baseline" in bindings:
                paired()
            report["summary"] = {m: {k: median(r[k] for r in report["runs"][3:] if r["mode"] == m)
                                     for k in ("fps", "eval_us")} for m in order}
            stop()
            return None
        mode = queue.pop(0)
        bind(mode)
        # 在播放计时之外核对每个实例的动作绑定确实驱动姿势、形态及最终网格。
        if mode not in poses:
            poses[mode] = []
            for frame in range(23, 39):
                scene.frame_set(frame)
                graph = bpy.context.evaluated_depsgraph_get()
                readings = [(tuple(r.evaluated_get(graph).pose.bones["Tip"].tail),
                             m.data.shape_keys.key_blocks["Rise"].value,
                             tuple(tuple(v.co) for v in m.evaluated_get(graph).data.vertices)) for r, m in pairs]
                check(len(set(readings)) == 1, "actors differ")
                poses[mode].append(readings[0])
            check(all(len(set(field)) > 1 for field in zip(*poses[mode])), "static playback")
            if mode == "preview":
                check(poses[order[1]] == poses["preview"], "preview altered pose or deformation")
                report["matched_frames"] = len(poses[order[1]])
        if mode != "preview" and ("corners" in bindings or "baseline" in bindings):
            report.setdefault("subframes", {}).setdefault(mode, []).append(
                subframes(scene, bindings[mode], spec["ratio"]))
        scene.frame_set(23)
        state.update(samples=[], mode=mode, active=True, pre=None)
        play(bpy.ops.screen.animation_play, sync=False)
        return .04

    def tick():
        try:
            return advance()
        except Exception:
            stop(traceback.format_exc())
            return None

    handlers.frame_change_pre.append(pre)
    handlers.frame_change_post.append(post)
    bpy.app.timers.register(tick, first_interval=1.5)


if __name__ == "__main__":
    main()
