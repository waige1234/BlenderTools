"""独立工厂后台，比较两个遮罩逐层估算与同一子位置合成的真实透光量。"""

from math import floor
import os
from pathlib import Path
import sys
from time import perf_counter


CASES = [(f"{side}_trilinear", side, "TRILINEAR") for side in (64, 48, 32)]
CASES += [("48_base", 48, "BASE"), ("48_nearest_mip", 48, "NEAREST_MIP")]
CASES += [(name, 48, "TRILINEAR") for name in
          ("shift", "mixed", "transparent", "silhouette", "stagger", "reverse", "single")]


def _settings(config, name, side, sampling):
    cam, target, panel, extra, textures, original = config
    opacity = 0. if name == "silhouette" else .7
    mode = "BLEND" if name == "transparent" else "CLIP"
    other = "BLEND" if name == "mixed" else mode
    params, lod = blend.parameters(config, "stack", side, sampling, opacity, mode)
    # 目标、后层、前层距相机分别为 d、d/2、d/4。两层投影尺寸相同。
    stagger = name in ("stagger", "reverse")
    target.location.xy = (.54/side, -.46/side) if stagger or name == "silhouette" else (0., 0.)
    extra.location.xy = (3.27*.5/side, -2.23*.5/side) if stagger else (0., 0.)
    tree = extra.data.materials[0].node_tree
    mix, low, high, gain, clip = [tree.nodes[n.name] for n in original]
    tree.nodes["Mask"].inputs[0].links[0].from_node.inputs["Location"].default_value[0] = (
        .15625 if name == "shift" else .125)
    for i, node in enumerate((low, high)):
        index = floor(lod)+i
        tree.links.new(tree.nodes[textures[index].name].outputs["Alpha"], node.inputs[0])
        node.inputs[1].default_value = original[i+1].inputs[1].default_value
    gain.inputs[1].default_value = 0. if name == "single" else opacity
    tree.links.new((clip if other == "CLIP" else gain).outputs[0], mix.inputs[0])
    params["cutouts"][1] = dict(params["cutouts"][0], uid=extra.session_uid,
                                opacity=0. if name == "single" else opacity, mode=other)
    if name == "reverse":
        params["occluder_uids"].reverse()
    start = 64-side//2
    params["probes"] = (*vis.POINTS[:-4], (start, start-1), (start+side, start-1),
                        (start+side, 67), (64, start-1))
    bpy.context.view_layer.update()
    return params, lod


def measure(root, scene, config, name, side, sampling):
    args, lod = _settings(config, name, side, sampling)
    separate = [dict(r, coverage_grid=4) if r["mode"] == "CLIP" else r for r in args["cutouts"]]
    before = blend.snapshot(scene, config)
    runs = {}
    for key, changes in (("center", {}), ("independent", dict(cutouts=separate)), ("joint", dict(joint_grid=4))):
        start = perf_counter()
        query = success(bt.atlas_projection(**dict(args, **changes)))
        runs[key] = dict(query=query, query_s=perf_counter()-start)
        check(before == blend.snapshot(scene, config), "query changed scene")
    folder = root/name
    plan = success(bt.plan_render_still(scene_uid=scene.session_uid, output_dir=str(folder), timeout=600))
    check(plan["ready"] and before == blend.snapshot(scene, config), "preflight state")
    start = perf_counter()
    output = success(bt.render_still(plan=plan, timeout=600))
    render_s = perf_counter()-start
    check(output["restored"] and before == blend.snapshot(scene, config), "render state")
    image = fixture.load_image(folder/"main.png")
    try:
        check(tuple(image.size) == (128, 128), "image dimensions")
        pixels = fixture.rgb(image)
    finally:
        check(not image.users, "readback owner")
        bpy.data.images.remove(image, do_unlink=False)
    again = success(bt.atlas_projection(**args))
    check(again == runs["center"]["query"] and before == blend.snapshot(scene, config), "readback state")
    return dict(name=name, side=side, sampling=sampling, distance=config[0].location.z, shader_lod=lod,
                queries=runs, points=args["probes"], rgb=[pixels[y*128+x] for x, y in args["probes"]],
                sha256=digest(folder/"main.png"), render_s=render_s, peak_bytes=peak_bytes(), restored=True)


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Joint coverage")
        bpy.context.window.scene = scene
        config = blend.setup(scene)
        # 独立材质共享同一组图像，可调第二层偏移和阈值。
        config[3].data.materials[0] = config[2].data.materials[0].copy()
        scene.cycles.pixel_filter_type = "BOX"
        scene.cycles.filter_width = 1.
        scene.cycles.samples = 256
        cases = [measure(root, scene, config, *case) for case in CASES]
    finally:
        bpy.context.window.scene = original
        bpy.context.view_layer.update()
    check(bpy.context.scene == original and state.selection() == baseline and not bpy.data.filepath,
          "factory scene restore")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                filter=scene.cycles.pixel_filter_type, filter_width=scene.cycles.filter_width,
                samples=scene.cycles.samples, device=scene.cycles.device, image_size=[128, 128],
                target_uid=config[1].session_uid, panel_uid=config[2].session_uid, extra_uid=config[3].session_uid,
                layer_uids=[node.image.session_uid for node in config[4]], peak_bytes=peak_bytes(),
                cases=cases, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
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
