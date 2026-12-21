"""独立 Blender 后台验收。只允许工厂启动的空白会话和专用空目录。

blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
    --python tests/blender_phase_one.py -- <empty-directory>

仅在此进程构建合成样例。退出后由调用方核验结果、文件指纹和进程状态。
"""

import hashlib
import json
import os
from pathlib import Path
import sys


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def destination(script=__file__):
    import bpy

    split = sys.argv.index("--")
    flags = sys.argv[1:split]
    check(bpy.app.background and not bpy.data.filepath and not bpy.data.is_dirty, "fresh background only")
    check({"--factory-startup", "--background", "--disable-autoexec"} <= set(flags), "unsafe flags")
    check(flags[flags.index("--python-exit-code") + 1] == "1", "exit code")
    check(Path(flags[flags.index("--python") + 1]).samefile(script), "script identity")
    folder, = sys.argv[split + 1:]
    root = Path(folder).resolve(strict=True)
    check(root.is_dir() and not any(root.iterdir()), "expected a dedicated empty directory")
    return root


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def success(reply):
    check(reply["ok"], reply)
    return reply["data"]


def failure(reply, code):
    check(not reply["ok"] and reply["error"]["code"] == code, reply)


def build(root):
    scene, layer = bpy.context.scene, bpy.context.view_layer
    primary, extra, excluded = [bpy.data.collections.new("BT_" + k) for k in ("Main", "Extra", "Out")]
    for collection in (primary, extra, excluded):
        scene.collection.children.link(collection)
    mesh = bpy.data.meshes.new("BT_Quad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    mesh.update()
    mesh.use_fake_user = True
    target = bpy.data.objects.new("BT_Target", mesh)
    other = bpy.data.objects.new("BT_Twin", mesh)
    parent = bpy.data.objects.new("BT_Parent", None)
    hidden = bpy.data.objects.new("BT_Hidden", None)
    for obj in (target, parent, hidden):
        primary.objects.link(obj)
    extra.objects.link(target)
    excluded.objects.link(other)
    target.parent = parent
    parent.scale = (2, 3, 0.5)
    target.location = (1, 2, 3)

    # 真正的同名链接对象，网格名相同、数据身份不同。
    library = root / "twin.blend"
    check(not os.path.lexists(library), "library collision")
    bpy.data.libraries.write(str(library), {other})
    with bpy.data.libraries.load(str(library), link=True) as (source, dest):
        check(other.name in source.objects, "library contents")
        dest.objects = [other.name]
    linked, = dest.objects
    check(linked.library and linked.name == other.name and linked.data != mesh, "linked twin")
    primary.objects.link(linked)
    layer.update()
    layer.layer_collection.children[excluded.name].exclude = True
    layer.update()
    hidden.hide_set(True, view_layer=layer)
    for obj in layer.objects:
        obj.select_set(False, view_layer=layer)
    layer.objects.active = None
    blank = success(bt.scene())
    check(blank["active"] is None and blank["selected"] == [] and not blank["selected_total"], blank)
    failure(bt.mesh(), "NO_ACTIVE")
    parent.select_set(True, view_layer=layer)
    target.select_set(True, view_layer=layer)
    limited = success(bt.scene(limit=1))
    check(len(limited["selected"]) == 1 and limited["selected_total"] == 2
          and limited["selected_truncated"], limited)
    target.select_set(False, view_layer=layer)
    layer.objects.active = target
    layer.update()
    baseline = root / "baseline.blend"
    check(not os.path.lexists(baseline) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(baseline))
    check(status == {"FINISHED"} and baseline.samefile(bpy.data.filepath), "save failed")
    return target, other, parent, hidden, linked


def snapshot():
    """只留值，不跨求值持有临时 RNA 引用。"""
    import bpy

    c, d = bpy.context, bpy.data
    layer = c.view_layer
    graph = c.evaluated_depsgraph_get()
    target = layer.objects.active
    evaluated = target.evaluated_get(graph)
    check(evaluated.is_evaluated and evaluated.original == target, "evaluated identity")
    return {
        "context": (d.filepath, d.is_saved, c.scene.session_uid, layer.name, c.mode,
                    c.scene.frame_current, c.scene.frame_subframe, layer.objects.active.session_uid),
        "objects": sorted((o.session_uid, o.select_get(), o.hide_get(), o.visible_get())
                          for o in layer.objects),
        "links": sorted((o.session_uid, o.data.session_uid if o.data else None,
                         sorted(col.session_uid for col in o.users_collection)) for o in d.objects),
        "meshes": sorted((m.session_uid, m.users, len(m.uv_layers), len(m.edges), len(m.polygons),
                          tuple(tuple(v.co) for v in m.vertices)) for m in d.meshes),
        "world": {o.session_uid: tuple(tuple(row) for row in o.evaluated_get(graph).matrix_world)
                  for o in layer.objects},
        "basis": {o.session_uid: tuple(tuple(row) for row in o.matrix_basis) for o in d.objects},
    }


def queries(target, other, parent, hidden, linked):
    c, layer = bpy.context, bpy.context.view_layer
    scene = success(bt.call("scene"))
    check(scene["active"]["uid"] == target.session_uid and scene["mode"] == "OBJECT", scene)
    check([x["uid"] for x in scene["selected"]] == [parent.session_uid], scene)
    check(scene["background"] and scene["saved"] and scene["dirty"] == bpy.data.is_dirty, scene)
    check([scene[k] for k in ("file_objects", "scene_objects", "layer_objects")] ==
          [len(bpy.data.objects), len(c.scene.objects), len(layer.objects)], scene)

    fields = ["uid", "name", "selected", "visible", "hide_get", "hide_viewport",
              "collections", "parent", "in_view_layer", "library_uid", "editable"]
    rows = success(bt.objects(name="bt_", scope="SCENE", fields=fields))["items"]
    by_id = {o["uid"]: o for o in rows}
    check(len(rows) == len(by_id) == 5, rows)
    child = by_id[target.session_uid]
    check(not child["selected"] and child["parent"]["uid"] == parent.session_uid, child)
    check({k["name"] for k in child["collections"]} == {"BT_Main", "BT_Extra"}, child)
    out = by_id[other.session_uid]
    check(not out["in_view_layer"] and out["visible"] is None and out["selected"] is None, out)
    h = by_id[hidden.session_uid]
    check(h["hide_get"] and not h["hide_viewport"] and not h["visible"], h)
    check(not by_id[linked.session_uid]["editable"], "linked object misclassified")
    check(success(bt.objects(name="BT_"))["total"] == 4, "view layer scope")
    check(success(bt.objects(collection="BT_Extra", type="MESH"))["total"] == 1, "collection")
    check(success(bt.objects(name="BT_", selected=True))["items"][0]["uid"] == parent.session_uid,
          "selected filter")
    check(success(bt.objects(name="BT_Absent"))["total"] == 0, "empty page")

    ids = []
    for offset in (0, 2, 4):
        page = success(bt.objects(scope="SCENE", name="BT_", fields=["uid"], offset=offset, limit=2))
        check(all(set(item) == {"uid"} for item in page["items"]), page)
        check(page["total"] == 5 and page["next_offset"] == (offset + 2 if offset < 4 else None)
              and page["truncated"] == (offset < 4), page)
        ids.extend(item["uid"] for item in page["items"])
    check(ids == [o["uid"] for o in rows], "unstable pages")

    failure(bt.mesh(name=other.name), "AMBIGUOUS")
    link = success(bt.mesh(name=linked.name, uid=linked.session_uid))
    check(link["library_uid"] == linked.library.session_uid and not link["data_editable"], link)
    local = success(bt.mesh(uid=other.session_uid))
    check(local["data_uid"] == target.data.session_uid != link["data_uid"], "mesh identity")
    mesh = success(bt.mesh(limit=1))
    check(mesh["source"] == "ORIGINAL" and mesh["shared"] and mesh["users"] == target.data.users > 2, mesh)
    check([mesh[k] for k in ("vertices", "edges", "polygons", "loops", "uv_layers")] == [4, 4, 1, 4, 0],
          mesh)
    first = mesh["objects"]
    second = success(bt.mesh(offset=1, limit=1))["objects"]
    check(first["total"] == 2 and first["next_offset"] == 1 and second["next_offset"] is None, mesh)
    check({item["uid"] for item in first["items"] + second["items"]} ==
          {target.session_uid, other.session_uid}, "data owners")
    failure(bt.mesh(name=target.name, uid=other.session_uid), "IDENTITY_MISMATCH")
    failure(bt.mesh(uid=parent.session_uid), "NOT_MESH")
    failure(bt.mesh(name="BT_Absent"), "NOT_FOUND")
    batch = bt.batch([{"tool": "scene"}, {"tool": "mesh", "args": {"limit": 1}}])
    check(batch["ok"] and not batch["atomic"] and batch["completed"] == 2, batch)
    check([success(r) for r in batch["results"]] == [scene, mesh], batch)
    invalid = bt.batch([{"tool": "scene"}, {"tool": "objects", "args": {"limit": 0}}])
    check(not invalid["ok"] and invalid["completed"] == 0 and invalid["phase"] == "preflight", invalid)
    partial = bt.batch([{"tool": "scene"}, {"tool": "mesh", "args": {"name": parent.name}},
                        {"tool": "objects"}])
    check(not partial["ok"] and partial["completed"] == 1 and partial["phase"] == "read", partial)
    check([item["status"] for item in partial["results"]] == ["ok", "error", "skipped"], partial)
    return {"page_rows": len(ids), "mesh_users": mesh["users"], "mesh_owners": first["total"],
            "uv_layers": mesh["uv_layers"], "linked_collision": True, "batch_preflight": True,
            "selection_distinct": True, "partial_batch_stopped": True, "empty_selection": True,
            "selected_truncated": True, "hidden_and_excluded": True}


def edit_refusal():
    """最后单测编辑态。模式切换前后只传会话 UID，不持有网格元素。"""
    before = snapshot()
    active = bpy.context.view_layer.objects.active.session_uid
    selected = {o.session_uid for o in bpy.context.view_layer.objects if o.select_get()}

    def select(ids):
        for obj in bpy.context.view_layer.objects:
            wanted = obj.session_uid in ids
            if obj.select_get() != wanted:
                obj.select_set(wanted)

    try:
        select({active})
        check(bpy.ops.object.mode_set.poll(), "cannot enter edit mode")
        check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "edit mode")
        check(bpy.context.mode == "EDIT_MESH", "edit context")
        dirty = bpy.data.is_dirty
        failure(bt.mesh(), "WRONG_MODE")
        check(bpy.context.mode == "EDIT_MESH" and bpy.data.is_dirty == dirty, "edit query changed state")
    finally:
        check(bpy.context.view_layer.objects.active.session_uid == active, "edit target changed")
        if bpy.context.mode == "EDIT_MESH":
            check(bpy.ops.object.mode_set.poll(), "cannot leave edit mode")
            check(bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "object mode")
        select(selected)
        bpy.context.view_layer.update()
    check(snapshot() == before, "edit guard restore")


