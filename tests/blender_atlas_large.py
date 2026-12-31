"""在工厂后台用固定的双对象场景验证图集像素、恢复与进程开销。"""

from array import array
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import perf_counter, process_time


def peak_bytes():
    """同一进程从启动至今的驻留内存峰值。"""
    if os.name != "nt":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    import ctypes

    class Counters(ctypes.Structure):
        _fields_ = ([("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] +
                    [(field, ctypes.c_size_t) for field in
                     ("peak", "current", "peak_paged", "paged", "peak_nonpaged", "nonpaged",
                      "pagefile", "peak_pagefile")])

    info = Counters()
    info.cb = ctypes.sizeof(info)
    get_info = ctypes.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get_info.argtypes = (ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_uint32)
    if not get_info(ctypes.c_void_p(-1), ctypes.byref(info), info.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return info.peak


def verify_png(path, size, pad):
    # 原 UV 的外边距为 16 像素，左右矩形间隔为 18 像素。按预期坐标生成逐行摘要。
    border, half_gap = 16-pad, 9-pad
    width = size//2 - border - half_gap
    black = array("f", [0., 0., 0., 1.])
    red = array("f", [1., 0., 0., 1.])
    green = array("f", [0., 1., 0., 1.])
    blank = black*size
    row = black*border + red*width + black*(2*half_gap) + green*width + black*border
    expected = sha256()
    for y in range(size):
        expected.update(row if border <= y < size-border else blank)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"
        check(tuple(image.size) == (size, size), "image size")
        data = array("f", [0])*len(image.pixels)
        image.pixels.foreach_get(data)
        check(sha256(data).digest() == expected.digest(), "unexpected image pixels")
    finally:
        check(image.users == 0, "readback in use")
        bpy.data.images.remove(image, do_unlink=False)
    return expected.hexdigest()


def exercise(root, scene):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    layer = bpy.context.view_layer
    a = sample.asset(scene, "Left", [(0, 0), (.5, 0)])
    b = sample.asset(scene, "Right", [(.5, 0), (1, 0)])
    ids = [a.session_uid, b.session_uid]
    layer.objects.active = a
    a.select_set(True)
    for obj, rgb in [(a, (1., 0., 0.)), (b, (0., 1., 0.))]:
        obj.data.materials.append(atlas.material(obj.name, None, rgb))
        obj.data.uv_layers.new(name="Atlas")

    def snapshot(image):
        return (state.selection(), [state._object(obj) for obj in (a, b)],
                [state._material(obj.data.materials[0]) for obj in (a, b)],
                state._image(bpy, image, [4*size*size]),
                [sorted((v.session_uid, v.users) for v in blocks) for blocks in
                 (bpy.data.scenes, bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.images)])

    rows, image = [], None
    for size, pad in ((512, 0), (512, 8), (1024, 8), (2048, 8)):
        if image is None or image.size[0] != size:
            old = image
            image = bpy.data.images.new("Shared", size, size, alpha=False)
            image.pixels[0] = .75
            for obj in (a, b):
                obj.data.materials[0].node_tree.nodes.active.image = image
                lo, hi = (16, size//2-9) if obj == a else (size//2+9, size-16)
                uv = obj.data.uv_layers["Atlas"]
                for loop in obj.data.loops:
                    x, y = obj.data.vertices[loop.vertex_index].co[:2]
                    right = x > (.25 if obj == a else .75)
                    uv.uv[loop.index].vector = ((hi if right else lo)/size, (size-16 if y else 16)/size)
                obj.data.update()
            if old is not None:
                check(old.users == 0 and bpy.data.images.get(old.name) == old, "old template in use")
                bpy.data.images.remove(old, do_unlink=False)
        layer.update()
        stem = "emit"+str(size)+("" if pad else "_plain")
        name = stem+".png"
        before = snapshot(image)
        start = perf_counter()
        plan = success(bt.plan_bake_execution(object_uids=ids, output_dir=str(root), filenames=[name],
                                              uv_layer="Atlas", bake_type="EMIT", margin_px=pad, timeout=900))
        plan_seconds = perf_counter()-start
        check(plan["ready"], plan["blockers"])
        check(snapshot(image) == before, "plan changed source")
        if size == 2048:
            single = success(bt.plan_bake_execution(object_uid=ids[0], output_dir=str(root),
                                                    filenames=["single.png"], timeout=900))
            check("UNVERIFIED_BAKE_PIXELS" in single["blockers"], "single image budget")
            index = len(image.pixels)-4
            saved = image.pixels[index]
            image.pixels[index] = .25
            failure(bt.bake(plan=plan, timeout=900), "STALE_PLAN")
            check(not (root/name).exists(), "stale delivery")
            image.pixels[index] = saved
            check(snapshot(image) == before, "last pixel not restored")
        start, cpu = perf_counter(), process_time()
        result = success(bt.bake(plan=plan, timeout=900))
        seconds, cpu_seconds = perf_counter()-start, process_time()-cpu
        peak = peak_bytes()
        check(result["restored"] and result["delivered"] == [name], "result")
        coverage = result["atlas"]
        core = (size//2-25)*(size-32)
        grown = (size//2-25+2*pad)*(size-32+2*pad)-core
        check([m["pixels"] for m in coverage["members"]] == [core, core] and
              coverage["uncovered"] == size*size-2*core, "coverage mismatch")
        if pad:
            edge = coverage["edge_check"]
            check(edge["complete"] and edge["status"] == "PASS" and edge["checked_pixels"] == 2*grown
                  and not edge["contaminated_pixels"] and coverage["padding"]["padded_pixels"] == 2*grown,
                  "padding mismatch")
            profile = edge["profile"]
        else:
            check("padding" not in coverage and "edge_check" not in coverage, "unexpected padding")
            profile = coverage["profile"]
        profile_file = stem.replace("emit", "profile")+".json"
        with (root/profile_file).open("x", encoding="utf8") as stream:
            json.dump(profile, stream, allow_nan=False)
        readback = verify_png(root/name, size, pad)
        check(snapshot(image) == before, "source, slot, selection or temporary data changed")
        row = dict(size=size, margin_px=pad, file=name, profile=profile_file, restored=True,
                   core_pixels=2*core, padded_pixels=2*grown, remaining=size*size-2*(core+grown),
                   plan_seconds=plan_seconds, bake_seconds=seconds, cpu_seconds=cpu_seconds,
                   peak_rss_bytes=peak, rgba_sha256=readback)
        rows.append(row)
        print(json.dumps(row, allow_nan=False), flush=True)
    return rows


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    import BlenderTools as bt
    from BlenderTools import _bake_state as state
    from blender_phase_one import check, destination, failure, success
    import blender_projection as sample
    import blender_atlas_bake as atlas
    sample.bpy, sample.check, atlas.bpy = bpy, check, bpy
    root = destination(__file__)
    initial = bpy.context.scene
    scene = bpy.data.scenes.new("Large atlas")
    bpy.context.window.scene = scene
    try:
        rows = exercise(root, scene)
    finally:
        bpy.context.window.scene = initial
    check(bpy.context.scene == initial and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), restored=True, results=rows,
                       peak_rss_bytes=peak_bytes(), stale=True), stream, allow_nan=False)
