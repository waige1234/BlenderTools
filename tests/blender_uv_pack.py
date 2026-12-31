"""独立后台验收。共享源、未选使用者、固定面角、重叠许可与多对象统一恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def box(a, b, width, height):
    return [(a, b), (a+width, b), (a+width, b+height), (a, b+height)]


def overlap(ids, source="ORIGINAL"):
    return success(bt.uv_overlaps(object_uids=ids, source=source, layer="Offset", timeout=60))


def plan(ids, pairs=(), **kw):
    return success(bt.plan_uv_pack(object_uids=ids, layer="Offset", allow_pairs=pairs, timeout=60, **kw))


def external(uid, value):
    mesh = fixture.target(uid).data
    mesh.uv_layers["Base"].uv[0].vector.x = value
    mesh.update()
    bpy.context.view_layer.update()


def fail_link(at=2):
    count = 0
    assign = editor._assign

    def apply(obj, mesh):
        nonlocal count
        count += 1
        if count == at:
            raise RuntimeError("interrupted link")
        assign(obj, mesh)
    return patch.object(editor, "_assign", apply)


def interrupt_write(mode, touched):
    transform = editor._transform_uv

    def apply(mesh, data, updates, layer):
        touched.append(mesh.session_uid)
        if len(touched) == 1:
            return transform(mesh, data, updates, layer)
        if mode == "partial":
            updates = dict(list(updates.items())[:1])
        transform(mesh, data, updates, layer)
        if mode == "external":
            mesh.uv_layers["Base"].uv[0].vector.x = .125
            mesh.update()
        raise RuntimeError("interrupted before returning signature")
    return patch.object(editor, "_transform_uv", apply)


def exercise(ids, plain, other):
    uid, peer = ids
    pairs = [[[uid, i], [peer, i]] for i in (1, 2)]
    original = fixture.attributes(fixture.target(other).data)
    state, dirty = fixture.state(), bpy.data.is_dirty
    before, evaluated = overlap(ids), overlap(ids, "EVALUATED")
    blocked = plan(ids)
    check(not blocked["ready"] and "PROTECTED_OVERLAP" in blocked["blockers"], blocked)
    failure(bt.model(plan=blocked, timeout=60), "REPAIR_BLOCKED")
    check("NO_SPACE" in plan(ids, pairs, margin=.49)["blockers"], "margin")
    check("UV_INCOMPLETE" in plan([uid, plain])["blockers"], "missing")
    ready = plan(ids, pairs)
    check(ready == plan(ids[::-1], pairs[::-1]) and ready["ready"], ready)
    check(ready["changed_objects"] == 2 and ready["changed_loops"] == 8 and 0 < ready["scale"] < 1, ready)
    check(ready["protected_total"] == 4 and ready["pinned_islands"] == 2 and
          ready["overlap_after"]["allowed"] == 2 and ready["overlap_after"]["unexpected"] == 0, ready)
    check(fixture.state() == state and dirty == bpy.data.is_dirty, "preflight side effects")
    external(other, .125)
    try:
        failure(bt.model(plan=ready, timeout=60), "STALE_PLAN")
    finally:
        external(other, 0)
    for mode in ("partial", "full"):
        touched = []
        with interrupt_write(mode, touched):
            interrupted = bt.model(plan=ready, keep=True, timeout=60)
        failure(interrupted, "CHANGE_FAILED")
        check(len(touched) == 2 and interrupted["error"]["details"]["restored"]
              and fixture.state() == state, interrupted)
    with fail_link():
        failed = bt.model(plan=ready, keep=True, timeout=60)
    failure(failed, "CHANGE_FAILED")
    check(failed["error"]["details"]["restored"] and fixture.state() == state, failed)
    # 两次挂接后，默认预览的第二次摘除失败。必须保留可核实的整批恢复凭据。
    with fail_link(4):
        interrupted = bt.model(plan=ready, timeout=60)
    failure(interrupted, "RESTORE_FAILED")
    details = interrupted["error"]["details"]
    check(details["retryable"] and not details["restored"] and len(details["copy_uids"]) == 2
          and overlap(ids)["total"] == 2, interrupted)
    retry = details["recovery"]
    check(success(bt.restore_model(token=retry, timeout=60))["restored"] and fixture.state() == state,
          "preview recovery")
    failure(bt.restore_model(token=retry), "UNKNOWN_RECOVERY")
    preview = success(bt.model(plan=json.loads(json.dumps(ready)), timeout=60))
    check(preview["restored"] and not preview["recovery"] and fixture.state() == state, preview)
    kept = success(bt.model(plan=ready, keep=True, timeout=60))
    token = kept["recovery"]
    try:
        check(not kept["geometry_changed"] and kept["attributes_verified"] and len(kept["copies"]) == 2, kept)
        current, final = overlap(ids), overlap(ids, "EVALUATED")
        check(current["total"] == 2 and final["total"] == 4 and kept["evaluated_after"] == final, final)
        permitted = success(bt.uv_overlaps(object_uids=ids, layer="Offset", allow_pairs=pairs))
        check(permitted["status"] == "PASS" and permitted["allowed"] == 2, permitted)
        check(plan(ids, pairs)["status"] == "NO_CHANGE", "repeat")
        check(len({fixture.target(i).data.session_uid for i in (*ids, other)}) == 3, "copy scope")
        for item in ids:
            attrs = fixture.attributes(fixture.target(item).data)
            uv = attrs["uv"]["Offset"]
            check(uv[:4] != original["uv"]["Offset"][:4] and uv[4:] == original["uv"]["Offset"][4:], uv)
            attrs["uv"]["Offset"] = original["uv"]["Offset"]
            check(attrs == original, "other attributes changed")
        check(fixture.attributes(fixture.target(other).data) == original, "unselected peer")
        retained = fixture.state()
        for item in (peer, other):
            external(item, .125)
            try:
                changed = fixture.state()
                conflict = bt.restore_model(token=token, timeout=60)
                failure(conflict, "RESTORE_CONFLICT")
                check(fixture.state() == changed, "partial conflict restore")
            finally:
                external(item, 0)
        with fail_link():
            interrupted = bt.restore_model(token=token, timeout=60)
        failure(interrupted, "RESTORE_FAILED")
        check(fixture.state() == retained, "partial switch not compensated")
    finally:
        restored = success(bt.restore_model(token=token, timeout=60))
        check(restored["restored"] and restored["object_uids"] == sorted(ids), restored)
    failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
    check(overlap(ids) == before and overlap(ids, "EVALUATED") == evaluated and fixture.state() == state,
          "state mismatch")
    # 不回收外部接手的副本。仅保留该件，随后用工厂基线重开核对。
    touched = []
    with interrupt_write("external", touched):
        interrupted = bt.model(plan=ready, timeout=60)
    failure(interrupted, "RESTORE_FAILED")
    leftover = [m for m in bpy.data.meshes if m.session_uid in touched]
    check(len(touched) == 2 and interrupted["error"]["details"]["copy_uids"] == touched[1:]
          and len(leftover) == 1 and leftover[0].session_uid == touched[1] and leftover[0].users == 0
          and leftover[0].uv_layers["Base"].uv[0].vector.x == .125, interrupted)
    check(all(fixture.target(i).data == fixture.target(other).data for i in ids)
          and fixture.attributes(fixture.target(other).data) == original, "source after external edit")
    return dict(before=[before["total"], evaluated["total"]], after=[current["total"], final["total"]],
                scale=ready["scale"], changed_loops=ready["changed_loops"], allowed=permitted["allowed"],
                pinned_islands=ready["pinned_islands"], protected=ready["protected_total"],
                preview_restored=True, conflicts=True, partial_reverted=True, preview_retry_restored=True,
                interrupted_writes_cleaned=2, external_copy_preserved=True)


def run(root):
    fixture.OFFSET = (box(.0625, .0625, .875, .875) + box(.625, .75, .1875, .125)
                      + box(.125, .125, .125, .125))
    path = root / "baseline.blend"
    uid, peer, plain, _ = fixture.build(path)
    fingerprint = digest(path)
    names = [fixture.target(i).name for i in (uid, peer)]
    extra = bpy.data.objects.new("BT_Outside", fixture.target(uid).data)
    bpy.context.scene.collection.objects.link(extra)
    bpy.context.view_layer.update()
    try:
        result = exercise([uid, peer], plain, extra.session_uid)
    finally:
        check(digest(path) == fingerprint and bpy.ops.wm.open_mainfile.poll(), "unsafe reload")
        check(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False) == {"FINISHED"}, "load")
    ids = [bpy.context.view_layer.objects[name].session_uid for name in names]
    check(overlap(ids)["total"] == result["before"][0] and "BT_Outside" not in bpy.data.objects
          and fixture.target(ids[0]).data == fixture.target(ids[1]).data and digest(path) == fingerprint, "reload")
    result.update(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  restored=True, reopened=True, baseline=fingerprint)
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    import BlenderTools as bt
    from BlenderTools import _uv_pack_edit as editor
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import blender_uv as fixture

    fixture.bpy, fixture.check, fixture.snapshot = bpy, check, snapshot
    run(destination(__file__))
