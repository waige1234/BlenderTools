"""在独立工厂进程验证固定岛、自动排布、共享图集投射和整组恢复。"""

import json
import os
from pathlib import Path
import sys


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 16
    scene.cycles.device = "CPU"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    mat = bpy.data.materials.new("Two panels")
    image = bpy.data.images.new("Target", 32, 32, alpha=False)
    image.pixels[0] = .625
    node = mat.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    mat.node_tree.nodes.active = node
    low = []
    for index in range(2):
        obj = fixture.asset(scene, f"Panel{index}", [(index, 0), (index + 1, 0)])
        obj.data.materials.append(mat)
        uv = obj.data.uv_layers.new(name="Atlas")
        for loop in obj.data.loops:
            x, y, _ = obj.data.vertices[loop.vertex_index].co
            uv.uv[loop.index].vector = (.0625 + (x - index)*.375, .0625 + y*.375)
        if not index:
            pin = uv.pin_ensure()
            pin.data[0].value = True
            pin_name = pin.name
        obj.data.update()
        low.append(obj)
    high = fixture.asset(scene, "Ridge", [(0, .1), (1, .4), (2, .1)])
    high.modifiers.new("Triangles", "TRIANGULATE")
    layer = bpy.context.view_layer
    layer.objects.active = low[0]
    low[0].select_set(True)
    layer.update()
    ids = [obj.session_uid for obj in low]

    def uv_coords(obj):
        return [tuple(row.vector) for row in obj.data.uv_layers["Atlas"].uv]

    def snapshot():
        return (layer.objects.active.session_uid, sorted(o.session_uid for o in bpy.context.selected_objects),
                [(obj.data.session_uid, uv_coords(obj)) for obj in low],
                tuple(image.pixels), node.image.session_uid,
                [sorted((item.session_uid, item.users) for item in items)
                 for items in (bpy.data.scenes, bpy.data.objects, bpy.data.meshes,
                               bpy.data.materials, bpy.data.images)])

    def cross():
        return [success(bt.uv_overlaps(object_uids=ids, layer="Atlas", source=mode))["status"]
                for mode in ("ORIGINAL", "EVALUATED")]

    def request():
        return success(bt.plan_bake_execution(
            object_uids=ids, uv_layer="Atlas", output_dir=str(root), filenames=["atlas.png"],
            source_uids=[high.session_uid], bake_type="NORMAL", geometry_source="EVALUATED",
            cage_extrusion=.5, max_ray_distance=1., timeout=90))

    base = snapshot()
    initial = cross()
    check(all(x != "PASS" for x in initial), initial)
    check(not request()["ready"], "overlap should stop atlas baking")
    opts = dict(object_uids=ids, layer="Atlas", margin=.03125)
    lock = success(bt.plan_uv_pack(**opts, allow_pairs=[[[uid, 0] for uid in ids]]))
    check(lock["status"] == "NO_CHANGE", lock)
    pack = success(bt.plan_uv_pack(**opts))
    check(pack["ready"] and snapshot() == base, pack)
    held = success(bt.model(plan=pack, keep=True, timeout=60))
    try:
        packed = snapshot()
        check(uv_coords(low[0]) == base[2][0][1] and uv_coords(low[1]) != base[2][1][1], "isolation")
        check(low[0].data.attributes[pin_name].data[0].value, "pin lost")
        clear = cross()
        check(clear == ["PASS", "PASS"], clear)
        plan = request()
        check(plan["ready"], plan)
        receipt = success(bt.bake(plan=plan, timeout=120))
        check(receipt["restored"] and snapshot() == packed, "bake side effects")
        raw = fixture.pixels(root/"atlas.png")
        samples = []
        for obj in low:
            coords = uv_coords(obj)
            x, y = [int(32*sum(axis)/len(coords)) for axis in zip(*coords)]
            i = (32*y+x)*4
            samples.append(dict(x=x, y=y, rgb=raw[i:i+3]))
        check(samples[0]["rgb"][0] < 110 and samples[1]["rgb"][0] > 145
              and all(s["rgb"][2] > 220 for s in samples), samples)
        digest_before = digest(root/"atlas.png")
    finally:
        undo = success(bt.restore_model(token=held["recovery"], timeout=60))
        check(undo["restored"] and set(undo["object_uids"]) == set(ids), undo)
    check(snapshot() == base and cross() == initial, "restore original UV and ownership")
    check(digest(root/"atlas.png") == digest_before, "delivery changed on UV restoration")
    return dict(samples=samples, atlas=receipt["atlas"], sha256=digest_before,
                cross=[initial, clear, cross()], restored=True)


if __name__ == "__main__":
    import bpy

    here = Path(__file__).resolve()
    sys.path[:0] = [str(here.parents[1]), str(here.parent)]
    import BlenderTools as bt
    import blender_projection as fixture
    from blender_phase_one import check, destination, digest, success

    root = destination(__file__)
    check(bpy.context.mode == "OBJECT" and bpy.context.active_object.type == "MESH"
          and bpy.context.active_object.data.users == 1 and len(bpy.context.selected_objects) == 1,
          "factory context required")
    fixture.bpy, fixture.check = bpy, check
    original = bpy.context.window.scene
    scene = bpy.data.scenes.new("Shared atlas")
    bpy.context.window.scene = scene
    try:
        data = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    data.update(pid=os.getpid(), build=bpy.app.build_hash.decode())
    (root/"receipt.json").write_text(json.dumps(data, allow_nan=False), encoding="utf8")
