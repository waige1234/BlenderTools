"""Blender → Cascadeur 的小型对照。只在 run_exchange_test._stage 的独立工厂进程导出。"""

import bpy
import BlenderTools as bt
import blender_exchange as base
import exchange_fixture as fixture
from blender_phase_one import check, snapshot, success
from tools.run_dependency_test import identity


def _write(folder, name, **kwargs):
    plan = success(bt.plan_export(format="FBX", **kwargs))
    check(not plan["blockers"], plan["blockers"])
    path = folder/(name+".fbx")
    check(not path.exists() and not path.is_symlink(), "path occupied")
    options = plan["profile"]["options"]
    op = base.operator(plan["profile"]["exporter"]["name"])
    check(op(filepath=str(path), **options) == {"FINISHED"}, name)
    return dict(file=identity(path), units=plan["units"], sampling=plan["sampling"],
                options=options, warnings=plan["warnings"], types=plan["types"])


def export(folder):
    base.bpy, base.check, base.snapshot = bpy, check, snapshot
    check(not any(folder.iterdir()), "expected empty output")
    ctx = bpy.context
    scene = ctx.scene
    scene.unit_settings.system, scene.unit_settings.scale_length = "METRIC", .01
    data = bpy.data.meshes.new("BT_Axes")
    data.from_pydata([(11, -23, 37), (111, -23, 37), (11, 177, 37), (11, -23, 337)],
                     [], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
    data.update()
    asset = bpy.data.objects.new("BT_Gauge", data)
    scene.collection.objects.link(asset)
    for obj in list(ctx.selected_objects):
        obj.select_set(False)
    asset.select_set(True)
    ctx.view_layer.objects.active = asset
    ctx.view_layer.update()
    gauge = dict(vertices=[list(asset.matrix_world @ v.co) for v in data.vertices],
                 faces=[list(p.vertices) for p in data.polygons])
    before = snapshot()
    gauge.update(_write(folder, "gauge", animation=False))
    check(before == snapshot() and gauge["types"] == {"MESH": 1}, "gauge export scope")
    rig, mesh = fixture.setup()
    samples = {}
    # 24 → 30 的接收时刻每 0.8 源帧一次。1/10 网格同时包含原拐点与半帧烘焙时刻。
    for name, fps, step, start in (("fps24", 24, 1, 1), ("half24", 24, .5, 1), ("fps30", 30, 1, 1),
                                   ("zero24", 24, 1, 0), ("dense24", 24, .5, 0), ("dense30", 30, .5, 0)):
        if scene.frame_start != start:
            # 只在工厂角色上做一次时间平移，保留原端点和非整数峰的相对秒数。
            action = rig.animation_data.action
            for curve in action.layers[0].strips[0].channelbags[0].fcurves:
                for key in curve.keyframe_points:
                    key.co.x -= 1
                curve.update()
            scene.frame_start, scene.frame_end = 0, 8
        scene.render.fps = fps
        scene.frame_set(start)
        times = [start+i/10 for i in range(81)]
        state = base.signature(rig, mesh)
        source = fixture.read(rig, mesh, times, all_bones=True, precision=True)
        row = _write(folder, name, animation=True, root_bone="Root", sample_step=step)
        check(row["types"] == {"ARMATURE": 1, "MESH": 1} and source["bound"], "actor scope")
        check(state == base.signature(rig, mesh) and
              source == fixture.read(rig, mesh, times, all_bones=True, precision=True), "export mutation")
        samples[name] = dict(row, source=source)
    return dict(cases=dict(gauge=gauge, **samples), source_preserved=True)
