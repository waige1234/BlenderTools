"""工厂后台在同一个角色上验证三类回归、部分恢复和重开；不读取用户文件。"""

import json
import os
from pathlib import Path
import sys
import time


TOOLS = ("asset_check", "rig_check", "animation_check")
STEPS = [dict(tool="quality_regression", args=dict(cases=[dict(tool=t)])) for t in TOOLS]


def create(scene):
    rig = rig_fx.skeleton(scene)
    obj = assets.create(scene, "Character", [(0, 0, 0), (1, 0, 0), (0, 1, 0)], (0, 1, 2),
                        [(0, 0), (1, 0), (0, 1)], bpy.data.materials.new("Surface"))
    obj.parent = rig
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    a = obj.vertex_groups.new(name="A")
    a.add([0], 1, "REPLACE")
    a.add([1], .5, "REPLACE")
    a.lock_weight = True
    b = obj.vertex_groups.new(name="B")
    b.add([1], .5, "REPLACE")
    b.add([2], 1, "REPLACE")
    action = bpy.data.actions.new("Motion")
    slot = action.slots.new(id_type="OBJECT", name=rig.name)
    bag = action.layers.new(name="Layer").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
    add_curve(bag, "location", 0, [(1, 0, "LINEAR"), (3, 2, "LINEAR"), (5, 0, "LINEAR")], "CONSTANT")
    ad = rig.animation_data_create()
    ad.action = action
    ad.action_slot = slot
    bpy.context.view_layer.update()


def targets():
    obj = bpy.context.scene.objects["Character"]
    rig = bpy.context.scene.objects["A_Rig"]
    ad = rig.animation_data
    check(obj.modifiers["Skin"].object == rig and ad.action.name == "Motion", "fixture identity")
    curve, = ad.action.layers[0].strips[0].channelbags[0].fcurves
    return obj, curve


def state():
    obj, curve = targets()
    return dict(mesh=obj.data.name, points=[tuple(v.co) for v in obj.data.vertices],
                uv=[tuple(loop.vector) for loop in obj.data.uv_layers.active.uv],
                material=[s.material.name if s.material else None for s in obj.material_slots],
                locks=[g.lock_weight for g in obj.vertex_groups], weights=skin.weights(obj),
                keys=[(list(k.co), k.interpolation) for k in curve.keyframe_points],
                bones=[(b.name, b.parent.name if b.parent else None) for b in obj.parent.data.bones])


def step(key, budget=30):
    success(bt.start_task(run_id=key, steps=STEPS, deadline_seconds=budget))
    first = success(bt.advance_task(run_id=key))
    check(first["state"] == "RUNNING" and first["completed"] == 1, first)


def compare(report, label, statuses, expectations=None):
    before = fx.snapshot()
    cases = [dict(tool=name, expect=status) for name, status in zip(TOOLS, statuses, strict=True)]
    if expectations:
        for case, groups in zip(cases, expectations, strict=True):
            case["violations"] = groups
    data = success(bt.quality_regression(cases=cases))
    check(fx.snapshot() == before, "query changed context")
    report[label] = data
    return data


def exercise(root, report):
    scene = bpy.data.scenes.new("Regression")
    bpy.context.window.scene = scene
    scene.frame_start, scene.frame_end = 1, 5
    scene.render.fps, scene.render.fps_base = 24, 1
    compare(report, "empty", ["EMPTY"]*3)
    create(scene)
    path = root/"character.blend"
    report["character"] = fx.store(path)
    report["baseline"] = state()
    compare(report, "good", ["PASS"]*3)
    step("compare")
    for _ in range(2):
        success(bt.advance_task(run_id="compare"))
    report["prior"] = success(bt.task_result(run_id="compare", recheck=True))
    obj, curve = targets()
    material = obj.data.materials[0]
    obj.data.materials[0] = None
    group = obj.vertex_groups["B"]
    group.add([1], .25, "REPLACE")
    group.add([2], 0, "REPLACE")
    curve.keyframe_points[1].co.x = 3.5
    curve.update()
    report["damage"] = state()
    bad = [dict(material=2), dict(weights=2), dict(sampling=1)]
    compare(report, "broken", ["FAIL"]*3, bad)
    compare(report, "wrong_count", ["FAIL"]*3, [bad[0], dict(weights=1), bad[2]])
    report["unexpected"] = success(bt.quality_regression())
    report["drift"] = success(bt.task_result(run_id="compare", recheck=True))
    obj.data.materials[0] = material
    compare(report, "partial", ["PASS", "FAIL", "FAIL"])
    report["partial_recheck"] = success(bt.task_result(run_id="compare", recheck=True))
    group.add([1], .5, "REPLACE")
    group.add([2], 1, "REPLACE")
    curve.keyframe_points[1].co.x = 3
    curve.update()
    report["repaired"] = state()
    compare(report, "restored", ["PASS"]*3)
    report["returned"] = success(bt.task_result(run_id="compare", recheck=True))
    success(bt.release_task(run_id="compare"))

    step("late", 1)
    time.sleep(1.05)
    success(bt.advance_task(run_id="late"))
    report["late"] = success(bt.task_result(run_id="late", recheck=True))
    success(bt.release_task(run_id="late"))

    # 文件重开前留下未保存的局部变化。载入后重新按名称解析对象，不复用旧 RNA。
    group.add([2], 0, "REPLACE")
    compare(report, "before_reload", ["PASS", "FAIL", "PASS"])
    step("reload")
    fx.reopen(path, report["character"])
    report["reload"] = success(bt.task_result(run_id="reload"))
    success(bt.release_task(run_id="reload"))
    report["reopened_state"] = state()
    compare(report, "reopened", ["PASS"]*3)
    step("fresh")
    for _ in range(2):
        success(bt.advance_task(run_id="fresh"))
    report["fresh"] = success(bt.task_result(run_id="fresh", recheck=True))
    success(bt.release_task(run_id="fresh"))


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _tasks
    from blender_phase_one import check, failure, success, destination
    from blender_cache_package import setup
    from blender_animation import add_curve
    import blender_rig_check as rig_fx
    import blender_assets as assets
    import blender_skin as skin
    _, fx = setup()
    rig_fx.bpy, rig_fx.skin, rig_fx.bt = bpy, skin, bt
    rig_fx.check, rig_fx.failure, assets.bpy = check, failure, bpy
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    original = root/"original.blend"
    report = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  original=fx.store(original), steps=STEPS)
    fx.reopen(original, report["original"])
    report["before"] = fx.snapshot()
    exercise(root, report)
    check(not _tasks._records and _tasks._active is None and not bpy.app.timers.is_registered(_tasks._tick)
          and _tasks._before_load not in bpy.app.handlers.load_pre, "task leak")
    fx.reopen(original, report["original"])
    report["after"] = fx.snapshot()
    check(report["before"] == report["after"], "factory restoration")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False)
