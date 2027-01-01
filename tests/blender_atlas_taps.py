"""在工厂场景用平面和倾斜板复测预测、稀疏纹素响应、过期保护与恢复。"""

import gzip
import json
from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch


def setup(scene, image, frames):
    def trajectory():
        for f in frames:
            yield f["lens"], f["x"], f["angle"], f["ratio"]

    with patch.object(zoom, "trajectory", trajectory):
        cam, obj, mapping, tex = zoom.setup(scene, image)
    for i, item in enumerate(frames, 1):
        obj.rotation_euler.y = radians(item["pitch"])
        check(obj.keyframe_insert(data_path="rotation_euler", frame=i), "tilt")
        if item["pitch"]:
            scale = mapping.inputs["Scale"]
            scale.default_value = (4.2/item["ratio"], 4.2, 1.)
            check(scale.keyframe_insert(data_path="default_value", frame=i), "major axis")
    scene.frame_set(1)
    return cam, obj, mapping, tex


def capture(params, profiles):
    # 只在独立验收进程截取方向及混合前的浮点颜色，普通查询仍返回摘要。
    describe, angle, read = edges._describe, address._angle, address.ScreenCheck.contribution
    frames, colors, encoded = [], {}, []

    def observe_angle(a, b):
        encoded[:] = a
        return angle(a, b)

    def observe_read(checker, x, y, uv, lod, **kwargs):
        value = read(checker, x, y, uv, lod, **kwargs)
        if isinstance(uv, (address.Line, address.Measured)) and value["status"] in ("PASS", "FAIL"):
            if value["normal"]["error"] is not None and value["ao"]["error"] is not None:
                colors[x, y] = [value["ao"]["actual"][0], *encoded, lod]
        return value

    def observe(rows, *args):
        frames.append([[x, y, r["status"], r.get("ao"), r.get("normal"), colors.get((x, y))]
                       for (x, y), (_, w, r) in rows.items() if w and r
                       and ORIGIN <= x < ORIGIN+SIDE and ORIGIN <= y < ORIGIN+SIDE])
        colors.clear()
        return describe(rows, *args)

    edge = dict(pattern="SURFACE", budget=0, review_grid=2, receiver_points={k: [[.5, .5]] for k in profiles},
                receiver_lod=profiles, receiver_margin=.4)
    with patch.object(edges, "_describe", observe), patch.object(address, "_angle", observe_angle), \
            patch.object(address.ScreenCheck, "contribution", observe_read):
        start = perf_counter()
        data = success(bt.atlas_projection(**params, edge_sampling=edge))
        seconds = perf_counter()-start
    report = data["joint"]["edge_sampling"]
    check(report["used"] == 0 and len(frames) >= 1+len(profiles), "receiver capture")
    rows = dict(zip(profiles, frames[1:1+len(profiles)], strict=True))
    check(all(len(sample) == SIDE**2 for sample in rows.values()), "window")
    return dict(data=report, matrix=data["texture"]["matrix"], seconds=seconds, rows=rows)