class InjectedFailure(Exception):
    pass


def transform(baseline, target, inject):
    """仅供此合成样例使用。比较实际世界变换与所有非目标对照。"""
    layer = bpy.context.view_layer
    uid = target.session_uid
    before = snapshot()
    check(baseline.samefile(bpy.data.filepath) and layer.objects.active == target
          and target.name == "BT_Target" and target.is_editable and target.mode == "OBJECT"
          and not target.lock_location[0] and not target.constraints, "transform preflight")
    local = tuple(target.location)
    attempt = (local[0] + 0.25, *local[1:])
    expected = dict(before["world"])
    rows = list(expected[uid])
    rows[0] = (*rows[0][:3], rows[0][3] + 0.5)  # 父级 X 缩放为 2。
    expected[uid] = tuple(rows)
    expected_basis = dict(before["basis"])
    local_rows = list(expected_basis[uid])
    local_rows[0] = (*local_rows[0][:3], local_rows[0][3] + 0.25)
    expected_basis[uid] = tuple(local_rows)
    caught = False
    try:
        target.location = attempt
        layer.update()
        observed = snapshot()
        check(observed == dict(before, world=expected, basis=expected_basis), "transform or control mismatch")
        if inject:
            raise InjectedFailure
    except InjectedFailure:
        caught = True
    finally:
        check(layer.objects.active == target and target.session_uid == uid and tuple(target.location) == attempt,
              "restore conflict")
        target.location = local
        layer.update()
    check(caught == inject and tuple(target.location) == local and snapshot() == before, "restore")
    return {"injected": caught, "world_x": [before["world"][uid][0][3], observed["world"][uid][0][3],
                                            snapshot()["world"][uid][0][3]],
            "controls": len(expected) - 1, "basis_controls": len(expected_basis) - 1,
            "evaluated_identity": True, "restored": True}


def run(root):
    fixture = build(root)
    paths = (root / "baseline.blend", root / "twin.blend")
    fingerprints = {p.name: digest(p) for p in paths}
    before = snapshot()
    dirty = bpy.data.is_dirty
    result = queries(*fixture)
    check(before == snapshot() and bpy.data.is_dirty == dirty, "read-only state changed")
    result["transforms"] = [transform(paths[0], fixture[0], fail) for fail in (False, True)]
    del fixture
    edit_refusal()
    check(before == snapshot() and all(digest(p) == fingerprints[p.name] for p in paths), "final state")
    result.update(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  dirty_before=dirty, dirty_after=bpy.data.is_dirty, read_only_unchanged=True,
                  edit_refused_restored=True,
                  files=fingerprints)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_PHASE_ONE=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    output = destination()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import BlenderTools as bt

    run(output)
