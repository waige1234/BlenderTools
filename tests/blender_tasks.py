"""只在本轮隔离窗口与工厂后台测试主线程任务。窗口由真实定时器驱动。"""

import json
import os
from pathlib import Path
import sys
from time import monotonic
import traceback


def clean():
    check(not bpy.app.timers.is_registered(tasks._tick) and tasks._before_load not in bpy.app.handlers.load_pre
          and tasks._active is None, "pending task callback")


def task(report, key, steps, expected, *, budget=30, stop=False):
    args = dict(run_id=key, steps=steps, deadline_seconds=budget)
    current = success(bt.start_task(**args))
    check(current["state"] == "QUEUED" and current["completed"] == 0, "queue")
    check(success(bt.start_task(**args))["state"] == "QUEUED", "duplicate request")
    failure(bt.start_task(**dict(args, deadline_seconds=31)), "TASK_ID_CONFLICT")
    failure(bt.release_task(run_id=key), "BUSY")
    if not bpy.app.background:
        failure(bt.advance_task(run_id=key), "AUTO_TASK")
    history = [0]
    while not current["terminal"]:
        if bpy.app.background:
            current = success(bt.advance_task(run_id=key))
        else:
            yield
            current = success(bt.task_status(run_id=key))
        if current["completed"] != history[-1]:
            history.append(current["completed"])
        if stop and current["completed"] and not current["terminal"]:
            current = success(bt.cancel_task(run_id=key))
    check(current["state"] == expected, current)
    clean()
    check(success(bt.cancel_task(run_id=key)) == current == success(bt.start_task(**args)), "terminal stability")
    data = success(bt.task_result(run_id=key, recheck=True, limit=32))
    check(data["task"] == current and data["integrity_verified"] and data["total"] == current["completed"],
          "result integrity")
    if data["total"]:
        check(data["matches"], data)
    report["cases"][key] = dict(history=history, steps=steps, **data)
    success(bt.release_task(run_id=key))
    failure(bt.start_task(**args), "TASK_RELEASED")


def common(report):
    steps = [dict(tool="scene", args=dict(fields=["scene", "mode", "frame", "active"])),
             dict(tool="objects", args=dict(fields=["name", "uid"], limit=2)),
             dict(tool="mesh", args=dict(fields=["vertices", "polygons"]))]
    before = fx.snapshot()
    report["before"] = before
    failure(bt.start_task(run_id="unsafe", steps=steps+[dict(tool="model")]), "INVALID_ARGUMENT")
    clean()
    yield from task(report, "cancel", steps*6, "CANCELLED", stop=True)
    yield from task(report, "expired", steps, "TIMED_OUT", budget=1e-9)
    yield from task(report, "failure", [steps[0], dict(tool="mesh", args=dict(name="BT_Absent")), steps[1]],
                    "FAILED")
    yield from task(report, "success", steps, "SUCCEEDED")
    check(report["cases"]["success"]["items"][-1]["data"] == dict(vertices=8, polygons=6), "factory cube")
    strict = dict(tool="asset_check", args=dict(rules=dict(max_triangles=11)))
    exact = dict(tool="asset_check", args=dict(rules=dict(max_triangles=12)))
    yield from task(report, "quality", [strict, exact], "SUCCEEDED")
    check([item["data"]["status"] for item in report["cases"]["quality"]["items"]] == ["FAIL", "PASS"],
          "asset verdict")
    missing = dict(tool="asset_check", args=dict(uid=2**40))
    yield from task(report, "missing", [strict, missing, exact], "FAILED")
    required = dict(tool="rig_check")
    optional = dict(tool="rig_check", args=dict(rules=dict(min_bindings=0)))
    yield from task(report, "rig_quality", [required, optional], "SUCCEEDED")
    bad_uid = dict(tool="rig_check", args=dict(uid=2**40))
    yield from task(report, "rig_missing", [required, bad_uid, optional], "FAILED")
    animation = dict(tool="animation_check", args=dict(uid=bpy.context.object.session_uid))
    empty = dict(tool="animation_check")
    yield from task(report, "anim_quality", [animation, empty], "SUCCEEDED")
    absent = dict(tool="animation_check", args=dict(uid=2**40))
    yield from task(report, "anim_missing", [animation, absent, empty], "FAILED")
    cases = [dict(tool="asset_check"), dict(tool="rig_check", expect="FAIL", violations=dict(binding=1)),
             dict(tool="animation_check", expect="EMPTY")]
    combined = dict(tool="quality_regression", args=dict(cases=cases))
    pieces = [dict(tool="quality_regression", args=dict(cases=[case])) for case in cases]
    yield from task(report, "regression", [combined, dict(tool="quality_regression")], "SUCCEEDED")
    yield from task(report, "reg_cancel", pieces*3, "CANCELLED", stop=True)
    yield from task(report, "reg_timeout", pieces, "TIMED_OUT", budget=1e-9)
    invalid = dict(tool="quality_regression", args=dict(cases=[cases[0], absent]))
    yield from task(report, "reg_failure", [combined, invalid, pieces[2]], "FAILED")
    check(before == fx.snapshot(), "task mutated host")


