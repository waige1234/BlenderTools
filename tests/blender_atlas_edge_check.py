"""工厂后台把同一对 UV 从重叠排到单图集，并在暂存前模拟一次跨件污染。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def run(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 8
    scene.cycles.device = "CPU"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Target", 32, 16, alpha=False)
    image.pixels[0] = .75
    panels = [asset.asset(scene, name, [(i, 0), (i+1, 0)]) for i, name in enumerate(("Red", "Green"))]
    for index, obj in enumerate(panels):
        rgb = (1., 0., 0.) if not index else (0., 1., 0.)
        obj.data.materials.append(material.material(obj.name, image, rgb))
        uv = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y = obj.data.vertices[loop.vertex_index].co[:2]
            uv.uv[loop.index].vector = (.25+(x-index)*.25, .25+y*.25)
        if not index:
            uv.pin_ensure().data[0].value = True
        obj.data.update()
    view = bpy.context.view_layer
    view.objects.active = panels[0]
    panels[0].select_set(True)
    view.update()
    ids = [o.session_uid for o in panels]

    def snapshot():
        return ([state.source(uid) for uid in ids], state.selection(), tuple(image.pixels),
                [sorted((v.session_uid, v.users) for v in group) for group in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials)])

    def plan(name):
        return success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[name],
                                               uv_layer="Atlas", margin_px=2, timeout=120))

    before = snapshot()
    check(not plan("overlap.png")["ready"], "overlap accepted")
    layout = success(bt.plan_uv_pack(object_uids=ids, layer="Atlas", image_size=[32, 16],
                                     margin_px=2, timeout=120))
    check(layout["ready"] and layout["pinned_islands"] == 1 and before == snapshot(), layout)
    held = success(bt.model(plan=layout, keep=True, timeout=120))
    try:
        packed = snapshot()
        check(before != packed and packed[0][0] == before[0][0], "pinned member changed")
        request = plan("clean.png")
        check(request["ready"], request)
        baked = success(bt.bake(plan=request, timeout=120))
        check(baked["restored"] and packed == snapshot(), "bake restoration")
        data = baked["atlas"]
        clean = data["edge_check"]
        check(clean["checked_pixels"] == data["padding"]["padded_pixels"] == 128, data)
        check([r["pixels"] for r in data["members"]] == [32, 32], data)
        profile = json.loads(json.dumps(clean["profile"]))

        def scan(path, tolerance=0):
            return success(bt.atlas_edges(path=str(path), profile=profile, tolerance=tolerance, timeout=120))

        good = scan(root/"clean.png")
        check(good["status"] == "PASS" and not good["file_changed"] and not good["core_changed"], good)
        original = margin.pad_atlas
        bad_index = 4*32+7  # 红块左侧第一列边距，坐标从左下起。

        def contaminate(result, owners, width, height, margin_px):
            row = original(result, owners, width, height, margin_px)
            other = owners.index(2)
            check(not owners[bad_index] and result[4*bad_index] == 1, "edge placement")
            result[4*bad_index:4*bad_index+4] = result[4*other:4*other+4]
            return row

        captured = []
        inspect = margin.inspect_stage

        def observe(path, *args):
            captured.append(path.read_bytes())
            return inspect(path, *args)

        request = plan("blocked.png")
        check(request["ready"], request)
        with patch.object(margin, "pad_atlas", contaminate), patch.object(margin, "inspect_stage", observe):
            failed = bt.bake(plan=request, timeout=120)
        check(not failed["ok"] and failed["error"]["code"] == "ATLAS_EDGE_CONTAMINATION", failed)
        details = failed["error"]["details"]
        check(details["restored"] and not details.get("resume") and not details["delivered"]
              and not (root/"blocked.png").exists() and snapshot() == packed, failed)
        # 保留本次合成故障的原始字节供离线反例检查，不使用被拒的交付文件名。
        with (root/"witness.png").open("xb") as stream:
            stream.write(captured[0])
        bad = scan(root/"witness.png")
        check(bad["status"] == "FAIL" and bad["contaminated_pixels"] == 1
              and bad["items"][0]["pixel"] == [7, 4] and bad["file_changed"] and not bad["core_changed"], bad)
        check(snapshot() == packed and scan(root/"clean.png") == good, "postflight changed scene or PNG")
    finally:
        undo = success(bt.restore_model(token=held["recovery"], timeout=120))
        check(undo["restored"] and snapshot() == before, "UV restoration")
    check(not plan("again.png")["ready"] and scan(root/"clean.png") == good, "restored UV or delivered image")
    return dict(profile=profile, clean=good, witness=bad, padding=data["padding"], rejected=True,
                restored=True, pid=os.getpid(), build=bpy.app.build_hash.decode())


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, success
    import BlenderTools as bt
    from BlenderTools import _atlas_margin as margin, _bake_state as state
    import blender_projection as asset
    import blender_atlas_bake as material

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "fresh factory mesh required")
    original = bpy.context.scene
    asset.bpy = material.bpy = bpy
    scene = bpy.data.scenes.new("Protected atlas")
    bpy.context.window.scene = scene
    try:
        report = run(root, scene)
    finally:
        bpy.context.window.scene = original
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False, indent=2)
