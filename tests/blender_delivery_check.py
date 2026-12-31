"""Synthetic delivery check. Run only in a fresh factory process via the isolated runner."""

import json
import os
from pathlib import Path
import sys

import bpy

sys.dont_write_bytecode = True
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from blender_phase_one import check, destination, digest, failure, success
import BlenderTools as bt


def context():
    c = bpy.context
    return [c.mode, c.scene.frame_current, c.scene.frame_subframe, c.view_layer.name,
            c.active_object.name if c.active_object else None, sorted(x.name for x in c.selected_objects),
            sorted(x.name for x in c.scene.objects), len(bpy.data.meshes), bpy.data.is_dirty]


def report(**kwargs):
    before = context()
    result = success(bt.delivery_check(**kwargs, timeout=90))
    check(context() == before, "query changed scene")
    return result


def export(path, apply):
    check(not os.path.lexists(path), "new path")
    if path.suffix == ".glb":
        op = bpy.ops.export_scene.gltf
        args = dict(export_format="GLB", export_apply=apply, export_materials="NONE", export_animations=False)
    else:
        op = bpy.ops.export_scene.fbx
        args = dict(object_types={"MESH"}, use_mesh_modifiers=apply, bake_anim=False, use_triangles=True)
    check(op.poll() and op(filepath=str(path), use_selection=True, **args) == {"FINISHED"}, "export")
    check(path.stat().st_size > 0, "output")
    return digest(path)


def readback(path, fingerprint, expected, apply):
    before = {obj.session_uid for obj in bpy.context.scene.objects}
    op = bpy.ops.import_scene.gltf if path.suffix == ".glb" else bpy.ops.import_scene.fbx
    check(op.poll() and op(filepath=str(path)) == {"FINISHED"}, "import")
    check(digest(path) == fingerprint, "file changed")
    ids = [o.session_uid for o in bpy.context.scene.objects if o.type == "MESH" and o.session_uid not in before]
    check(len(ids) == 2, ids)
    data = report(object_uids=ids, expected_triangles=expected, topology=False)
    actual = data["totals"]["evaluated"]["triangles"]
    check(actual == (expected if apply else 24) and data["expected_delta"] == actual - expected, data)
    check(data["status"] == ("PASS" if apply else "FAIL"), data)
    return dict(triangles=actual, delta=actual-expected, status=data["status"], sha256=fingerprint)


def exercise(root):
    scene, layer = bpy.context.scene, bpy.context.view_layer
    first = bpy.context.active_object
    check(first.type == "MESH" and len(first.data.vertices) == 8 and first.select_get(), "factory cube")
    peer = bpy.data.objects.new("Shared", first.data)
    hidden = bpy.data.objects.new("Helper", first.data.copy())
    for obj in (peer, hidden):
        scene.collection.objects.link(obj)
    peer.location.x = 4
    layer.update()
    hidden.hide_set(True)
    ids = [peer.session_uid, first.session_uid]
    check(report(selected_only=True)["total"] == 1 and report()["total"] == 2, "visibility")
    check(success(bt.asset_check())["total"] == 3, "raw scene scope")
    check(report(object_uids=[])["status"] == "EMPTY", "empty list")
    failure(bt.delivery_check(object_uids=[first.session_uid, scene.camera.session_uid]), "NOT_MESH")
    peer.select_set(True)
    baseline = report(object_uids=ids)
    check(baseline["totals"]["evaluated"]["triangles"] == 24 and baseline["unique_meshes"] == 1, baseline)
    results = {}
    outputs = {}
    for label, width in (("narrow", 0.9999998), ("safe", 0.05)):
        plan = success(bt.plan_bevel(uid=first.session_uid, width=width, segments=2))
        saved = success(bt.model(plan=plan, keep=True, timeout=90))
        try:
            before = report(object_uids=ids, limit=1, max_triangles=119)
            second = report(object_uids=ids, offset=1, limit=1, max_triangles=119)
            row = second["items"][0]
            check(before["report_digest"] == second["report_digest"] and before["next_offset"] == 1, "paging")
            check(before["items"][0]["triangle_delta"] == 0 and row["triangle_delta"] == 96, "shared stack")
            check(before["over_budget"] and before["status"] == "FAIL", "whole budget")
            actual = report(object_uids=ids, max_triangles=120)
            check(not actual["over_budget"] and actual["totals"]["evaluated"]["triangles"] == 120, actual)
            for source in ("original", "evaluated"):
                ref = success(bt.topology(uid=first.session_uid, source=source.upper(), limit=5))
                for issue in ("short_edges", "degenerate_faces"):
                    check(ref[issue] == row[source][issue], (source, issue))
            if label == "narrow":
                check(actual["status"] == "FAIL" and row["evaluated_only"] == ["short_edges", "degenerate_faces"],
                      actual)
            else:
                check(actual["status"] == "PASS" and not row["evaluated_only"], actual)
                check(report(selected_only=True)["totals"] == actual["totals"], "selected")
                for filename, apply in (("raw.glb", False), ("final.glb", True), ("final.fbx", True)):
                    check({o.session_uid for o in bpy.context.selected_objects} == set(ids), "scope drift")
                    outputs[filename] = export(root/filename, apply), apply
            results[label] = actual["totals"]
        finally:
            check(success(bt.restore_model(token=saved["recovery"], timeout=90))["restored"], "restore")
        check(report(object_uids=ids) == baseline and peer.data == first.data, "stack or peer changed")
    expected = results["safe"]["evaluated"]["triangles"]
    results["readback"] = {name: readback(root/name, fp, expected, apply) for name, (fp, apply) in outputs.items()}
    import blender_geometry_nodes as geometry
    geometry.bpy = bpy
    owner, mod, _, keys = geometry.setup(scene)
    scope = [owner.session_uid]
    partial = report(object_uids=scope, expected_triangles=0)
    check(partial["status"] == "INCOMPLETE" and partial["passed"] is None
          and partial["expected_delta"] is None
          and "instances" in partial["items"][0]["uncounted_components"], partial)
    mod[keys[2]] = True
    owner.update_tag()
    layer.update()
    realized = report(object_uids=scope, expected_triangles=36)
    check(realized["status"] == "PASS", realized)
    results["instances"] = [partial["status"], realized["status"], realized["totals"]["evaluated"]["triangles"]]
    return results


def run():
    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "isolated profile")
    path = root/"baseline.blend"
    check(bpy.ops.wm.save_as_mainfile.poll() and not path.exists(), "factory copy")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True) == {"FINISHED"}, "save")
    key, before = digest(path), context()
    try:
        data = exercise(root)
    finally:
        check(digest(path) == key and bpy.ops.wm.open_mainfile.poll(), "baseline changed")
        check(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False) == {"FINISHED"}, "load")
        check(context() == before and digest(path) == key, "factory restore")
    result = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  restored=True, baseline=key, **data)
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, allow_nan=False, indent=2)


if __name__ == "__main__":
    run()
