"""工厂后台。第一件两座近岛各用一种发光材质，第二件使用第三色。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


WIDTH, HEIGHT = 64, 32
BOXES = [(4, 22), (24, 42), (48, 60)]
PALETTE = [[0, 0, 0], [255, 0, 0], [0, 255, 0], [0, 0, 255]]


def member(scene, name, image, indices):
    vertices, faces, slots = [], [], []
    mesh = bpy.data.meshes.new(name)
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    for slot, index in enumerate(indices):
        a, b = BOXES[index]
        i = len(vertices)
        vertices.extend([(a, 6, 0), (b, 6, 0), (b, 27, 0), (a, 27, 0)])
        # 第一岛跨两个面，第二岛的编号应为 2。
        faces.extend([(i, i+1, i+2), (i, i+2, i+3)] if index == 0 else [(i, i+1, i+2, i+3)])
        slots.extend([slot] * (len(faces)-len(slots)))
        rgb = tuple(value / 255 for value in PALETTE[index+1])
        mesh.materials.append(sample.material(name, image, rgb))
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new(name="Atlas")
    for face, slot in zip(mesh.polygons, slots, strict=True):
        face.material_index = slot
    for loop in mesh.loops:
        x, y = vertices[loop.vertex_index][:2]
        uv.uv[loop.index].vector = (x/WIDTH, y/HEIGHT)
    mesh.update()
    return obj


def expected(x, y, margin=0):
    if 6-margin <= y < 27+margin:
        for i, (a, b) in enumerate(BOXES, 1):
            if a-margin <= x < b+margin:
                return i
    return 0


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("Shared", WIDTH, HEIGHT, alpha=False)
    image.pixels[0] = .75
    a = member(scene, "Pair", image, [0, 1])
    b = member(scene, "Other", image, [2])
    layer = bpy.context.view_layer
    layer.objects.active = a
    a.select_set(True)
    layer.update()
    ids = [a.session_uid, b.session_uid]

    def snapshot():
        return ([state.source(uid, atlas=True) for uid in ids], state.selection(), tuple(image.pixels),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    before = snapshot()

    def bake(name, margin, complete=True):
        path = root/(name+".png")
        request = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas", output_dir=str(root),
                                                  filenames=[path.name], margin_px=margin, timeout=120))
        check(request["ready"] and snapshot() == before, request["blockers"])
        reply = success(bt.bake(plan=json.loads(json.dumps(request)), timeout=180))
        check(reply["restored"] and reply["delivered"] == [path.name] and snapshot() == before, "delivery")
        report = reply["atlas"]
        basic = report["edge_check"]["profile"] if margin else report["profile"]
        owners, w, h, p = edges._unpack(basic, allow_zero=True)
        check((w, h, p) == (WIDTH, HEIGHT, margin), basic)
        if margin:
            again = success(bt.atlas_edges(path=str(path), profile=basic, timeout=90))
            check(again["status"] == "PASS" and again["checked_pixels"] > 0, again)
        pixels, digest = edges._pixels(path, w, h)
        for i in range(w*h):
            x, y = i%w, i//w
            check(owners[i] == [0, 1, 1, 2][expected(x, y)], (x, y, owners[i]))
            rgb = list(pixels[3*i:3*i+3])
            check(rgb == PALETTE[expected(x, y, p)], (x, y, rgb))
        check(snapshot() == before and "islands" not in basic, "readback or profile changed")
        status = report["island_check"]
        if not complete:
            check(not status["complete"] and "island_profile" not in report, status)
            return dict(png=path.name, sha256=digest, reason=status["reason"])
        check(status["complete"] and status["status"] == "PASS" and status["island_count"] == 3, status)
        profile = report["island_profile"]
        check({k: v for k, v in profile.items() if k != "islands"} == basic, "base mismatch")
        labels, mapping = islands.decode_islands(json.loads(json.dumps(profile)), owners)
        check(mapping == [[1, 0], [1, 2], [2, 0]], mapping)
        check(all(label == expected(i%w, i//w) for i, label in enumerate(labels)), "core labels")
        file = root/(name+".profile.json")
        with file.open("x", encoding="utf8") as stream:
            json.dump(profile, stream, allow_nan=False)
        return dict(png=path.name, profile=file.name, sha256=digest, mapping=mapping,
                    core_pixels=[labels.count(i) for i in (1, 2, 3)], checked_rgb=w*h)

    regular = bake("islands", 1)
    zero = bake("zero", 0)
    with patch.object(islands, "_MAX_ROWS", 1):
        limited = bake("limited", 1, False)
    check(limited["reason"] == "ROW_BUDGET" and limited["sha256"] == regular["sha256"], limited)
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                restored=snapshot() == before, regular=regular, zero=zero, limited=limited)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _atlas_edges as edges, _atlas_islands as islands, _bake_state as state
    from blender_phase_one import check, destination, success
    import blender_atlas_bake as sample

    sample.bpy = bpy
    root = destination(__file__)
    original = bpy.context.scene
    scene = bpy.data.scenes.new("Islands")
    bpy.context.window.scene = scene
    try:
        report = exercise(root, scene)
    finally:
        bpy.context.window.scene = original
    check(report["restored"] and bpy.context.scene == original and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False, indent=2)
    print(json.dumps(report), flush=True)
