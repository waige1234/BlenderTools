"""独立工厂后台。两个斜边的包围盒相交，实际像素间距取决于图像宽高。"""

from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
import sys


LEFT = [(1/8, 1/8), (3/4, 1/8), (1/8, 3/4)]
RIGHT = [(7/8, 7/8), (1/4, 7/8), (7/8, 1/4)]


def triangle(scene, name, coords, image=None, rgb=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    uv = mesh.uv_layers.new(name="Atlas")
    for point, co in zip(uv.uv, coords, strict=True):
        point.vector = co
    if image is not None:
        uv.pin_ensure().data[0].value = True
        mesh.materials.append(atlas.material(name, image, rgb))
    mesh.update()
    return obj


def snapshot(ids, image):
    objects = {obj.session_uid: obj for obj in bpy.context.view_layer.objects}
    return ([state.source(i) for i in ids], state.selection(), tuple(image.pixels),
            [[tuple(loop.vector) for loop in objects[i].data.uv_layers["Atlas"].uv] for i in ids],
            [sorted((v.session_uid, v.users) for v in group) for group in
             (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials)])


def bake(root, request):
    reply = success(bt.bake(plan=request, timeout=180))
    check(reply["restored"] and reply["delivered"] == ["sloped.png"], "delivery")
    report = reply["atlas"]["edge_check"]
    check(report["complete"] and report["status"] == "PASS" and report["contaminated_pixels"] == 0, report)
    path = root/"sloped.png"
    profile = report["profile"]
    with (root/"sloped.profile.json").open("x", encoding="utf8") as f:
        json.dump(profile, f, allow_nan=False)
    again = success(bt.atlas_edges(path=str(path), profile=profile, timeout=120))
    check(again["status"] == "PASS" and again["checked_pixels"] == reply["atlas"]["padding"]["padded_pixels"]
          and again["checked_pixels"] > 0, again)
    colors = padding.pixels(path, 64)
    red, green = [255, 0, 0], [0, 255, 0]
    for i, rgb in enumerate(colors):
        side = i%64 + i//64
        check(rgb == [0, 0, 0] or (side < 63 and rgb == red) or (side > 63 and rgb == green), (i, rgb))
    check(colors[12*64+12] == red and colors[51*64+51] == green, "missing core colors")
    return dict(png=path.name, profile="sloped.profile.json", sha256=sha256(path.read_bytes()).hexdigest(),
                red=colors.count(red), green=colors.count(green),
                checked_pixels=again["checked_pixels"], contaminated_pixels=again["contaminated_pixels"])


def exercise(root, scene, width, height, p, deliver=False):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    image = bpy.data.images.new("AtlasTarget", width, height, alpha=False)
    image.pixels[0] = .75
    a = triangle(scene, "A", LEFT, image, (1., 0., 0.))
    b = triangle(scene, "B", RIGHT, image, (0., 1., 0.))
    layer = bpy.context.view_layer
    layer.objects.active = a
    a.select_set(True)
    layer.update()
    ids = [a.session_uid, b.session_uid]
    before = snapshot(ids, image)
    size = [width, height]
    plan = success(bt.plan_uv_pack(object_uids=ids, layer="Atlas", image_size=size, margin_px=p, timeout=90))
    file = "sloped.png" if deliver else f"check{width}_{height}_{p}.png"
    request = success(bt.plan_bake_execution(object_uids=ids, uv_layer="Atlas", output_dir=str(root),
                                             filenames=[file], margin_px=p, timeout=120))
    # 两条边是 u+v=7/8 和 u+v=9/8。像素沿对角移动 d，和的增量为 d/w+d/h。
    distance = .25*width*height/(width+height)
    approved = distance >= 2*p
    check(request["ready"] == approved and plan["pinned_islands"] == 2, request["blockers"])
    check(plan["status"] == ("NO_CHANGE" if approved else "BLOCKED"), plan["blockers"])
    for row in (plan["pixel_before"], request["report"]["atlas"]["margin_check"]):
        check(row["complete"] and row["refined_pairs"] == 1 and row["cleared_pairs"] == int(approved)
              and row["box_min_gap_px"] == 0 and isclose(row["min_gap_px"], distance, abs_tol=1e-12), row)
    if not approved:
        check("ATLAS_MARGIN_CONFLICT" in request["blockers"] and "PROTECTED_MARGIN" in plan["blockers"],
              request["blockers"])
        check(not (root/file).exists(), "blocked preflight wrote output")
    check(before == snapshot(ids, image), "preflight side effects")
    result = dict(size=size, margin_px=p, gap=plan["pixel_before"]["min_gap_px"], approved=approved)
    if deliver:
        result["bake"] = bake(root, request)
        check(before == snapshot(ids, image), "readback or bake changed source")
    return result


def restore_case(scene):
    # 第三件起初压住第一件，允许它移动，但两件固定岛的盒冲突必须通过精确复核。
    image = bpy.data.images.new("PackTarget", 256, 256, alpha=False)
    a = triangle(scene, "FixedA", LEFT, image, (1., 0., 0.))
    b = triangle(scene, "FixedB", RIGHT, image, (0., 1., 0.))
    c = triangle(scene, "Free", [(1/8, 1/8), (3/16, 1/8), (1/8, 3/16)])
    layer = bpy.context.view_layer
    layer.objects.active = a
    a.select_set(True)
    layer.update()
    ids = [a.session_uid, b.session_uid, c.session_uid]
    before = snapshot(ids, image)
    plan = success(bt.plan_uv_pack(object_uids=ids, layer="Atlas", image_size=[256, 256],
                                   margin_px=3, timeout=90))
    check(plan["ready"] and plan["changed_objects"] == 1 and plan["pixel_after"]["cleared_pairs"] == 1,
          plan["blockers"])
    preview = success(bt.model(plan=plan, timeout=90))
    check(preview["restored"] and before == snapshot(ids, image), "preview mismatch")
    result = success(bt.model(plan=json.loads(json.dumps(plan)), keep=True, timeout=90))
    try:
        actual = snapshot(ids, image)
        check(actual[3][:2] == before[3][:2] and actual[3][2] != before[3][2]
              and result["pixel_after"]["status"] == "PASS" and result["after"]["unexpected"] == 0, "movement")
    finally:
        check(success(bt.restore_model(token=result["recovery"], timeout=90))["restored"], "restore")
    check(before == snapshot(ids, image), "restored source mismatch")


def run(root):
    initial = bpy.context.scene
    cases = []
    try:
        for width, height, radius in ((32, 32, 3), (64, 32, 3), (64, 32, 2), (64, 64, 3)):
            scene = bpy.data.scenes.new("Diagonal")
            bpy.context.window.scene = scene
            cases.append(exercise(root, scene, width, height, radius, deliver=width == height == 64))
        scene = bpy.data.scenes.new("Packing")
        bpy.context.window.scene = scene
        restore_case(scene)
    finally:
        bpy.context.window.scene = initial
    check(bpy.context.scene == initial and not bpy.data.filepath, "original context")
    report = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  cases=cases, blocked=sum(not row["approved"] for row in cases), restored=True,
                  preview_restored=True, bake=cases[-1]["bake"])
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False, indent=2)
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, success
    import blender_atlas_bake as atlas
    import blender_atlas_padding as padding

    atlas.bpy = padding.bpy = bpy
    padding.check = check
    run(destination(__file__))
