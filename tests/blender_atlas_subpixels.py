"""独立工厂进程。验证亚像素细面、窄孔、有限补采和全屏错位检查。"""

from math import radians
import os
from pathlib import Path
import sys
from time import perf_counter
from unittest.mock import patch


def prepare(scene, cfg):
    cam, obj, panel, _, textures, _ = cfg
    image = textures[0].image
    image.pixels.foreach_set([v for y in range(128) for x in range(128)
                              for v in (0., 0., 0., float(x % 16 != 0))])
    image.update()
    transform = textures[0].inputs[0].links[0].from_node
    transform.inputs["Location"].default_value = (-.65/128, 0., 0.)
    transform.inputs["Rotation"].default_value = (0., 0., 0.)
    transform.inputs["Scale"].default_value = (1., 1., 1.)
    tree = obj.data.materials[0].node_tree
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image, tex.name, tex.extension = image, "Atlas", "REPEAT"
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Atlas"
    mapping = tree.nodes.new("ShaderNodeMapping")
    mapping.inputs["Scale"].default_value = (4.625, .875, 1.)
    mapping.inputs["Rotation"].default_value = (0., 0., radians(15))
    mapping.inputs["Location"].default_value = (.5478515625, -.109375, 0.)
    tree.links.new(uv.outputs[0], mapping.inputs[0])
    tree.links.new(mapping.outputs[0], tex.inputs[0])
    scene.cycles.pixel_filter_type = "BOX"
    scene.cycles.filter_width = 1.
    scene.cycles.samples = 512


def _pack(rows):
    return [[x, y, w, r.get("status") if r else None, r.get("ao") if r else None,
             r.get("normal") if r else None] for (x, y), (_, w, r) in sorted(rows.items()) if w]


def measure(root, scene, cfg, side, threshold, maps):
    obj = cfg[1]
    name = f"{side}_{threshold}"
    params, _ = blend.parameters(cfg, "clip", side, "BASE", 1., "CLIP")
    params["probes"] = [(64+i, 60+j) for i in range(8) for j in range(4)]
    params["texture"] = dict(slot=0, node="Atlas")
    for v, x in zip(obj.data.vertices, (-1, 1, 1, -1), strict=True):
        v.co.x = (.016+.004*x) if not threshold else x
    obj.data.update()
    cfg[2].location.x = 0.
    if threshold:
        params["cutouts"][0]["threshold"] = threshold/100
        cfg[5][-1].inputs[1].default_value = threshold/100
    else:
        cfg[2].location.x = 20.
        params.update(cutouts=[], occluder_uids=[])
    if maps:
        params.update(maps=maps, tolerance=8, normal_tolerance_degrees=5.)
    bpy.context.view_layer.update()
    before = blend.snapshot(scene, cfg)
    runs = []
    for budget in (0, 12*side**2, 64*side**2):
        captured = {}
        describe, compare = edges._describe, edges._compare

        def observe(rows, *args):
            captured["primary"] = rows
            return describe(rows, *args)

        def hold(rows, reference, selected):
            captured["review"] = reference
            captured["selected"] = selected
            return compare(rows, reference, selected)

        options = dict(budget=budget, grid=8, review_grid=2, band=.36)
        with patch.object(edges, "_describe", observe), patch.object(edges, "_compare", hold):
            start = perf_counter()
            data = success(bt.atlas_projection(**params, joint_grid=2, edge_sampling=options))
            seconds = perf_counter()-start
        joint = data["joint"]
        result = joint["edge_sampling"]
        check(result["used"] == 64*result["refined_pixels"] <= budget, "budget")
        check(before == blend.snapshot(scene, cfg), "query state")
        if not budget:
            first = result["review"]
            review = _pack(captured["review"])
            check(abs(result["refined"]["effective_pixels"]-joint["effective_pixels"]) < 1e-8, "zero budget")
        else:
            check(first == result["review"] and review == _pack(captured["review"]), "independent review")
        runs.append(dict(seconds=seconds, data=result, readings=_pack(captured["primary"]),
                         selected=sorted(captured["selected"]), taps=joint["tap_count"]))
    with patch.object(edges, "_describe", observe):
        start = perf_counter()
        uniform = success(bt.atlas_projection(**params, joint_grid=4,
                                              edge_sampling=dict(grid=8, budget=0, review_grid=2, band=.36)))
        elapsed = perf_counter()-start
    info = uniform["joint"]["edge_sampling"]
    check(info["review"] == first and before == blend.snapshot(scene, cfg), "uniform control")
    control = dict(seconds=elapsed, readings=_pack(captured["primary"]), taps=uniform["joint"]["tap_count"])
    folder = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600))
    check(plan["ready"] and before == blend.snapshot(scene, cfg), "preflight state")
    output = success(bt.render_still(plan=plan, timeout=600))
    check(output["restored"] and before == blend.snapshot(scene, cfg), "render state")
    if threshold == 24 and side == 48:
        for change, code in ((dict(timeout=.0001), "TIMEOUT"), (dict(edge_sampling=dict(budget=-1)),
                                                              "INVALID_ARGUMENT")):
            bad = bt.atlas_projection(**(params | dict(joint_grid=2, edge_sampling=options) | change))
            check(not bad["ok"] and bad["error"]["code"] == code and before == blend.snapshot(scene, cfg),
                  "guard state")
        repeat = success(bt.atlas_projection(**params, joint_grid=2, edge_sampling=options))
        check(repeat == data and before == blend.snapshot(scene, cfg), "clean replay after guards")
    print(name, [round(row["seconds"], 3) for row in runs], flush=True)
    return dict(name=name, side=side, threshold=threshold, distance=cfg[0].location.z,
                sha256=digest(folder/"main.png"), runs=runs, uniform=control, review=review, restored=True)


def exercise(root):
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
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Thin geometry and apertures")
        bpy.context.window.scene = scene
        cfg = blend.setup(scene)
        prepare(scene, cfg)
        cases = [measure(root, scene, cfg, side, threshold, maps)
                 for side in (64, 48, 32) for threshold in (24, 56, 88, 0)]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    check(all(digest(Path(source)/key) == value for key, value in hashes.items()), "map state")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, samples=scene.cycles.samples, device=scene.cycles.device,
                sources=hashes, peak_bytes=peak_bytes(), cases=cases, restored=True)


if __name__ == "__main__":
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

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh")
    base.bpy = fixture.bpy = vis.bpy = blend.bpy = bpy
    blend.base, blend.vis = base, vis
    blend.state, blend.check = state, check
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