def background(root, report):
    for _ in common(report):
        raise AssertionError("unexpected manual yield")
    original = root/"original.blend"
    signature = fx.store(original)
    scene = bpy.data.scenes.new("BT_Empty")
    bpy.context.window.scene = scene
    empty = [dict(tool="objects"), dict(tool="hair"), dict(tool="simulation_caches")]
    list(task(report, "empty", empty, "SUCCEEDED"))
    check(all(x["data"]["total"] == 0 for x in report["cases"]["empty"]["items"]), "empty counts")
    # 后台首步完成后停止推进，验证等待时间也计入任务预算。
    import time
    success(bt.start_task(run_id="paused", steps=empty, deadline_seconds=.25))
    first = success(bt.advance_task(run_id="paused"))
    check(first["state"] == "RUNNING" and first["completed"] == 1, "first step")
    time.sleep(.3)
    check(success(bt.task_status(run_id="paused"))["deadline_reached"], "pending timeout")
    success(bt.advance_task(run_id="paused"))
    paused = success(bt.task_result(run_id="paused"))
    check(paused["task"]["state"] == "TIMED_OUT" and paused["total"] == 1, "late advance")
    report["paused"] = paused
    success(bt.release_task(run_id="paused"))
    clean()
    fx.extra(scene)
    bpy.context.view_layer.update()
    fiber = scene.objects["Patch"].particle_systems["Fibers"]
    report["static"] = success(bt.hair())
    fiber.use_hair_dynamics = True
    report["cloth_settings"] = fiber.cloth is not None
    group = [dict(tool="hair"), dict(tool="cloth"), dict(tool="simulation_caches"), dict(tool="physics")]
    list(task(report, "simulation", group, "SUCCEEDED"))
    fiber.use_hair_dynamics = False
    check(success(bt.hair()) == report["static"], "hair settings restore")

    key = "compare"
    success(bt.start_task(run_id=key, steps=[dict(tool="hair")]))
    check(success(bt.advance_task(run_id=key))["state"] == "SUCCEEDED", "baseline")
    previous = fiber.seed
    fiber.seed += 1
    changed = success(bt.task_result(run_id=key, recheck=True))
    check(changed["integrity_verified"] and changed["matches"] is False, "undetected drift")
    fiber.seed = previous
    check(success(bt.task_result(run_id=key, recheck=True))["matches"], "seed restore")
    report["drift"] = changed
    success(bt.release_task(run_id=key))

    success(bt.start_task(run_id="context", steps=group))
    scene.frame_set(2)
    drift = success(bt.advance_task(run_id="context"))
    check(drift["state"] == "INVALIDATED" and drift["completed"] == 0, "frame guard")
    report["context"] = drift
    success(bt.release_task(run_id="context"))
    clean()

    success(bt.start_task(run_id="load", steps=group))
    check(success(bt.advance_task(run_id="load"))["completed"] == 1, "before reload")
    fx.reopen(original, signature)
    state = success(bt.task_result(run_id="load"))
    check(state["task"]["state"] == "INVALIDATED" and state["task"]["error"]["code"] == "FILE_RELOAD"
          and state["total"] == 1, "load hook")
    report["load"] = state
    success(bt.release_task(run_id="load"))
    clean()
    report["original"] = signature


def finish(report):
    clean()
    check(not tasks._records, "retained results")
    report["after"] = fx.snapshot()
    check(report["after"] == report["before"], "factory restoration")
    report.update(restored=True, cleaned=True)


def window(root, report):
    steps = common(report)
    deadline = monotonic()+100

    def monitor():
        try:
            check(monotonic() < deadline, "monitor timeout")
            try:
                next(steps)
                return .01
            except StopIteration:
                finish(report)
        except Exception:
            report["failure"] = traceback.format_exc()
            print(report["failure"], flush=True)
        save(root, report)
        if (not bpy.data.filepath and not bpy.data.is_dirty and len(bpy.context.window_manager.windows) == 1
                and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs"
                and bpy.ops.wm.quit_blender.poll()):
            bpy.ops.wm.quit_blender()

    bpy.app.timers.register(monitor, first_interval=1.0)


def save(root, report):
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _tasks as tasks
    from blender_phase_one import check, failure, success, destination
    from blender_cache_package import setup
    _, fx = setup()
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string, cases={})
    if bpy.app.background:
        root = destination(__file__)
        check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
        background(root, report)
        finish(report)
        save(root, report)
    else:
        root = Path(sys.argv[-1]).resolve(strict=True)
        flags = sys.argv[1:sys.argv.index("--")]
        check(not bpy.data.filepath and not bpy.data.is_dirty and not any(root.iterdir())
              and {"--factory-startup", "--disable-autoexec", "--offline-mode", "--no-window-focus"} <= set(flags)
              and Path(flags[flags.index("--python")+1]).samefile(__file__)
              and Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"prefs", "isolated")
        window(root, report)
