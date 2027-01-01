"""独立工厂后台。对照周期窄孔、斜缝与交叉缝的真实 Cycles 成图。"""

from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch


def capture(params, options):
    # 仅验收进程记录逐像素样本。生产接口只返回汇总和指定探针。
    describe, compare = edges._describe, edges._compare
    original = edges.EdgeStudy._select
    state = {}

    def select(study):
        plan = original(study)
        state["plan"] = plan
        return plan

    def observe(rows, *args):
        if "rows" in state:
            state.setdefault("receivers", []).append(fixture19._pack(rows))
            if "receiver_margin" in options:
                state.setdefault("critical", []).append(
                    [[x, y] for (x, y), (_, _, r) in sorted(rows.items()) if r and r.get("critical")])
            if "receiver_normal" in options:
                state.setdefault("raw", []).append(
                    [[x, y, r["raw_normal"]] for (x, y), (_, _, r) in sorted(rows.items())
                     if r and "raw_normal" in r])
        else:
            state["rows"] = rows
        return describe(rows, *args)

    def hold(rows, reference, selected):
        state["hold"] = reference
        return compare(rows, reference, selected)

    with patch.object(edges.EdgeStudy, "_select", select), patch.object(edges, "_describe", observe), \
            patch.object(edges, "_compare", hold):
        start = perf_counter()
        data = success(bt.atlas_projection(**params, joint_grid=2, edge_sampling=options))
        elapsed = perf_counter()-start
    joint = data["joint"]
    report = joint["edge_sampling"]
    plan = state["plan"]
    check(report["used"] == sum(plan.values()) <= options["budget"], "budget")
    support = {}
    if TARGETS:
        support["geometry"] = [[x, y, g] for (x, y), (g, _, _) in sorted(state["rows"].items())]
        if "receiver_points" in options:
            check("receivers" in state, report.get("receiver_status"))
            support["receivers"] = dict(zip(POINTS, state["receivers"], strict=True))
            if "critical" in state:
                support["critical"] = dict(zip(POINTS, state["critical"], strict=True))
            if "raw" in state:
                support["raw"] = dict(zip(POINTS, state["raw"], strict=True))
                support["opacity"] = [c["opacity"] for c in data["cutouts"]]
                check(all(c["texture"]["animation"] for c in data["cutouts"]), "动画未求值")
    elif TILTS and options["pattern"] == "AREA":
        support["priority"] = [[x, y, row["priority_channels"]] for (x, y), (_, _, row)
                               in sorted(state["rows"].items()) if row and "priority_channels" in row]
        support["confirmation"] = [[x, y, row["confirmed_channels"]] for (x, y), (_, _, row)
                                   in sorted(state["rows"].items()) if row and "confirmed_channels" in row]
    return (dict(**support, data=report, readings=fixture19._pack(state["rows"]), seconds=elapsed,
                 taps=joint["tap_count"]+report["extra_taps"],
                 plan=[[x, y, count] for (x, y), count in sorted(plan.items())]),
            fixture19._pack(state["hold"]))


