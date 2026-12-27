"""只在独立工厂后台构建资产样例并重开基线。"""

import json
import os
from pathlib import Path
import sys


def create(scene, name, vertices, face, uv=None, material=None):
    mesh = bpy.data.meshes.new(name+"Mesh")
    mesh.from_pydata(vertices, [], [face] if face else [])
    mesh.update()
    if uv:
        layer = mesh.uv_layers.new(name="GameUV", do_init=False)
        for item, pair in zip(layer.uv, uv, strict=True):
            item.vector = pair
    if material is not None:
        mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    return obj


def snapshot():
    return dict(context=fx.snapshot(), materials=sorted((m.name, m.users) for m in bpy.data.materials),
                objects={o.name: [o.data.name, o.hide_render, [(s.link, s.material.name if s.material else None)
                                                              for s in o.material_slots]]
                         for o in bpy.data.objects if o.type == "MESH"},
                meshes={m.name: dict(users=m.users, vertices=[tuple(v.co) for v in m.vertices],
                                     faces=[(list(p.vertices), p.material_index) for p in m.polygons],
                                     active=m.uv_layers.active_index,
                                     uv={u.name: [tuple(p.vector) for p in u.uv] for u in m.uv_layers},
                                     attributes=[a.name for a in m.attributes])
                        for m in bpy.data.meshes})


def exercise(report):
    outside = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Assets")
    bpy.context.window.scene = scene
    report["empty"] = success(bt.asset_check())
    tri = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    uv = [(0, 0), (1, 0), (0, 1)]
    good = create(scene, "A_Game", tri, (0, 1, 2), uv, bpy.data.materials.new("Good"))
    good.data.use_fake_user = True
    good.data.uv_layers.new(name="Lightmap", do_init=False)
    good.data.uv_layers.active_index = 0
    strict = dict(max_triangles=1, max_vertices=3, max_ngons=0, max_slots=1, max_outside_loops=0,
                  max_mesh_objects=1, max_material_objects=1)
    report["good"] = success(bt.asset_check(rules=strict))
    report["lightmap"] = success(bt.asset_check(uv_layer="Lightmap"))
    report["missing_uv"] = success(bt.asset_check(uv_layer="Unused"))
    shared = bpy.data.materials.new("Shared")
    base = create(scene, "B_Shared", tri, (0, 1, 2), [(0, 0), (2, 0), (1, 0)], shared)
    base.data.materials.append(shared)
    override = bpy.data.objects.new("C_Override", base.data)
    scene.collection.objects.link(override)
    override.hide_render = True
    override.hide_viewport = True
    override.material_slots[0].link = "OBJECT"
    override.material_slots[0].material = None
    override.material_slots[1].link = "OBJECT"
    override.material_slots[1].material = bpy.data.materials.new("Single")
    alternate = bpy.data.materials.new("Alternate")
    create(outside, "Outside", tri, (0, 1, 2), uv, shared)
    create(scene, "D_Broken", [(i, 0, 0) for i in range(6)], tuple(range(5)))
    blank = create(scene, "E_Blank", [], ())
    bpy.context.view_layer.update()
    report["fixture"] = snapshot()
    report["empty_mesh"] = success(bt.asset_check(uid=blank.session_uid))
    report["default"] = success(bt.asset_check())
    report["strict"] = success(bt.asset_check(rules=strict))
    report["pages"] = [success(bt.asset_check(rules=strict, limit=2, offset=i)) for i in (0, 2, 4, 6)]
    report["relaxed"] = success(bt.asset_check(uid=base.session_uid, rules=dict(max_zero_area_faces=None)))
    report["users"] = success(bt.material_users(material_uid=shared.session_uid))
    report["slots"] = success(bt.material_slots(object_uid=override.session_uid))
    report["single"] = success(bt.asset_check(uid=good.session_uid, rules=strict))
    step = dict(tool="asset_check", args=dict(limit=1, rules=strict))
    report["batch"] = bt.batch([step, dict(tool="asset_check", args=dict(uid=good.session_uid))])
    failure(bt.start_task(run_id="invalid", steps=[step, dict(tool="asset_check", args=dict(rules={"bad": 0}))]),
            "INVALID_ARGUMENT")
    failure(bt.task_status(run_id="invalid"), "UNKNOWN_TASK")
    success(bt.start_task(run_id="compare", steps=[step]))
    check(success(bt.advance_task(run_id="compare"))["state"] == "SUCCEEDED", "compare")
    check(snapshot() == report["fixture"], "read-only checks changed data")
    original = override.material_slots[1].material
    for label, mat in (("baseline", original), ("changed", alternate), ("returned", original)):
        if label != "baseline":
            override.material_slots[1].material = mat
        report[label] = success(bt.task_result(run_id="compare", recheck=True))
        if label == "changed":
            report["new_page"] = success(bt.asset_check(**step["args"]))
    success(bt.release_task(run_id="compare"))
    report["after_checks"] = snapshot()
    check(report["after_checks"] == report["fixture"], "fixture drift")
    good.select_set(True)
    bpy.context.view_layer.objects.active = good
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter")
    report["edit"] = bt.asset_check(uid=good.session_uid)
    failure(report["edit"], "WRONG_MODE")
    check(bpy.context.mode == "EDIT_MESH" and bpy.ops.object.mode_set.poll()
          and bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave")


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _tasks
    from blender_phase_one import check, failure, success, destination
    from blender_cache_package import setup
    _, fx = setup()
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    report = dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                  factory=snapshot())
    path = root/"original.blend"
    report["original"] = fx.store(path)
    # 工厂自带的零用户材质可能不随文件重开保留。以实际读回的副本为恢复基线。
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
