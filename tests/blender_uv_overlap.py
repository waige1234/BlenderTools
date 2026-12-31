"""独立工厂进程。复用双层共享网格和阵列，检查重叠的观察、阻止、允许与恢复。"""

import json
import os
from pathlib import Path
import sys


def edit_mode(uid):
    check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "edit poll")
    try:
        check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "enter edit")
        bm = bmesh.from_edit_mesh(fixture.target(uid).data)
        layer = bm.loops.layers.uv["Base"]
        loops = list(bm.faces)[2].loops
        original = [tuple(loop[layer].uv) for loop in loops]
        try:
            for loop in loops:
                loop[layer].uv.x -= 0.5
            before = [tuple(loop[layer].uv) for loop in loops]
            hit = success(bt.uv_overlaps(uid=uid, source="EDIT"))
            check(hit["unexpected"] == 1 and hit["items"][0]["islands"] == [0, 2]
                  and hit["index_basis"] == "ITERATION", hit)
            failure(bt.uv_overlaps(uid=uid, source="ORIGINAL"), "WRONG_MODE")
            check(before == [tuple(loop[layer].uv) for loop in loops] and bm.is_valid, "borrowed edit mesh")
            for loop in loops:
                loop[layer].uv.y = 0
            incomplete = success(bt.uv_overlaps(uid=uid, source="EDIT"))
            check(not incomplete["complete"] and incomplete["total"] is None and
                  incomplete["invalid_faces"]["indices"] == [2], incomplete)
        finally:
            for loop, point in zip(loops, original, strict=True):
                loop[layer].uv = point
        check(success(bt.uv_overlaps(uid=uid, source="EDIT"))["unexpected"] == 0, "restore edit")
        del loops, bm, layer
    finally:
        check(bpy.context.active_object.session_uid == uid and bpy.ops.object.mode_set.poll(), "leave poll")
        if bpy.context.mode == "EDIT_MESH":
            check(bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave edit")
        bpy.context.view_layer.update()
    return hit["items"]


def run(root):
    path = root / "baseline.blend"
    uid, peer, plain, edit = fixture.build(path)
    fingerprint = digest(path)
    state, dirty = fixture.state(), bpy.data.is_dirty
    active = success(bt.uv_overlaps())
    check(active["uid"] == edit and active["layer"] == "Base" and active["status"] == "PASS", active)
    query = dict(uid=uid, layer="Offset")
    base = success(bt.uv_overlaps(**query))
    check(base["island_count"] == 2 and base["status"] == "PASS" and base["total"] == 0, base)
    blank = success(bt.uv_overlaps(uid=plain))
    check(not blank["complete"] and blank["status"] == "NO_UV" and blank["total"] is None, blank)
    failure(bt.uv_overlaps(uid=plain, layer="Offset"), "UV_LAYER_NOT_FOUND")
    failure(bt.uv_overlaps(**query, allow_pairs=[[0, 1]]), "UV_ISLAND_NOT_FOUND")
    evaluated = success(bt.uv_overlaps(**query, source="EVALUATED", limit=1))
    check(evaluated["island_count"] == 4 and evaluated["unexpected"] == 2 and
          evaluated["items"][0]["islands"] == [0, 3] and evaluated["next_offset"] == 1, evaluated)
    page = success(bt.call("uv_overlaps", **query, source="EVALUATED", limit=1, offset=1, fields=["items"]))
    check(page["items"][0]["islands"] == [2, 5] and page["complete"] and page["total"] == 2, page)
    allowed = success(bt.uv_overlaps(**query, source="EVALUATED", allow_pairs=[[0, 3], [5, 2]]))
    check(allowed["allowed"] == 2 and allowed["status"] == "PASS", allowed)
    check(success(bt.uv_islands(**query))["cross_tile_islands"] == 1, "cross tile control")
    touching = success(bt.plan_uv_transform(**query, islands=[0], translate=[-1, 0], check_overlaps=True))
    check(touching["ready"] and touching["overlap_after"]["total"] == 0, touching)
    collapse = success(bt.plan_uv_transform(**query, islands=[0], scale=[1e-100, 1], check_overlaps=True))
    check(not collapse["ready"] and "overlap_incomplete" in collapse["conflicts"], collapse)
    failure(bt.model(plan=collapse), "REPAIR_BLOCKED")
    args = dict(**query, islands=[0], translate=[-1.5, 0])
    legacy = success(bt.plan_uv_transform(**args))
    check(legacy["ready"] and "overlap_after" not in legacy, legacy)
    blocked = success(bt.plan_uv_transform(**args, check_overlaps=True))
    check(not blocked["ready"] and blocked["overlap_after"]["unexpected"] == 1 and
          blocked["conflicts"]["overlap_islands"]["indices"] == [0, 2], blocked)
    failure(bt.model(plan=blocked), "REPAIR_BLOCKED")
    join = success(bt.plan_uv_transform(**query, islands=[0], translate=[-2.5, 0],
                                        check_overlaps=True, allow_pairs=[[0, 2]]))
    check(not join["ready"] and "overlap_partition_changed" in join["conflicts"] and
          join["overlap_after"] is None, join)
    plan = success(bt.plan_uv_transform(**args, check_overlaps=True, allow_pairs=[[2, 0]]))
    check(plan["ready"] and plan["overlap_after"]["allowed"] == 1, plan)
    check(fixture.state() == state and dirty == bpy.data.is_dirty, "preflight changed scene")
    check(success(bt.model(plan=plan))["restored"] and fixture.state() == state, "preview restoration")
    kept = success(bt.model(plan=json.loads(json.dumps(plan)), keep=True))
    try:
        updated = success(bt.uv_overlaps(**query))
        check(updated["unexpected"] == 1 and updated["items"][0]["faces"] == [0, 2], updated)
        check(success(bt.uv_overlaps(**query, allow_pairs=[[0, 2]]))["allowed"] == 1, "allow")
        check(success(bt.uv_overlaps(uid=peer, layer="Offset"))["total"] == 0, "peer affected")
        check(success(bt.uv_overlaps(uid=uid, layer="Base"))["total"] == 0, "other layer affected")
    finally:
        check(success(bt.restore_model(token=kept["recovery"]))["restored"], "restore plan")
    edited = edit_mode(edit)
    check(success(bt.uv_overlaps(**query)) == base and fixture.state() == state, "state mismatch")
    check(digest(path) == fingerprint and bpy.data.is_dirty == dirty, "file changed")
    result = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  original=base["total"], evaluated=evaluated["total"], allowed=allowed["allowed"],
                  edit=edited, contact=touching["overlap_after"]["total"], collapse_blocked=True,
                  blocked=True, join_blocked=True, preview_restored=True,
                  retained=updated["items"], restored=True, baseline=fingerprint)
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    import bpy
    import bmesh

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_uv as fixture

    fixture.bpy, fixture.check, fixture.snapshot = bpy, check, snapshot
    run(destination(__file__))
