"""隔离后台。双目标求值投射，复读两档分辨率下的法线和遮蔽。"""

from array import array
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


def regions(path, n, kind):
    """逐区读回 32 × 32 样本。AO 按区求和，避免用单个随机样本判断明暗。"""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(tuple(image.size) == (n, n), "projection size")
        pixels = array("f", [0])*len(image.pixels)
        image.pixels.foreach_get(pixels)
    finally:
        check(image.users == 0, "projection readback in use")
        bpy.data.images.remove(image, do_unlink=False)
    w = n//2-25
    a, b = 16+w//4, 16+3*w//4
    sums = []
    for center in (a, b, n-1-b, n-1-a):
        rgb = [0, 0, 0]
        for y in range(n//2-16, n//2+16):
            for x in range(center-16, center+16):
                for channel in range(3):
                    rgb[channel] += round(255*pixels[4*(y*n+x)+channel])
        sums.append(rgb)
    if kind == "NORMAL":
        check(sums[1][0] > 200*1024 and sums[2][0] < 55*1024
              and min(sums[i][2] for i in (0, 3)) > 250*1024, sums)
    else:
        check(min(sums[i][0] for i in (0, 3)) > max(sums[i][0] for i in (1, 2))+20*1024, sums)
    return sums


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 4
    scene.cycles.seed = 0
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    a = sample.asset(scene, "Left", [(0, 0), (.5, 0)])
    b = sample.asset(scene, "Right", [(.5, 0), (1, 0)])
    high = sample.asset(scene, "Channel", [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)])
    bevel = high.modifiers.new("Bevel", "BEVEL")
    bevel.width, bevel.segments, bevel.limit_method = .06, 4, "ANGLE"
    for obj in (a, b):
        obj.data.materials.append(atlas.material(obj.name, None, (0., 0., 0.)))
        obj.data.uv_layers.new(name="Atlas")
        obj.modifiers.new("Triangles", "TRIANGULATE")
        obj.select_set(True)
    layer = bpy.context.view_layer
    layer.objects.active = a
    ids = [a.session_uid, b.session_uid]

    def snapshot():
        return (state.selection(), [state._object(obj) for obj in (a, b, high)],
                [geometry._input(obj) for obj in (a, b, high)],
                [state._material(obj.data.materials[0]) for obj in (a, b)],
                state._image(bpy, image, [4*n*n]),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    rows, image = [], None
    for n in (1024, 2048):
        old = image
        image = bpy.data.images.new("Shared", n, n, alpha=False)
        image.pixels[0] = .75
        for obj in (a, b):
            obj.data.materials[0].node_tree.nodes.active.image = image
            lo, hi = (16, n//2-9) if obj == a else (n//2+9, n-16)
            uv = obj.data.uv_layers["Atlas"]
            for loop in obj.data.loops:
                x, y = obj.data.vertices[loop.vertex_index].co[:2]
                right = x > (.25 if obj == a else .75)
                uv.uv[loop.index].vector = ((hi if right else lo)/n, (n-16 if y else 16)/n)
            obj.data.update()
        if old is not None:
            check(old.users == 0 and bpy.data.images.get(old.name) == old, "shared image in use")
            bpy.data.images.remove(old, do_unlink=False)
        layer.update()
        before = snapshot()
        for kind in ("NORMAL", "AO"):
            stem = kind.lower()+str(n)
            name, profile = stem+".png", stem+".profile.json"
            start = perf_counter()
            p = success(bt.plan_bake_execution(
                object_uids=ids, output_dir=str(root), filenames=[name], uv_layer="Atlas",
                bake_type=kind, margin_px=8, source_uids=[high.session_uid], geometry_source="EVALUATED",
                cage_extrusion=.5, max_ray_distance=1., timeout=900))
            plan_seconds = perf_counter()-start
            check(p["ready"], p["blockers"])
            check(snapshot() == before, "preflight changed source")
            stale = None
            if n == 2048:
                if kind == "NORMAL":
                    stale, saved = "bevel_width", bevel.width
                    bevel.width = .04
                    layer.update()
                    failure(bt.bake(plan=p, timeout=900), "STALE_PLAN")
                    check(abs(bevel.width-.04) < 1e-6, "changed high mesh overwritten")
                    bevel.width = saved
                else:
                    index = len(image.pixels)-4
                    stale, saved = "last_pixel", image.pixels[index]
                    image.pixels[index] = .25
                    failure(bt.bake(plan=p, timeout=900), "STALE_PLAN")
                    check(abs(image.pixels[index]-.25) < .005, "changed original overwritten")
                    image.pixels[index] = saved
                layer.update()
                check(not (root/name).exists() and snapshot() == before, "stale plan or cleanup")
            start, cpu = perf_counter(), process_time()
            result = success(bt.bake(plan=p, timeout=900))
            elapsed, cpu_seconds = perf_counter()-start, process_time()-cpu
            peak = peak_bytes()
            check(result["restored"] and result["delivered"] == [name], "delivery")
            coverage = result["atlas"]
            core = (n//2-25)*(n-32)
            grown = (n//2-9)*(n-16)-core
            edge = coverage["edge_check"]
            check([m["pixels"] for m in coverage["members"]] == [core, core] and
                  coverage["uncovered"] == n*n-2*core and coverage["padding"]["padded_pixels"] == 2*grown
                  and edge["complete"] and edge["status"] == "PASS" and not edge["contaminated_pixels"]
                  and edge["checked_pixels"] == 2*grown, "coverage or padding")
            with (root/profile).open("x", encoding="utf8") as stream:
                json.dump(edge["profile"], stream, allow_nan=False)
            digest = sha256((root/name).read_bytes()).hexdigest()
            check(digest == edge["png_sha256"], "PNG changed during delivery")
            sums = regions(root/name, n, kind)
            check(snapshot() == before, "source, selection, user count or temporary data changed")
            row = dict(size=n, margin_px=8, bake_type=kind, file=name, profile=profile, restored=True,
                       stale=stale, core_pixels=2*core, padded_pixels=2*grown, remaining=n*n-2*(core+grown),
                       plan_seconds=plan_seconds, bake_seconds=elapsed, cpu_seconds=cpu_seconds,
                       peak_rss_bytes=peak, png_sha256=digest, rgb_sums=sums)
            rows.append(row)
            print(json.dumps(row, allow_nan=False), flush=True)
    return rows


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state, _projection_geometry as geometry
    from blender_phase_one import check, destination, failure, success
    from blender_atlas_large import peak_bytes
    import blender_projection as sample
    import blender_atlas_bake as atlas
    sample.bpy, sample.check, atlas.bpy = bpy, check, bpy
    root = destination(__file__)
    initial = bpy.context.scene
    scene = bpy.data.scenes.new("Projection atlas")
    bpy.context.window.scene = scene
    try:
        rows = exercise(root, scene)
    finally:
        bpy.context.window.scene = initial
    check(bpy.context.scene == initial and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), restored=True, results=rows,
                       peak_rss_bytes=peak_bytes(), stale=True, device="CPU", samples=4), stream, allow_nan=False)
