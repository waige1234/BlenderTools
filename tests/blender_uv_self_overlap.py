"""独立工厂进程内对照原始网格、编辑 BMesh 与镜像后的同岛覆盖。"""

import json
import os
from pathlib import Path
import sys


SQUARE = [(0, 0), (1, 0), (1, 1), (0, 1)]
FOLD = [(0, 0), (1, 1), (0, 1), (1, 0)]


def edit(uid):
    check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "edit poll")
    try:
        check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter edit")
        bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
        layer = bm.loops.layers.uv["Surface"]
        loops = list(next(iter(bm.faces)).loops)
        original = [tuple(loop[layer].uv) for loop in loops]

        def signature():
            return (bpy.data.is_dirty, bpy.context.mode, bpy.context.active_object.session_uid,
                    tuple((v.select, v.hide, tuple(v.co)) for v in bm.verts),
                    tuple((tuple(loop[layer].uv), loop[layer].pin_uv) for loop in loops))

        def read():
            baseline = signature()
            result = success(bt.uv_self_overlaps(uid=uid, source="EDIT", layer="Surface", timeout=120))
            check(bm.is_valid and signature() == baseline and result["index_basis"] == "ITERATION", result)
            return result

        try:
            check(read()["status"] == "PASS", "clean edit")
            for loop, point in zip(loops, FOLD, strict=True):
                loop[layer].uv = point
            hit = read()
            check(hit["total"] == 1 and hit["items"][0]["kind"] == "FOLDED_FACE", hit)
            failure(bt.uv_self_overlaps(uid=uid, source="ORIGINAL", timeout=120), "WRONG_MODE")
            for loop in loops:
                loop[layer].uv.y = 0
            incomplete = read()
            check(not incomplete["complete"] and incomplete["total"] is None and
                  incomplete["invalid_faces"]["indices"] == [0], incomplete)
        finally:
            for loop, point in zip(loops, original, strict=True):
                loop[layer].uv = point
        check(read()["status"] == "PASS", "restored edit")
        del loops, layer, bm
    finally:
        if bpy.context.mode == "EDIT_MESH":
            check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "leave poll")
            check(bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave edit")
        bpy.context.view_layer.update()
    return hit["items"], incomplete["status"]


def run():
    c = bpy.context
    previous = c.active_object
    check(c.mode == "OBJECT" and previous.type == "MESH" and list(c.selected_objects) == [previous],
          "factory scene")
    original_state = state()
    mesh = bpy.data.meshes.new("UV Source")
    mesh.from_pydata([(u, v, 0) for u, v in SQUARE], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new("UV Test", mesh)
    c.scene.collection.objects.link(obj)
    previous.select_set(False)
    obj.select_set(True)
    c.view_layer.objects.active = obj
    uid = obj.session_uid
    c.view_layer.update()
    blank = success(bt.uv_self_overlaps(uid=uid, timeout=120))
    check(blank["status"] == "NO_UV" and not blank["complete"] and blank["total"] is None, blank)
    check(not mesh.uv_layers, "created UV layer")
    failure(bt.uv_self_overlaps(uid=uid, layer="Missing", timeout=120), "UV_LAYER_NOT_FOUND")
    for name, points in (("Surface", SQUARE), ("Fold", FOLD)):
        layer = mesh.uv_layers.new(name=name)
        for corner, point in zip(layer.uv, points, strict=True):
            corner.vector = point
    mesh.uv_layers.active_index = 0
    mesh.update()
    mirror = obj.modifiers.new("Reflect", "MIRROR")
    mirror.use_axis = (True, False, False)
    mirror.use_mirror_merge = True
    mirror.use_mirror_u = mirror.use_mirror_v = False
    c.view_layer.update()

    def signature():
        return state(), bpy.data.is_dirty, snapshot(mesh).signature(), stack(obj), active(obj)

    before = signature()
    plain = success(bt.uv_self_overlaps(timeout=120))
    check(plain["status"] == "PASS" and plain["total"] == 0 and plain["layer"] == "Surface", plain)
    fold = success(bt.uv_self_overlaps(uid=uid, layer="Fold", timeout=120))
    check(fold["items"] == [dict(island=0, faces=[0, 0], kind="FOLDED_FACE")], fold)
    evaluated = success(bt.uv_self_overlaps(uid=uid, source="EVALUATED", timeout=120))
    check(evaluated["island_count"] == 1 and evaluated["total"] == 1 and
          evaluated["items"] == [dict(island=0, faces=[0, 1], kind="FACE_PAIR")], evaluated)
    old = success(bt.uv_overlaps(uid=uid, source="EVALUATED", timeout=120))
    check(old["status"] == "PASS" and old["total"] == 0, old)
    pages = [success(bt.call("uv_self_overlaps", uid=uid, source="EVALUATED", layer="Fold",
                             offset=i, limit=1, fields=["items", "report_digest"], timeout=120))
             for i in range(3)]
    check([page["items"][0]["faces"] for page in pages] == [[0, 0], [0, 1], [1, 1]] and
          len({page["report_digest"] for page in pages}) == 1 and
          [page["next_offset"] for page in pages] == [1, 2, None], pages)
    check(signature() == before, "object-mode inspection wrote data")
    edit_hit, invalid = edit(uid)
    check(success(bt.uv_self_overlaps(uid=uid, timeout=120)) == plain and
          success(bt.uv_self_overlaps(uid=uid, source="EVALUATED", timeout=120)) == evaluated,
          "query mismatch after edit")
    check(obj.data == mesh and obj.users == 1 and mesh.users == 1 and
          c.scene.collection.objects.get(obj.name) == obj, "owned sample")
    c.scene.collection.objects.unlink(obj)
    bpy.data.objects.remove(obj, do_unlink=False)
    check(mesh.users == 0, "mesh in use")
    bpy.data.meshes.remove(mesh, do_unlink=False)
    previous.select_set(True)
    c.view_layer.objects.active = previous
    c.view_layer.update()
    check(state() == original_state, "factory scene not restored")
    return dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                original=plain["status"], folded=fold["items"], evaluated=evaluated["items"],
                evaluated_folded=pages[0]["total"], between_islands=old["total"], edit=edit_hit,
                degenerate=invalid, missing=blank["status"], readonly_verified=True, restored=True)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
    import bpy
    import bmesh
    import BlenderTools as bt
    from BlenderTools._mesh_data import snapshot
    from BlenderTools._plans import active, stack
    from blender_phase_one import check, destination, failure, snapshot as state, success
    root = destination(__file__)
    result = run()
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    print(result)
