"""工厂后台。共享网格、阵列、分层、未实现实例、变换副本恢复与文件重开。"""

import json
import os
from pathlib import Path
import sys


def cross(*ids, layer="Offset", **options):
    result = success(bt.uv_overlaps(object_uids=ids, layer=layer, **options))
    check(result["scope"] == "CROSS_OBJECTS", result)
    return result


def pairs(report):
    return {tuple(tuple(endpoint) for endpoint in row["islands"]) for row in report["items"]}


def inspect(uid, peer, plain):
    base = cross(uid, peer)
    evaluated = cross(uid, peer, source="EVALUATED")
    shared = base["objects"]
    check([r["uid"] for r in shared] == [uid, peer] and shared[0]["data_uid"] == shared[1]["data_uid"], base)
    check(base["unexpected"] == 2 and base["island_count"] == 4, base)
    check(evaluated["unexpected"] == 4 and evaluated["island_count"] == 6, evaluated)
    expected = {tuple(sorted(((uid, i), (peer, i)))) for i in (0, 2)}
    check(pairs(base) == expected and pairs(evaluated) == expected | {
        tuple(sorted(((uid, i+3), (peer, i)))) for i in (0, 2)}, evaluated)
    for row in evaluated["items"]:
        for (obj, island), face in zip(row["islands"], row["faces"], strict=True):
            check(face == island or island in (0, 3) and face == island + 1, row)
            check(obj == uid or island in (0, 2), row)
    check(success(bt.uv_overlaps(uid=uid, layer="Offset", source="EVALUATED"))["total"] == 2, "within")
    check(cross(peer, uid)["items"] == base["items"], "input order")
    first = cross(uid, peer, source="EVALUATED", limit=1)
    page = success(bt.call("uv_overlaps", object_uids=[uid, peer], layer="Offset", source="EVALUATED",
                           fields=["items", "report_digest"], offset=1, limit=3))
    check(first["next_offset"] == 1 and page["total"] == 4 and page["next_offset"] is None
          and first["items"] + page["items"] == evaluated["items"]
          and page["report_digest"] == first["report_digest"] == evaluated["report_digest"], page)
    allowed = [row["islands"][::-1] for row in base["items"]]
    check(cross(uid, peer, allow_pairs=allowed)["status"] == "PASS", "allow original")
    partial = cross(uid, peer, source="EVALUATED", allow_pairs=allowed)
    check(partial["allowed"] == partial["unexpected"] == 2 and partial["status"] == "FAIL", partial)
    missing = cross(uid, peer, plain)
    check(missing["objects"][2]["issues"] == ["UV_LAYER_NOT_FOUND"] and missing["status"] == "INCOMPLETE"
          and missing["total"] is None and missing["known_total"] == 2, missing)
    check(cross(uid, plain, layer=None)["objects"][1]["issues"] == ["NO_UV"], "missing active layer")
    failure(bt.uv_overlaps(object_uids=[uid, peer], layer="Offset", allow_pairs=[[[uid, 3], [peer, 0]]]),
            "UV_ISLAND_NOT_FOUND")
    failure(bt.uv_overlaps(object_uids=[uid, bpy.context.scene.camera.session_uid]), "NOT_MESH")
    failure(bt.uv_overlaps(object_uids=[uid, 2**52]), "NOT_FOUND")
    return base, evaluated


