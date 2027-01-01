"""工厂后台。两条连续变焦、横移和 Mapping 旋转序列，独立于标定板。"""

import json
from math import isclose, log2, radians
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch


def setup(scene, path):
    cam, obj = base.setup(scene)
    scene.render.resolution_x = scene.render.resolution_y = 128
    scene.render.resolution_percentage = 100
    scene.cycles.pixel_filter_type = "BOX"
    scene.cycles.filter_width = 1.
    scene.cycles.samples = 128
    cam.location.z = 6.4
    mesh = obj.data
    for loop in mesh.loops:
        x, y = mesh.vertices[loop.vertex_index].co[:2]
        mesh.uv_layers["Atlas"].uv[loop.index].vector = ((x+1)/2, (y+1)/2)
    mesh.update()
    tree = mesh.materials[0].node_tree
    mapping = tree.nodes.new("ShaderNodeMapping")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.name, tex.extension = "Atlas", "REPEAT"
    tex.image = bpy.data.images.load(path, check_existing=False)
    tex.image.colorspace_settings.name = "Non-Color"
    node = lambda t: next(n for n in tree.nodes if n.type == t)
    tree.links.new(node("UVMAP").outputs["UV"], mapping.inputs[0])
    tree.links.new(mapping.outputs[0], tex.inputs[0])
    tree.links.new(tex.outputs[0], node("EMISSION").inputs[0])
    mapping.inputs["Location"].default_value = (.271, -.193, 0.)
    for frame, (lens, x, angle, ratio) in enumerate(trajectory(), 1):
        cam.data.lens, cam.location.x = lens, x
        mapping.inputs["Rotation"].default_value.z = radians(angle)
        mapping.inputs["Scale"].default_value = (4.2, 4.2/ratio, 1.)
        for value, key in ((cam.data, "lens"), (cam, "location"),
                           (mapping.inputs["Rotation"], "default_value"), (mapping.inputs["Scale"], "default_value")):
            check(value.keyframe_insert(data_path=key, frame=frame), "animation")
    scene.frame_set(1)
    return cam, obj, mapping, tex


def trajectory():
    for i, lens in enumerate((32., 34., 36.5, 39., 42., 45., 48.)):
        yield lens, .009*i, 4+11*i, 3.35+.21*i
    for i, lens in enumerate((47., 44., 41., 38., 36., 33., 31.)):
        yield lens, .11-.032*i, 166+19*i, 6.65-.23*i
    for i, (lens, angle, ratio) in enumerate(zip((37., 41.75, 43.25, 39.25, 34.5, 33.25, 36.75),
                                                (107, 84, 54, 38, 11, -17, -33),
                                                (4.78, 5.32, 5.67, 6.12, 6.44, 5.18, 4.18), strict=True)):
        yield lens, (-1)**i*.018, angle, ratio


def capture(params, profiles, previous):
    # 仅在验收进程截取完整窗口。工具入口继续只返回摘要。
    describe = edges._describe
    frames = []

    def observe(rows, *args):
        frames.append([[x, y, r["status"], r.get("ao"), r.get("normal")]
                       for (x, y), (_, w, r) in rows.items() if w and r and 48 <= x < 80 and 48 <= y < 80])
        return describe(rows, *args)

    motion = dict(distance=.15, degrees=20, zoom_ratio=1.2)
    if previous:
        motion.update(previous=previous["camera_pose"], previous_scale=previous["projection_scale"])
    edge = dict(pattern="SURFACE", budget=0, review_grid=2, receiver_points={k: [[.5, .5]] for k in profiles},
                receiver_lod=profiles, history_motion=motion, receiver_margin=.10)
    start = perf_counter()
    with patch.object(edges, "_describe", observe):
        data = success(bt.atlas_projection(**params, edge_sampling=edge))
    seconds = perf_counter()-start
    report = data["joint"]["edge_sampling"]
    check(report["used"] == 0 and len(frames) >= 1+len(profiles), "receiver capture")
    rows = dict(zip(profiles, frames[1:1+len(profiles)], strict=True))
    check(all(len(sample) == 1024 for sample in rows.values()), "window")
    return dict(data=report, matrix=data["texture"]["matrix"], seconds=seconds, rows=rows)