def exercise(root):
    original, selection = bpy.context.scene, state.selection()
    folder = Path(os.environ["BLENDERTOOLS_EDGE_MAPS"])
    training = Path(os.environ["BLENDERTOOLS_EDGE_LOD"])
    tables = json.loads(training.read_bytes())
    patterns = Path(os.environ["BLENDERTOOLS_EDGE_TAPS"])
    with gzip.open(patterns, "rt", encoding="utf8") as stream:
        measured = json.load(stream)
    files = [training, patterns]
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
        frames = list(shots())
        cam, obj, mapping, tex = setup(scene, maps["ao"]["path"], frames)
        params = dict(uid=obj.session_uid, layer="Atlas", image_size=[128, 128], joint_grid=2, maps=maps,
                      probes=[[x, y] for x in (55, 64, 72) for y in (55, 64, 72)], texture=dict(slot=0, node="Atlas", dynamic=True), timeout=120,
                      tolerance=8, normal_tolerance_degrees=5.)

        def snapshot():
            tree = mapping.id_data
            return (state.selection(), scene.frame_current, scene.frame_subframe, scene.camera.session_uid,
                    scene.render.filepath, cam.data.lens, tuple(cam.location), tuple(obj.rotation_euler),
                    state.materials.links(tree),
                    state.materials.defaults(tree), tex.image.session_uid, tuple(tex.image.pixels),
                    tuple(tuple(v.co) for v in obj.data.vertices), tuple(tuple(v.vector) for v in obj.data.uv_layers[0].uv),
                    [tuple(tuple(p.co) for p in curve.keyframe_points) for owner in (cam, cam.data, obj, tree)
                     for layer in owner.animation_data.action.layers for strip in layer.strips
                     for bag in strip.channelbags for curve in bag.fcurves])

        initial = snapshot()
        try:
            for frame, item in enumerate(frames, 1):
                scene.frame_set(frame)
                before = snapshot()
                check(abs(cam.data.lens-item["lens"]) < 1e-4 and abs(cam.location.x-item["x"]) < 1e-5
                      and abs(obj.rotation_euler.y-radians(item["pitch"])) < 1e-5, "animation")
                runs = {}
                for af in MODES:
                    key = str(af)
                    profiles = {k: dict(method="FOOTPRINT", max_anisotropy=af, calibration=t["profiles"][key])
                                for k, t in tables.items()}
                    baseline = capture(params, {k: dict(v, request_limit=1024) for k, v in profiles.items()})
                    check(before == snapshot(), "baseline restore")
                    corrected = {k: dict(v, derivatives="QUAD", response=measured[k]["frames"][frame-1][key]["response"])
                                 for k, v in profiles.items()}
                    row = capture(params, corrected)
                    check(before == snapshot() and all(r["measured"] == SIDE**2 for r in
                                                       row["data"]["receivers"].values()), "tap restore")
                    sparse = {}
                    for driver, profile in profiles.items():
                        requests = baseline["data"]["receivers"][driver]["response_requests"]
                        wanted = set(map(tuple, requests))
                        response = corrected[driver]["response"]
                        samples = [s for s in response["samples"] if tuple(s[:2]) in wanted]
                        sparse[driver] = dict(profile, response=dict(response, samples=samples)) if samples else profile
                    partial = capture(params, sparse)
                    check(before == snapshot(), "sparse restore")
                    runs[key] = dict(baseline=baseline, corrected=row, sparse=partial)
                if frame == 2:
                    stale = dict(corrected["HARDWARE"], response=measured["HARDWARE"]["frames"][0][key]["response"])
                    opts = dict(pattern="SURFACE", budget=0, receiver_points={"HARDWARE": [[.5, .5]]},
                                receiver_lod={"HARDWARE": stale})
                    reply = bt.atlas_projection(**params, edge_sampling=opts)
                    check(not reply["ok"] and reply["error"]["code"] == "INVALID_ARGUMENT"
                          and before == snapshot(), "stale response")
                if frame == 1:
                    bad = bt.atlas_projection(**dict(params, timeout=.0001))
                    check(not bad["ok"] and bad["error"]["code"] == "TIMEOUT" and before == snapshot(), "timeout")
                path = root/f"taps_{frame:02}"
                plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(path), timeout=600))
                check(plan["ready"] and before == snapshot(), "render plan")
                result = success(bt.render_still(plan=plan, timeout=600))
                check(result["restored"] and before == snapshot(), "render restore")
                cases.append(dict(frame=frame, **item, runs=runs,
                                  sha256=digest(path/"main.png"), restored=True))
                print(frame, item["pitch"], row["seconds"], flush=True)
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
    from BlenderTools import _atlas_address as address
    from tools.probe_atlas_taps import shots, MODES, ORIGIN, SIDE
    import blender_atlas_footprints as zoom
    from BlenderTools import _atlas_subpixels as edges, _bake_state as state
    from blender_phase_one import check, destination, digest, success
    from blender_atlas_large import peak_bytes
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture
    base.bpy = bpy
    zoom.base, zoom.check, zoom.bpy = base, check, bpy
    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
