"""工厂后台复测遮罩裁切。Cycles BOX 积分与相机中心、4×4 及 8×8 覆盖率对照。"""

import os
from pathlib import Path
import sys
from time import perf_counter


CASES = [(f"{side}_{m.lower()}", side, m, .7, "CLIP")
         for side in (64, 48, 32) for m in ("BASE", "NEAREST_MIP", "TRILINEAR")]
CASES += [("weak", 48, "TRILINEAR", .65, "CLIP"), ("dense", 48, "TRILINEAR", .95, "CLIP"),
          ("clear", 48, "TRILINEAR", .35, "CLIP")]


def measure(root, scene, config, spec):
    # 中心查询、渲染预检、独立输出及渲染后复查均沿用同一套透明遮罩样例。
    params, _ = blend.parameters(config, *spec)
    row = blend.measure(root, scene, config, *spec)
    before = blend.snapshot(scene, config)
    grids = {}
    for n in (4, 8):
        rule = dict(params["cutouts"][0], coverage_grid=n, coverage_width=1.)
        start = perf_counter()
        result = success(bt.atlas_projection(**dict(params, cutouts=[rule])))
        grids[str(n)] = dict(query=result, query_s=perf_counter()-start)
        check(blend.snapshot(scene, config) == before, "coverage changed scene")
    row.update(grids=grids, peak_bytes=peak_bytes())
    return row


def exercise(root):
    original, baseline = bpy.context.scene, state.selection()
    try:
        scene = bpy.data.scenes.new("Cutout coverage")
        bpy.context.window.scene = scene
        config = blend.setup(scene)
        scene.cycles.pixel_filter_type = "BOX"
        scene.cycles.filter_width = 1.
        scene.cycles.samples = 256
        cases = [measure(root, scene, config, spec) for spec in CASES]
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
    blend.base, blend.fixture, blend.vis = base, fixture, vis
    blend.bt, blend.state, blend.peak_bytes = bt, state, peak_bytes
    blend.check, blend.digest, blend.success = check, digest, success
    receipt = exercise(root)
    fixture.save(root/"receipt.json", receipt)
    print(receipt["pid"], receipt["build"], receipt["restored"])