def exercise(root):
    original, selection = bpy.context.scene, state.selection()
    folder = Path(os.environ["BLENDERTOOLS_EDGE_MAPS"])
    training = Path(os.environ["BLENDERTOOLS_EDGE_LOD"])
    tables = json.loads(training.read_bytes())
    files = [training]
    maps = {}
    for key in ("ao", "normal"):
        image, profile = folder/(key+"_4.png"), folder/(key+"_4.profile.json")
        files.extend((image, profile))
        maps[key] = dict(path=str(image), profile=json.loads(profile.read_bytes()))
    hashes = {p.name: digest(p) for p in files}
    cases = []
    try:
        scene = bpy.data.scenes.new("Independent zoom")
        bpy.context.window.scene = scene
        cam, obj, mapping, tex = setup(scene, maps["ao"]["path"])
        params = dict(uid=obj.session_uid, layer="Atlas", image_size=[128, 128], joint_grid=2, maps=maps,
                      probes=[[64, 64]], texture=dict(slot=0, node="Atlas", dynamic=True), timeout=120,
                      tolerance=8, normal_tolerance_degrees=5.)

        def snapshot():
            tree = mapping.id_data
            return (state.selection(), scene.frame_current, scene.frame_subframe, scene.camera.session_uid,
                    scene.render.filepath, cam.data.lens, tuple(cam.location), state.materials.links(tree),
                    state.materials.defaults(tree), tex.image.session_uid, tuple(tex.image.pixels),
                    tuple(tuple(v.co) for v in obj.data.vertices), tuple(tuple(v.vector) for v in obj.data.uv_layers[0].uv),
                    [tuple(tuple(p.co) for p in curve.keyframe_points) for owner in (cam, cam.data, tree)
                     for layer in owner.animation_data.action.layers for strip in layer.strips
                     for bag in strip.channelbags for curve in bag.fcurves])

        initial = snapshot()
        try:
            for frame, (lens, x, angle, ratio) in enumerate(trajectory(), 1):
                if frame in (1, 8, 15):
                    previous = None
                scene.frame_set(frame)
                before = snapshot()
                check(abs(cam.data.lens-lens) < 1e-4 and abs(cam.location.x-x) < 1e-5, "lens and position")
                runs = {}
                for af in (2, 4, 8, 16):
                    raw = dict(method="FOOTPRINT", max_anisotropy=af)
                    profiles = dict(trilinear="QUAD", analytic=raw)
                    for driver, record in tables.items():
                        profiles[driver] = dict(raw, calibration=record["profiles"][str(af)])
                    row = capture(params, profiles, previous)
                    data = row["data"]
                    check(before == snapshot() and data["motion_status"] == ("TRACK" if previous else "NO_PREVIOUS"),
                          "query restore or zoom")
                    if previous:
                        check(isclose(data["zoom_lod_delta"], log2(cases[-1]["lens"]/lens), abs_tol=1e-5),
                              "projection delta")
                    for driver in tables:
                        info = data["receivers"][driver]
                        check(info["calibrated"] == info["shade_points"] > 0 and not info["fallback"], "calibration")
                    runs[str(af)] = row
                previous = data
                if frame == 1:
                    bad = bt.atlas_projection(**dict(params, timeout=.0001))
                    check(not bad["ok"] and bad["error"]["code"] == "TIMEOUT" and before == snapshot(), "timeout")
                path = root/f"zoom_{frame:02}"
                plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(path), timeout=600))
                check(plan["ready"] and before == snapshot(), "render plan")
                result = success(bt.render_still(plan=plan, timeout=600))
                check(result["restored"] and before == snapshot(), "render restore")
                cases.append(dict(frame=frame, lens=lens, x=x, angle=angle, ratio=ratio, runs=runs,
                                  sha256=digest(path/"main.png"), restored=True))
                print(frame, lens, angle, row["seconds"], flush=True)
        finally:
            scene.frame_set(1)
        check(initial == snapshot(), "initial state")
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(selection == state.selection() and bpy.context.scene == original and not bpy.data.filepath, "factory restore")
    check(all(hashes[p.name] == digest(p) for p in files), "input protection")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(), sources=hashes,
                peak_bytes=peak_bytes(), cases=cases, restored=True, device=scene.cycles.device, samples=scene.cycles.samples)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _atlas_subpixels as edges, _bake_state as state
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture
    base.bpy = bpy
    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
