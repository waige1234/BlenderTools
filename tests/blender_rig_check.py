"""在隔离后台构造已知骨链、绑定与原始权重，只重开本次保存的工厂副本。"""

import json
import os
from pathlib import Path
import sys


def snapshot():
    scene = bpy.context.scene
    return dict(context=fx.snapshot(), units=[scene.unit_settings.system, scene.unit_settings.scale_length],
                rigs={o.name: [(b.name, b.parent.name if b.parent else None, b.use_deform, b.use_connect)
                               for b in o.data.bones] for o in bpy.data.objects if o.type == "ARMATURE"},
                meshes={o.name: dict(data=o.data.name, parent=o.parent.name if o.parent else None,
                                     groups=[(g.name, g.lock_weight) for g in o.vertex_groups],
                                     vertices=[tuple(v.co) for v in o.data.vertices], weights=skin.weights(o),
                                     bindings=[(m.name, m.object.name if m.object else None, m.show_viewport,
                                                m.show_render, m.use_vertex_groups, m.vertex_group)
                                               for m in o.modifiers if m.type == "ARMATURE"])
                        for o in bpy.data.objects if o.type == "MESH"})


def skeleton(scene):
    rig = bpy.data.objects.new("A_Rig", bpy.data.armatures.new("Rest"))
    scene.collection.objects.link(rig)
    layer = bpy.context.view_layer
    layer.update()
    rig.select_set(True)
    layer.objects.active = rig
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter")
    bones = rig.data.edit_bones
    for i, name in enumerate(skin.NAMES[:6]):
        b = bones.new(name)
        b.head, b.tail = (0, i, 0), (0, i+1, 0)
        b.use_deform = name != "Helper"
        if i:
            b.parent = bones["A" if name == "Helper" else skin.NAMES[i-1]]
            b.use_connect = name != "Helper"
    failure(bt.rig_check(uid=rig.session_uid), "WRONG_MODE")
    check(bpy.context.mode == "EDIT_ARMATURE" and bpy.ops.object.mode_set.poll()
          and bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave")
    layer.update()
    return layer.objects["A_Rig"]


def mesh(scene, rig, name, rows, groups):
    data = bpy.data.meshes.new(name+"Mesh")
    data.from_pydata([(i % 3, i // 3, 0) for i in range(len(rows))], [], [(0, 1, 2)])
    data.update()
    obj = bpy.data.objects.new(name, data)
    scene.collection.objects.link(obj)
    obj.parent = rig
    for label in groups:
        group = obj.vertex_groups.new(name=label)
        for i, values in enumerate(rows):
            if label in values:
                group.add([i], values[label], "REPLACE")
        group.lock_weight = label in {"A", "C", "Helper"}
    bpy.context.view_layer.update()
    return obj


def task(report, good, bad, rules):
    step = dict(tool="rig_check", args=dict(rules=rules, limit=1, sample_limit=1))
    passing = dict(tool="rig_check", args=dict(uid=good.session_uid, rules=rules))
    missing = dict(tool="rig_check", args=dict(uid=2**40))
    failure(bt.start_task(run_id="invalid", steps=[step, dict(tool="rig_check", args=dict(tolerance=1))]),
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
            # 点 11 在当前页及点号样本以外。仍有和异常，问题类别、数量及首个样本不变。
            group = bad.vertex_groups["D"]
            old = group.weight(11)
            group.add([11], .625, "REPLACE")
            report["drift"] = success(bt.task_result(run_id=key, recheck=True))
            report["changed"] = success(bt.rig_check(**step["args"]))
            group.add([11], old, "REPLACE")
            report["returned"] = success(bt.task_result(run_id=key, recheck=True))
        success(bt.release_task(run_id=key))


def exercise(report):
    scene = bpy.data.scenes.new("BT_Character")
    bpy.context.window.scene = scene
    report["empty"] = success(bt.rig_check())
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = .01
    rules = dict(unit_system="METRIC", unit_scale=.01, root_name="A", max_depth=4, max_bones=6,
                 max_viewport_disabled=0, max_render_disabled=0, max_unmatched_groups=0)
    rig = skeleton(scene)
    report["armature"] = success(bt.armature(uid=rig.session_uid))
    good = mesh(scene, rig, "B_Good", [{"A": 1}, {"B": .5, "C": .5}, {"B": 1}], ("A", "B", "C"))
    report["parent"] = success(bt.rig_check(uid=good.session_uid, rules=rules))
    mod = good.modifiers.new("Skin", "ARMATURE")
    report["no_target"] = success(bt.rig_check(uid=good.session_uid, rules=rules))
    mod.object = rig
    report["good"] = success(bt.rig_check(rules=rules))
    report["units"] = success(bt.rig_check(rules=dict(rules, unit_system="IMPERIAL", unit_scale=1)))
    report["hierarchy"] = success(bt.rig_check(uid=rig.session_uid, rules=dict(rules, root_name="Other",
                                                                               max_depth=3, max_bones=5)))
    bad = mesh(scene, rig, "C_Broken", skin.ROWS, skin.NAMES)
    bind = bad.modifiers.new("Bind", "ARMATURE")
    bind.object = rig
    bind.vertex_group = "Mask"
    bpy.context.view_layer.update()
    report["before_checks"] = snapshot()
    for name, options in (("strict", {}), ("alt", dict(max_influences=2, tolerance=.25))):
        report[name] = success(bt.rig_check(rules=rules, **options))
        report[name+"_reference"] = success(bt.weights(uid=bad.session_uid, limit=20, **options))
    report["relaxed"] = success(bt.rig_check(rules=dict(rules, max_unbound=4, max_sum_anomalies=6,
                                                        max_over_limit=1, max_unmatched_groups=3)))
    report["pages"] = [success(bt.rig_check(rules=rules, limit=1, offset=i)) for i in range(4)]
    check(snapshot() == report["before_checks"], "unexpected query mutation")
    task(report, good, bad, rules)
    report["after_checks"] = snapshot()
    check(report["before_checks"] == report["after_checks"], "snapshot drift")
    other = bpy.data.objects.new("D_Second", rig.data.copy())
    scene.collection.objects.link(other)
    other.data.bones["A"].use_deform = False
    bpy.context.view_layer.objects.active = other
    other.select_set(True)
    rig.select_set(False)
    bpy.context.view_layer.update()
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "other")
    other.data.edit_bones["Helper"].parent = None
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "return")
    alt = bad.modifiers.new("Second", "ARMATURE")
    alt.object, alt.show_viewport, alt.show_render, alt.use_vertex_groups = other, False, False, False
    alt.vertex_group = "Mask"
    bpy.context.view_layer.update()
    report["multi"] = success(bt.rig_check(uid=bad.session_uid, rules=rules))
    report["multi_reference"] = success(bt.weights(uid=bad.session_uid, modifier="Second", limit=20))
    report["truncated"] = success(bt.rig_check(uid=bad.session_uid, rules=rules, sample_limit=1))
    report["binding_reference"] = success(bt.bindings(uid=bad.session_uid))


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _tasks
    import blender_skin as skin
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