def measure(root, scene, cfg, side, spec, maps, step=None):
    label, angle, cross, threshold = spec
    name = f"{side}_{label}"
    params, _ = blend.parameters(cfg, "stack" if WIDTH else "clip", side, "BASE", 1., "CLIP")
    if step is not None:
        name += f"_{step}"
        scene.frame_set(1+step)
        offset = STACK.offset(label, step) if hasattr(STACK, "offset") else STEPS[step]
        cfg[0].location.x = 2*offset/side
    if TARGETS:
        cfg[1].rotation_euler.y = radians(TARGETS[label])
        cfg[1].scale = (.76, .76, 1.)
        cfg[2].scale = (.69, .69, 1.)
    if WIDTH:
        cfg[3].scale = (WIDTH[label], .31, 1.)
    if STACK:
        STACK.position(cfg, TARGETS[label], params)
    if TILTS:
        cfg[2].rotation_euler.y = radians(TILTS[label])
    params["probes"] = [(64+i, 60+j) for i in range(8) for j in range(4)]
    params["texture"] = dict(slot=0, node="Atlas")
    if maps:
        params.update(maps=maps, tolerance=8, normal_tolerance_degrees=5.)
    node = cfg[4][0]
    transform = node.inputs[0].links[0].from_node
    transform.inputs["Rotation"].default_value = (0., 0., radians(angle))
    transform.inputs["Location"].default_value = (-.65/128, -.29/128, 0.)
    node.image.pixels.foreach_set([v for y in range(128) for x in range(128)
                                   for v in (0., 0., 0., float(x % 16 != 0 and (not cross or y % 16 != 0)))])
    node.image.update()
    params["cutouts"][0]["threshold"] = threshold/100
    cfg[5][-1].inputs[1].default_value = threshold/100
    dynamic = hasattr(STACK, "activate")
    if dynamic:
        STACK.activate(scene, cfg, params, label, step)
    bpy.context.view_layer.update()

    def snapshot():
        return (blend.snapshot(scene, cfg, STACK.material_state if dynamic else None),
                tuple(cfg[2].rotation_euler), tuple(cfg[1].rotation_euler), tuple(scene.camera.location))

    before = snapshot()
    runs = {}
    modes = (("GRID", 0), ("GRID", 4), ("STRATIFIED", 4), ("GRID", 12), ("STRATIFIED", 12))
    if step is not None:
        modes = (("STRATIFIED", 4), ("AREA", 4), ("STRATIFIED", 12), ("AREA", 12))
    if TARGETS:
        modes = (("AREA", 4), ("SURFACE", 4), ("AREA", 12), ("SURFACE", 12))
    if WIDTH:
        modes = (("STRATIFIED", 4), ("LAYERED", 4), ("STRATIFIED", 12), ("LAYERED", 12))
    if STACK:
        modes = (("STRATIFIED", 4), ("STACK", 4), ("STRATIFIED", 12), ("STACK", 12))
    for mode, factor in modes:
        options = dict(grid=8, budget=factor*side**2, review_grid=2, band=.36, pattern=mode)
        if step is not None:
            options["visibility_band"] = [14/255, 18/255]
        if TILTS and not TARGETS and mode == "AREA":
            options["receiver_samples"] = 144
        row, reference = capture(params, options)
        check(before == snapshot(), "projection restore")
        if not runs:
            control = reference
        check(control == reference and (not runs or row["data"]["review"] == next(iter(runs.values()))["data"]["review"]),
              "independent holdout")
        runs[mode+str(factor)] = row
    if TARGETS:
        extra = {}
        if STACK:
            # 每段三帧。首帧没有历史，严格从差分基线起步。
            key = f"{side}_{label}_{step-1}"
            profiles = {k: data["frames"][key] if step % 3 else "QUAD" for k, data in DEVICES.items()}
            if hasattr(STACK, "guarded"):
                extra = STACK.guarded(profiles, step, DEVICES)
            else:
                extra = STACK.options(profiles, step) if dynamic else dict(receiver_lod=dict(quad="QUAD", **profiles))
        elif WIDTH:
            key = f"{side}_{label}_{STEPS[step]}"
            profiles = {k: data["frames"][key] for k, data in DEVICES.items()}
            extra["receiver_lod"] = dict(quad="QUAD", **profiles)
        receiver, reference = capture(params, dict(options, budget=0, receiver_points=POINTS, **extra))
        check(control == reference and before == snapshot(), "receiver restore")
        if dynamic:
            STACK.verify(receiver, scene, label, step)
    folder = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600))
    check(plan["ready"] and before == snapshot(), "preflight")
    output = success(bt.render_still(plan=plan, timeout=600))
    check(output["restored"] and before == snapshot(), "render restore")
    if side == 48 and label == ("forward" if TILTS else "cross"):
        for change, code in ((dict(timeout=.0001), "TIMEOUT"), (dict(joint_grid=4), "INVALID_ARGUMENT"),
                             (dict(edge_sampling=dict(options, pattern="BAD")), "INVALID_ARGUMENT")):
            reply = bt.atlas_projection(**(params | dict(joint_grid=2, edge_sampling=options) | change))
            check(not reply["ok"] and reply["error"]["code"] == code and before == snapshot(),
                  "guard restore")
        again, repeat = capture(params, options)
        check(again["data"] == row["data"] and again["readings"] == row["readings"] and control == repeat
              and before == snapshot(), "replay")
    print(name, [round(t["seconds"], 3) for t in runs.values()], flush=True)
    motion = {} if step is None else dict(step=step, frame=scene.frame_current, offset=offset,
                                           camera_x=cfg[0].location.x, label=label)
    if TARGETS:
        if STACK:
            from math import atan2
            v = cfg[1].data.vertices[1].co
            motion.update(target=atan2(-v.z, v.x), patch_z=cfg[1].data.vertices[4].co.z, receiver=receiver)
        else:
            motion.update(target=cfg[1].rotation_euler.y, receiver=receiver)
        surface = runs["STACK12" if STACK else "LAYERED12" if WIDTH else "SURFACE12"]["data"]["area"]
        check(surface["surface"], "surface unsupported")
        if WIDTH:
            motion["width"] = cfg[3].scale.x
    if TILTS:
        motion["tilt"] = cfg[2].rotation_euler.y
        check(abs(motion["tilt"]-radians(TILTS[label])) < 1e-6, "panel angle")
        print("area", runs["STACK12" if STACK else "LAYERED12" if WIDTH else "SURFACE12" if TARGETS else "AREA12"]["data"]["area"], flush=True)
    return dict(**motion, side=side, name=name, distance=cfg[0].location.z, runs=runs, review=control,
                sha256=digest(folder/"main.png"), restored=True)