def move(uid, peer, base, evaluated):
    # 第一岛平移后刚好与原位置接边，另一个岛仍然共用。
    plan = success(bt.plan_uv_transform(uid=uid, layer="Offset", islands=[0], translate=[1, 0],
                                        check_overlaps=True))
    check(plan["ready"] and plan["overlap_after"]["status"] == "PASS", plan)
    preview = success(bt.model(plan=plan))
    check(preview["restored"] and cross(uid, peer) == base, "preview")
    kept = success(bt.model(plan=plan, keep=True))
    try:
        changed = cross(uid, peer)
        after = cross(uid, peer, source="EVALUATED")
        a, b = changed["objects"]
        check(a["data_uid"] != b["data_uid"] and b["data_uid"] == base["objects"][1]["data_uid"], changed)
        check(changed["total"] == 1 and after["total"] == 2 and changed["report_digest"] != base["report_digest"]
              and all(i == 2 for owner, i in changed["items"][0]["islands"]), changed)
        check(cross(uid, peer, layer="Base")["total"] == 1, "unrelated UV")
        check(cross(uid, peer, allow_pairs=[[[uid, 2], [peer, 2]]])["status"] == "PASS", "touch")
    finally:
        check(success(bt.restore_model(token=kept["recovery"]))["restored"], "restore")
    check(cross(uid, peer) == base and cross(uid, peer, source="EVALUATED") == evaluated, "readback")
    return [changed["total"], after["total"]]


def layers(uid, peer, other):
    # 在本次合成的独立对象中切换活动层、加入退化面，并保留未实现的实例。
    mesh = fixture.target(other).data
    mesh.uv_layers.active_index = 1
    bpy.context.view_layer.update()
    active = cross(uid, other, layer=None)
    check([row["layer"] for row in active["objects"]] == ["Base", "Offset"]
          and active["layer"] is None and active["status"] == "PASS", active)
    check(cross(uid, other)["total"] == 2 and cross(uid, other, layer="Base")["total"] == 1, "named layers")
    for i in range(8, 12):
        mesh.uv_layers["Offset"].uv[i].vector.y = 0
    mesh.update()
    bpy.context.view_layer.update()
    broken = cross(uid, peer, other)
    check(broken["status"] == "INCOMPLETE" and broken["total"] is None and broken["known_total"] >= 2
          and broken["invalid_faces"]["indices"] == [[other, 2]], broken)
    geometry.wrapper(fixture.target(other))
    partial = cross(uid, peer, other, source="EVALUATED")
    check(not partial["complete"] and partial["total"] is None and partial["known_total"] == 4
          and "instances" in partial["objects"][2]["uncounted_components"], partial)
    return [active["total"], broken["status"], partial["status"]]


def run(root):
    path = root / "baseline.blend"
    uid, peer, plain, other = fixture.build(path)
    fingerprint = digest(path)
    baseline, dirty = fixture.state(), bpy.data.is_dirty
    names = [fixture.target(i).name for i in (uid, peer, plain, other)]
    try:
        base, evaluated = inspect(uid, peer, plain)
        check(fixture.state() == baseline and dirty == bpy.data.is_dirty, "read changed scene")
        retained = move(uid, peer, base, evaluated)
        check(fixture.state() == baseline and digest(path) == fingerprint, "restore mismatch")
        controls = layers(uid, peer, other)
    finally:
        check(digest(path) == fingerprint and bpy.ops.wm.open_mainfile.poll(), "unsafe reload")
        check(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False) == {"FINISHED"}, "load")
    uid, peer, plain, other = [bpy.context.view_layer.objects[name].session_uid for name in names]
    reread, evaluated_again = inspect(uid, peer, plain)
    check(fixture.target(other).data.uv_layers.active_index == 0 and not fixture.target(other).modifiers
          and cross(uid, other)["total"] == 2 and digest(path) == fingerprint and dirty == bpy.data.is_dirty, "reload")
    result = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  original=base["total"], evaluated=evaluated["total"], retained=retained,
                  preview_restored=True, restored=True, reopened=[reread["total"], evaluated_again["total"]],
                  mixed_active=controls[0], invalid_face=controls[1], instances=controls[2], baseline=fingerprint)
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_geometry_nodes as geometry
    import blender_uv as fixture

    geometry.bpy = bpy
    fixture.bpy, fixture.check, fixture.snapshot = bpy, check, snapshot
    run(destination(__file__))
