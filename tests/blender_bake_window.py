"""仅在本次隔离窗口向正在烘焙的任务投递 Esc。核对原生回调和正常完成。"""

import json
import os
from pathlib import Path
import sys
from time import monotonic
import traceback


def scenario(window, root, report):
    original = window.scene
    scene = bpy.data.scenes.new("BT_BakeWindow")
    window.scene = scene
    obj, peer, image = fixture.setup(scene)
    yield
    for cancel in (True, False):
        name = "cancel" if cancel else "complete"
        if cancel:
            image.scale(1024, 1024)
            scene.cycles.samples = 1024
        else:
            image.scale(32, 16)
            scene.cycles.samples = 1
        bpy.context.view_layer.update()
        base = fixture.snapshot(scene, obj, peer, image)
        plan = success(bt.plan_bake_execution(object_uid=obj.session_uid, uv_layer="Atlas", interactive=True,
                                             output_dir=str(root), filenames=[name+".png"], timeout=60))
        check(plan["ready"], plan["blockers"])
        start = success(bt.bake(plan=plan, timeout=60))
        check(start["status"] == "RUNNING" and not start["restored"], start)
        job = start["job"]
        record = report[name] = dict(started=monotonic(), running=0, escape=False, base=base)
        while bpy.app.is_job_running("OBJECT_BAKE"):
            if cancel and not record["escape"] and monotonic()-record["started"] > .5:
                check(len(bpy.context.window_manager.windows) == 1 and window.scene == scene
                      and bpy.context.active_object != obj and not bpy.data.filepath, "window changed")
                window.event_simulate(type="ESC", value="PRESS")
                window.event_simulate(type="ESC", value="RELEASE")
                record.update(escape=True, sent=monotonic())
            running = success(bt.finish_bake(job=job))
            check(running["status"] == "RUNNING", running)
            record["running"] += 1
            yield
        result = bt.finish_bake(job=job, timeout=60)
        if cancel:
            failure(result, "CANCELLED")
            row = result["error"]["details"]
            check(row["events"] == ["pre", "cancel"] and row["staging"] is None
                  and not list(root.iterdir()) and record["escape"], row)
        else:
            row = success(result)
            check(row["events"] == ["pre", "complete"] and row["delivered"] == ["complete.png"], row)
        record.update(ended=monotonic(), result=result)
        check(row["restored"], "not restored")
        failure(bt.finish_bake(job=job), "UNKNOWN_JOB")
        yield
        after = fixture.snapshot(scene, obj, peer, image)
        check(after == base, [(k, base[k], after[k]) for k in base if base[k] != after[k]])
    window.scene = original
    yield
    check(window.scene == original and not bpy.data.filepath, "original scene")


def main():
    ctx = bpy.context
    root = Path(sys.argv[-1]).resolve(strict=True)
    flags = sys.argv[1:sys.argv.index("--")]
    check(not bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty
          and {"--factory-startup", "--disable-autoexec", "--offline-mode", "--no-window-focus",
               "--enable-event-simulate"} <= set(flags)
          and Path(flags[flags.index("--python")+1]).samefile(__file__) and not any(root.iterdir())
          and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs", "independent window")
    ctx.preferences.view.show_splash = False
    ctx.preferences.view.use_save_prompt = False
    window, = ctx.window_manager.windows
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string)
    steps = scenario(window, root, report)

    def hooks():
        return [list(getattr(bpy.app.handlers, "object_bake_"+k)) for k in ("pre", "complete", "cancel")]

    baseline = hooks()

    def tick():
        try:
            with ctx.temp_override(window=window):
                next(steps)
            return .15
        except StopIteration:
            report["restored"] = hooks() == baseline and not (run._running or run._conflicts or run._pending)
        except Exception:
            report["error"] = traceback.format_exc()
            print(report["error"], flush=True)
        with (root/"receipt.json").open("x", encoding="utf8") as stream:
            json.dump(report, stream, allow_nan=False)
        bpy.app.timers.register(stop, first_interval=.2)

    def stop():
        if bpy.app.is_job_running("OBJECT_BAKE"):
            return .25
        if (not bpy.data.filepath and len(ctx.window_manager.windows) == 1
                and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs"
                and bpy.ops.wm.quit_blender.poll()):
            bpy.ops.wm.quit_blender()

    bpy.app.timers.register(tick, first_interval=1.5)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_execute as run
    from BlenderTools._material_state import _tree
    from blender_phase_one import check, failure, success
    import blender_bake as fixture
    fixture.bpy, fixture._tree = bpy, _tree
    main()
