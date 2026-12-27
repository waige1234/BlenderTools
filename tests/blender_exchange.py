"""仅供 run_exchange_test.py 的全新工厂子进程使用。每个进程只导出或只复读一个样本。"""

import json
import math
import os
from pathlib import Path
import sys


def times(rate):
    # 保持绝对时间不变，48 帧对照同时加倍帧号和帧率。
    return [(1+i/8)*rate/24 for i in range(65)]


def signature(rig, mesh):
    from BlenderTools._keyframe_data import snapshot as action_state
    bpy.context.view_layer.update()
    data = bpy.data
    return (snapshot(), data.is_dirty, rig.animation_data.action_slot_handle,
            action_state(rig.animation_data.action),
            tuple((a.name, a.users) for a in data.actions), tuple(b.name for b in rig.data.bones),
            tuple((g.name, g.lock_weight) for g in mesh.vertex_groups),
            tuple(len(x) for x in (data.objects, data.meshes, data.armatures, data.images, data.materials)))


def preflight(fmt, rig, mesh, step, rate):
    scene = bpy.context.scene
    params = dict(format=fmt, root_bone="Root", sample_step=step)
    original = signature(rig, mesh)
    plan = success(bt.plan_export(**params))
    check(plan["types"] == {"ARMATURE": 1, "MESH": 1} and plan["excluded_total"] == 3, plan)
    off = rate == 24 and step != .5
    check(not plan["blockers"] and ("KEYS_OFF_GRID" in plan["warnings"]) == off, plan)
    check(plan["channel_counts"]["root_keys"] == 9 and
          plan["channel_counts"]["fractional"] == (4 if rate == 24 else 0), plan)
    check(plan["sampling"]["count"] == (rate//3)//step+1 and plan["sampling"]["fps_effective"] == rate, plan)
    page = success(bt.plan_export(**params, scope="HIERARCHY", root_uid=rig.session_uid, offset=1, limit=1))
    check(page["scope_id"] == plan["scope_id"] and page["items"] == plan["items"][1:]
          and page["channel_counts"] == plan["channel_counts"], "whole-scope checks")
    check(signature(rig, mesh) == original, "preflight mutated scene")
    # 由测试台显式改变一次选择，确认检查工具不会自动把骨架加回。
    rig.select_set(False)
    try:
        single = signature(rig, mesh)
        missing = success(bt.plan_export(format=fmt))
        check("ARMATURE_OUTSIDE_SCOPE" in missing["blockers"] and signature(rig, mesh) == single, missing)
    finally:
        rig.select_set(True)
    view = success(bt.plan_export(format=fmt, scope="VIEW_LAYER", limit=1))
    check(view["total"] == 5 and "SELECTION_MISMATCH" in view["blockers"], view)
    # 不修改动画曲线，检查场景比例、非整数帧率和较稀疏的采样请求。
    render, units = scene.render, scene.unit_settings
    try:
        render.fps, render.fps_base, units.scale_length = 30, 1.001, .01
        alternate = signature(rig, mesh)
        sparse = success(bt.plan_export(format=fmt, sample_step=3, axis_forward="-Y", axis_up="Z"))
        check(abs(sparse["sampling"]["fps_effective"]-30000/1001) < 2e-5
              and set(sparse["warnings"]) >= {"CHECK_UNITS", "END_OFF_GRID", "KEYS_OFF_GRID"}
              and signature(rig, mesh) == alternate, sparse)
        if fmt in ("GLTF", "GLB"):
            check("GLTF_AXES_UNSUPPORTED" in sparse["blockers"], sparse)
        if fmt == "USD":
            check("USD_STEP_UNSUPPORTED" in sparse["blockers"], sparse)
    finally:
        render.fps, render.fps_base, units.scale_length = rate, 1, 1
    check(signature(rig, mesh) == original and success(bt.plan_export(**params)) == plan, "scope restoration")
    return plan, dict(missing=missing["blockers"], sparse=sparse["sampling"], blockers=sparse["blockers"],
                      warnings=sparse["warnings"], paging=True, read_only=True)


def operator(name):
    group, key = name.split(".")
    op = getattr(getattr(bpy.ops, group), key)
    check(op.poll(), ("poll failed", name))
    return op


def export_sample(fmt, path, step, rate):
    from tools.run_exchange_test import assets
    rig, mesh = fixture.setup()
    if rate == 48:
        scene, action = bpy.context.scene, rig.animation_data.action
        scene.render.fps, scene.frame_start, scene.frame_end = rate, 2, 18
        for curve in action.layers[0].strips[0].channelbags[0].fcurves:
            for key in curve.keyframe_points:
                key.co.x *= 2
            curve.update()
        action.update_tag()
        scene.frame_set(2)
    plan, guards = preflight(fmt, rig, mesh, step, rate)
    before = fixture.read(rig, mesh, times(rate))
    check(before["bound"] and len(before["bones"]) == 2 and len(before["uv"]) == 4, "source rig")
    error = 0.
    for row in before["samples"]:
        t = row["frame"]*24/rate
        amount = (t-1)/3.5 if t <= 4.5 else (9-t)/4.5
        expected = [v*amount for v in fixture.PEAK]
        error = max(error, math.dist(row["root"], expected))
    check(error < 2e-6, error)
    settings = plan["profile"]
    name = settings["exporter"]["name"]
    op = operator(name)
    start = signature(rig, mesh)
    check(not path.is_symlink() and not any(path.parent.iterdir()), "refuse existing output")
    check(op(filepath=str(path), **settings["options"]) == {"FINISHED"}, "export failed")
    check(path.is_file() and not path.is_symlink(), "missing export")
    manifest = assets(path.parent, fmt)
    # 导出器可能内部切帧，分别核实调用现场与动作和重新采样结果。
    after = signature(rig, mesh)
    check(start == after and before == fixture.read(rig, mesh, times(rate)), ("source changed", [
        i for i, (x, y) in enumerate(zip(start, after, strict=True)) if x != y]))
    return dict(operator=name, preflight=plan, guards=guards, snapshot=before, files=manifest,
                source_error=error, source_preserved=True)


def import_sample(fmt, path, default, rate):
    from BlenderTools._fcurves import _curves
    initial = {o.session_uid for o in bpy.data.objects}
    bpy.context.scene.render.fps = rate
    readers = {"FBX": ("import_scene.fbx", dict(use_anim=True, use_image_search=False)),
               "USD": ("wm.usd_import", dict(set_frame_range=True, import_skeletons=True,
                                              apply_unit_conversion_scale=True)),
               "GLTF": ("import_scene.gltf", dict(disable_bone_shape=True)),
               "GLB": ("import_scene.gltf", dict(disable_bone_shape=True))}
    name, options = readers[fmt]
    if fmt == "FBX" and not default:
        options["anim_offset"] = 0.
    check(operator(name)(filepath=str(path), **options) == {"FINISHED"}, "import failed")
    bpy.context.view_layer.update()
    objects = [o for o in bpy.data.objects if o.session_uid not in initial]
    names = [(o.name, o.type) for o in objects]
    check(not any(o.name.startswith(("Cube", "Camera", "Light")) for o in objects), names)
    rigs = [o for o in objects if o.type == "ARMATURE"]
    meshes = [o for o in objects if o.type == "MESH"]
    check(len(rigs) == len(meshes) == 1, names)
    rig = rigs[0]
    ad = rig.animation_data
    check(ad and ad.action and ad.action_slot, ("missing action", names, [a.name for a in bpy.data.actions]))
    keys = set()
    for _, curve in _curves(ad.action, ad.action_slot_handle, None, None):
        keys.update(float(p.co.x) for p in curve.keyframe_points)
    check(keys, "no imported keys")
    reading = fixture.read(rig, meshes[0], times(rate))
    check(abs(reading["fps"]/reading["fps_base"]-rate) < 1e-5, "import changed rate")
    return dict(operator=name, options=options, objects=names, keys=sorted(keys), snapshot=reading)


def run():
    split = sys.argv.index("--")
    flags = sys.argv[1:split]
    mode, fmt, folder, step, *rates = sys.argv[split+1:]
    rate = int(rates[0]) if rates else 24
    check(rate in (24, 48), "unsupported rate")
    check(bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty and
          bpy.context.mode == "OBJECT" and not bpy.data.armatures and not bpy.data.actions and
          {"--factory-startup", "--background", "--disable-autoexec", "--offline-mode"} <= set(flags),
          "factory only")
    check((mode in ("export", "import") or mode == "default" and fmt == "FBX")
          and fmt in ("FBX", "GLTF", "GLB", "USD"), "unknown task")
    root = Path(folder).resolve(strict=True)
    check(root == Path.cwd().resolve() and not (root / (mode+".json")).exists(), "unsafe workspace")
    directory = root / "assets"
    check(directory.is_dir() and directory.resolve() == directory and not directory.is_symlink(), "asset path")
    suffix = {"FBX": ".fbx", "GLTF": ".gltf", "GLB": ".glb", "USD": ".usda"}[fmt]
    path = directory / ("sample"+suffix)
    c = bpy.context
    baseline = dict(scene=c.scene.name, layer=c.view_layer.name, mode=c.mode, active=c.active_object.name,
                    selected=[o.name for o in c.selected_objects], frame=c.scene.frame_current)
    if len(rates) == 2 and rates[1].startswith(("FIDELITY:", "INTERVAL:", "ROTATION:", "PRECISION:",
                                              "ADAPTIVE:", "LOCAL:", "HINT:", "NEAR:", "SIDES:", "GUARDED:",
                                              "PLATFORM:")):
        from blender_fidelity import stage
        check(rate == 24 and step == "1", "fidelity transport")
        task, *parts = rates[1].split(":")
        data = stage(mode, fmt, root, parts, task=task)
    elif rates == ["24", "CASCADEUR"]:
        from blender_cascadeur import export
        check(fmt == "FBX" and mode == "export" and step == "1", "cross-host transport")
        data = export(directory)
    elif rates == ["24", "IMAGES"]:
        from blender_image_exchange import stage
        check(mode in ("export", "import") and step == "1", "image transport")
        data = stage(mode, fmt, path)
    elif rates == ["24", "NEAR_SWEEP"]:
        from blender_near_sweep import stage
        check(mode == "export" and fmt == "GLB" and step == "1", "sweep arguments")
        data = stage(root)
    elif rates == ["24", "CURVE_PROBE"]:
        from blender_precision_probe import stage
        check(mode == "import" and step == "1", "probe arguments")
        data = stage(root)
    elif len(rates) == 2 and rates[1].startswith("VARIANT:"):
        from blender_variant_exchange import stage
        check(rate == 24 and step == "1", "variant transport")
        data = stage(mode, fmt, root, rates[1].split(":")[1:])
    elif len(rates) == 2 and rates[1] in ("CLIPS", "CLIP_First", "CLIP_Return"):
        from blender_clip_exchange import stage
        check(rate == 24 and step == "1", "clip schedule")
        data = stage(mode, fmt, path, rates[1])
    elif len(rates) > 1:
        from blender_dependencies import stage
        check(len(rates) == 2 and mode in ("export", "import") and rate == 24 and step == "1", "variant")
        data = stage(mode, fmt, path, rates[1])
    elif mode == "export":
        data = export_sample(fmt, path, float(step) if fmt == "FBX" else int(step), rate)
    else:
        check(path.is_file() and not path.is_symlink(), "asset missing")
        data = import_sample(fmt, path, mode == "default", rate)
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  mode=mode, format=fmt, baseline=baseline, **data)
    with (root / (mode+".json")).open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False)
    print("BT_EXCHANGE="+json.dumps([mode, fmt, os.getpid()]), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, snapshot, success
    import blender_animation as animation
    import exchange_fixture as fixture

    animation.bpy, animation.check = bpy, check
    run()