def exercise(root, motion):
    import json
    source = os.environ.get("BLENDERTOOLS_EDGE_MAPS")
    maps, hashes = {}, {}
    if source:
        for k in ("ao", "normal"):
            png = Path(source)/(k+"_4.png")
            profile = png.with_suffix(".profile.json")
            maps[k] = dict(path=str(png), profile=json.loads(profile.read_bytes()))
            for file in (png, profile):
                hashes[file.name] = digest(file)
    extra = {}
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Thin geometry and apertures")
        bpy.context.window.scene = scene
        cfg = blend.setup(scene)
        fixture19.blend = blend
        if STACK:
            STACK.setup(bpy, cfg)
        elif WIDTH:
            mesh = cfg[1].data
            mesh.clear_geometry()
            mesh.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 0, 0), (.25, 0, 0),
                              (.25, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3, 4, 5)])
            uv = mesh.uv_layers.get("Atlas") or mesh.uv_layers.new(name="Atlas")
            for loop in mesh.loops:
                x, y = mesh.vertices[loop.vertex_index].co[:2]
                uv.uv[loop.index].vector = ((x+1)/2, (y+1)/2)
            mesh.update()
        fixture19.prepare(scene, cfg)
        if motion:
            def transforms():
                return [(tuple(o.rotation_euler), tuple(o.scale), tuple(o.location)) for o in cfg[1:4]]

            if STACK:
                initial_mesh = [tuple(v.co) for v in cfg[1].data.vertices]
            original_poses = transforms()
            cam = cfg[0]
            initial = tuple(cam.location), scene.frame_current, scene.frame_subframe
            try:
                cases = [measure(root, scene, cfg, side, spec, maps, i)
                         for side in ((32, 48, 64) if WIDTH else (64, 48, 32))
                         for spec in CASES for i in range(len(STEPS))]
                if hasattr(STACK, "optics"):
                    extra["optics"] = STACK.optics(sys.modules[__name__], root, scene, cfg, maps)
                if WIDTH:
                    cases.sort(key=lambda item: -item["side"])
            finally:
                if STACK:
                    for vert, pos in zip(cfg[1].data.vertices, initial_mesh, strict=True):
                        vert.co = pos
                    cfg[1].data.update()
                scene.frame_set(initial[1], subframe=initial[2])
                cam.location = initial[0]
                if hasattr(STACK, "activate"):
                    scene.camera = cam
                for obj, (rotation, scale, location) in zip(cfg[1:4], original_poses):
                    obj.rotation_euler, obj.scale, obj.location = rotation, scale, location
                bpy.context.view_layer.update()
            if STACK:
                check(initial_mesh == [tuple(v.co) for v in cfg[1].data.vertices], "surface restore")
            check(transforms() == original_poses and scene.camera == cam, "panel restore")
            check(initial == (tuple(cam.location), scene.frame_current, scene.frame_subframe), "camera restore")
        else:
            cases = [measure(root, scene, cfg, side, spec, maps)
                     for side in (64, 48, 32) for spec in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    check(all(digest(Path(source)/key) == value for key, value in hashes.items()), "map state")
    calibration = {}
    if WIDTH:
        calibration = dict(lod_digest=digest(Path(os.environ["BLENDERTOOLS_EDGE_LOD"])))
    return dict(**extra, **calibration, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, samples=scene.cycles.samples, device=scene.cycles.device,
                sources=hashes, peak_bytes=peak_bytes(), cases=cases, restored=True)


def main(script, motion=False, tilted=False, surface=False, layered=False, stack=None):
    global bpy, bt, edges, state, peak_bytes, check, digest, success, blend, fixture19, CASES, STEPS, TILTS, TARGETS, POINTS
    global WIDTH, DEVICES, STACK
    STACK = stack
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _atlas_subpixels as edges
    from BlenderTools import _bake_state as state
    from blender_atlas_large import peak_bytes
    from blender_phase_one import check, destination, digest, success
    import blender_atlas_camera as base
    import blender_atlas_filter as fixture
    import blender_atlas_visibility as vis
    import blender_atlas_blend as blend
    import blender_atlas_subpixels as fixture19
    TILTS, TARGETS = {}, {}
    WIDTH, DEVICES = {}, {}
    if layered or stack:
        import json
        if stack:
            from tools.review_atlas_stack import CASES, TILTS, STEPS, TARGETS, POINTS, WIDTH
            if hasattr(stack, "activate"):
                from tools.review_atlas_dynamic import CASES
        else:
            from tools.review_atlas_layers import CASES, TILTS, STEPS, TARGETS, POINTS, WIDTH
        DEVICES = json.loads(Path(os.environ["BLENDERTOOLS_EDGE_LOD"]).read_bytes())
        check(set(DEVICES) == {"HARDWARE", "WARP"} and os.environ.get("BLENDERTOOLS_EDGE_MAPS"), "sources")
        motion = True
    elif surface:
        from tools.review_atlas_surface import CASES, TILTS, STEPS, TARGETS, POINTS
        motion = True
    elif tilted:
        from tools.review_atlas_tilt import CASES, TILTS, STEPS
        motion = True
    elif motion:
        from tools.review_atlas_motion import CASES, STEPS
    else:
        from tools.review_atlas_strata import CASES

    root = destination(script)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    base.bpy = fixture.bpy = vis.bpy = blend.bpy = bpy
    blend.base, blend.vis = base, vis
    blend.state, blend.check = state, check
    receipt = exercise(root, motion)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])


if __name__ == "__main__":
    main(__file__)
