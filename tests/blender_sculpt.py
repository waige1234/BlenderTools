"""独立工厂后台验收原始雕刻属性、隐藏保护、共享副本和逆序恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


MASK = [0, 0.25, 0.5, 1, 0.125, 0, 1, 0.75]
SETS = [2, 4, 4]
HIDDEN = [3, 7]


def target(uid):
    return next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)


def build(path):
    def link(name, mesh):
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj

    mesh = bpy.data.meshes.new("BT_SculptStrip")
    mesh.from_pydata(POINTS, [], FACES)
    layer = mesh.attributes.new("Thickness", "FLOAT", "POINT")
    layer.data[0].value = 0.75
    mesh.attributes.active_index = mesh.attributes.find("Thickness")
    plain = link("BT_Plain", mesh.copy())
    uv = mesh.uv_layers.new(name="Base")
    for corner, coords in zip(uv.uv, BASE, strict=True):
        corner.vector = coords
    uv.pin_ensure().data[0].value = True
    for name in ("BT_Clay", "BT_Metal"):
        mesh.materials.append(bpy.data.materials.new(name))
    mesh.polygons[1].material_index = 1
    # 最右一面隐藏，共享的竖边仍由可见邻面使用。
    for vertex in mesh.vertices:
        vertex.hide = vertex.index in HIDDEN
        vertex.select = not vertex.hide
    for elements in (mesh.edges, mesh.polygons):
        for item in elements:
            item.hide = any(i in HIDDEN for i in item.vertices)
            item.select = not item.hide
    for name, kind, domain, values in ((".sculpt_mask", "FLOAT", "POINT", MASK),
                                       (".sculpt_face_set", "INT", "FACE", SETS)):
        layer = mesh.attributes.new(name, kind, domain)
        for member, value in zip(layer.data, values, strict=True):
            member.value = value
    mesh.attributes.active_index = mesh.attributes.find("Thickness")
    mesh.update()
    obj = link("BT_Target", mesh)
    obj.vertex_groups.new(name="Weight").add([0, 4], 0.25, "REPLACE")
    obj.shape_key_add(name="Basis", from_mix=False)
    lift = obj.shape_key_add(name="Lift", from_mix=False)
    lift.data[0].co.z, lift.value = 0.5, 0.5
    peer = link("BT_Peer", mesh)
    mod = obj.modifiers.new("BT_Array", "ARRAY")
    mod.count = 2
    mod.use_merge_vertices = False
    view = bpy.context.view_layer
    view.update()
    for item in view.objects:
        item.select_set(item == plain)
    view.objects.active = plain
    view.update()
    check(not obj.select_get() and not peer.select_get() and mesh.users == 2, "shared controls")
    check(not os.path.lexists(path) and bpy.ops.wm.save_as_mainfile.poll(), "unsafe baseline")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    return [o.session_uid for o in (obj, peer, plain)]


def details(mesh):
    def column(name):
        layer = mesh.attributes.get(name)
        return [item.value for item in layer.data] if layer is not None else None

    return dict(attributes(mesh), mask=column(".sculpt_mask"), sets=column(".sculpt_face_set"),
                thickness=column("Thickness"), active=mesh.attributes.active.name if mesh.attributes.active else None,
                flags=[[(item.hide, item.select) for item in elements]
                       for elements in (mesh.vertices, mesh.edges, mesh.polygons)],
                hidden=[column(name) for name in (".hide_vert", ".hide_edge", ".hide_poly")])


def state():
    return dict(snapshot(), details={m.session_uid: details(m) for m in bpy.data.meshes},
                keys={k.session_uid: k.user.session_uid for k in bpy.data.shape_keys},
                materials=sorted((m.session_uid, m.users) for m in bpy.data.materials))


def inspect(uid, mask, sets):
    result = success(bt.sculpt(uid=uid))
    mesh = target(uid).data
    owners = sorted(o.session_uid for o in bpy.data.objects if o.data == mesh)
    check(result["data_uid"] == mesh.session_uid and result["owner_total"] == len(owners)
          and sorted(result["owner_uids"]) == owners and result["shared"] == (len(owners) > 1), result)
    check(result["available"] and result["source"] == "ORIGINAL" and result["mode"] == "OBJECT"
          and (result["vertices"], result["edges"], result["polygons"]) == (8, 10, 3), result)
    data = result["mask"]
    check(data["present"] and (data["min"], data["max"], data["mean"]) ==
          (min(mask), max(mask), sum(mask) / len(mask)), data)
    check(not data["nonfinite"]["count"] and not data["out_of_range"]["count"], data)
    for name, wanted in (("nonzero", [i for i, v in enumerate(mask) if v]),
                         ("full", [i for i, v in enumerate(mask) if v == 1])):
        check(data[name]["count"] == len(wanted) and data[name]["indices"] == wanted, data)
    hidden = result["hidden"]
    edges = [e.index for e in mesh.edges if any(i in HIDDEN for i in e.vertices)]
    check(len(edges) == 3, edges)
    for name, wanted in (("vertices", HIDDEN), ("edges", edges), ("faces", [2])):
        row = hidden[name]
        check(row["present"] and row["count"] == len(wanted) and row["indices"] == wanted, row)
    groups = result["face_sets"]
    check(groups["present"] and groups["total"] == len(set(sets)), groups)
    for row, value in zip(groups["items"], sorted(set(sets)), strict=True):
        ids = [i for i, v in enumerate(sets) if v == value]
        check((row["id"], row["count"], row["hidden"], row["indices"]) ==
              (value, len(ids), int(2 in ids), ids), row)
    return dict(mean=data["mean"], nonzero=data["nonzero"]["count"], full=data["full"]["count"],
                face_sets=groups["items"], hidden=[hidden[k]["count"] for k in ("vertices", "edges", "faces")])


def verify(uid, peer, original_uid, original, mask, sets):
    obj, control = target(uid), target(peer)
    mesh = obj.data
    check(mesh != control.data and mesh.users == control.data.users == 1, "mesh ownership")
    check(mesh.shape_keys != control.data.shape_keys and mesh.shape_keys.user == mesh, "key ownership")
    check(control.data.session_uid == original_uid and details(control.data) == original,
          "shared original changed")
    check([g.name for g in obj.vertex_groups] == ["Weight"], "vertex group changed")
    check(details(mesh) == dict(original, mask=mask, sets=sets), "copy mismatch")
    owner = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check(owner.is_evaluated and owner.original == obj and owner.data.vertices[0].co.z == 0.25
          and len(owner.data.vertices) == 16 and len(owner.data.polygons) == 6, "evaluated geometry")
    return inspect(uid, mask, sets)


def plan(uid, attribute, indices, value, **options):
    return success(bt.plan_sculpt_edit(uid=uid, attribute=attribute, indices=indices, value=value, **options))


def blocked(request):
    check(request["status"] == "BLOCKED" and not request["ready"] and request["blockers"], request)
    failure(bt.model(plan=request), "SCULPT_BLOCKED")


def apply(request, count, keep=True):
    check(request["ready"] and request["changed_count"] == count, request)
    result = success(bt.model(plan=request, keep=True) if keep else bt.model(plan=request))
    check(result["restored"] != keep and bool(result["recovery"]) == keep
          and result["changed_count"] == count and result["attributes_verified"]
          and not result["geometry_changed"] and result["before"] == result["after"], result)
    return result


def missing(uid, before):
    original = details(target(uid).data)
    check(original["mask"] is None and original["sets"] is None and not any(original["hidden"]), original)
    blank = success(bt.sculpt(uid=uid))
    check(not blank["mask"]["present"] and blank["mask"]["mean"] is None
          and not blank["face_sets"]["present"] and not blank["face_sets"]["items"]
          and all(not row["present"] and not row["count"] for row in blank["hidden"].values()), blank)
    for key, name, value, values in (("MASK", "mask", 0.5, [0, 0.5] + [0] * 6),
                                     ("FACE_SET", "sets", 7, [1, 7, 1])):
        blocked(plan(uid, key, [1], value))
        request = plan(uid, key, [1], value, create=True)
        check(request["create_layer"] and not request["shared"] and state() == before, request)
        result = apply(request, 1)
        check(details(target(uid).data) == dict(original, **{name: values}), "unexpected layer defaults")
        success(bt.restore_model(token=result["recovery"]))
        check(state() == before, "creation restoration")


def faults(request, before):
    from BlenderTools import _core, _sculpt_edit

    attach = _sculpt_edit._attach
    for code in ("CHANGE_FAILED", "TIMEOUT"):
        with patch.object(_core, "monotonic", return_value=0) as clock:
            def interrupt(obj, mesh):
                attach(obj, mesh)
                if code == "CHANGE_FAILED":
                    raise RuntimeError("interrupt after attach")
                clock.return_value = 6

            with patch.object(_sculpt_edit, "_attach", side_effect=interrupt) as write:
                failed = bt.model(plan=request, keep=True)
                failure(failed, code)
                check(write.call_count == 1 and failed["error"]["details"]["restored"]
                      and state() == before, "fault restoration")


def exercise(uid, peer, before):
    original_uid = target(peer).data.session_uid
    original = before["details"][original_uid]
    check(original["mask"] == MASK and original["sets"] == SETS and original["uv"] == {"Base": BASE},
          original)
    page = success(bt.sculpt(uid=uid, limit=1))
    check(page["face_sets"]["next_offset"] == 1 and page["face_sets"]["items"][0]["id"] == 2
          and page["mask"]["nonzero"]["truncated"] and page["mask"]["nonzero"]["indices"] == [1]
          and page["hidden"]["vertices"]["indices"] == [3], page)
    groups = success(bt.sculpt(uid=uid, offset=1, limit=1))["face_sets"]
    row, = groups["items"]
    check(groups["next_offset"] is None and row["id"] == 4 and row["indices"] == [1]
          and row["truncated"] and row["count"] == 2 and row["hidden"] == 1, groups)
    blocked(plan(uid, "MASK", [0, 3], 0.5))
    blocked(plan(uid, "FACE_SET", [0, 2], 7))
    for noop in (plan(uid, "MASK", [1], 0.25), plan(uid, "FACE_SET", [1], 4)):
        check(not noop["ready"] and noop["status"] == "NO_CHANGE", noop)
        failure(bt.model(plan=noop), "NO_CHANGE")
    request = plan(uid, "MASK", [0, 1, 2], 0.5, limit=1)
    check(request["shared"] and not request["create_layer"] and state() == before, "preflight")
    apply(request, 2, keep=False)
    check(state() == before, "preview restoration")
    faults(request, before)
    first = apply(request, 2)
    masked = [0.5, 0.5] + MASK[2:]
    evaluated = first["after"]
    check((evaluated["vertices"], evaluated["polygons"], evaluated["bounds"]["max"][2]) ==
          (16, 6, 0.25), evaluated)
    a = verify(uid, peer, original_uid, original, masked, SETS)
    failure(bt.model(plan=request), "STALE_PLAN")
    nested = plan(uid, "FACE_SET", [0, 2], 7, include_hidden=True)
    check(not nested["shared"] and not nested["create_layer"], nested)
    second = apply(nested, 2)
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    b = verify(uid, peer, original_uid, original, masked, [7, 4, 7])
    success(bt.restore_model(token=second["recovery"]))
    check(verify(uid, peer, original_uid, original, masked, SETS) == a, "nested restoration")
    # 保留期间外部修改非目标点。计划和恢复都必须拒绝覆盖。
    target(uid).data.attributes[".sculpt_mask"].data[4].value = 1
    failure(bt.model(plan=nested), "STALE_PLAN")
    failure(bt.restore_model(token=first["recovery"]), "RESTORE_CONFLICT")
    check(target(uid).data.attributes[".sculpt_mask"].data[4].value == 1, "external value lost")
    target(uid).data.attributes[".sculpt_mask"].data[4].value = MASK[4]
    bpy.context.view_layer.update()
    success(bt.restore_model(token=first["recovery"]))
    failure(bt.restore_model(token=first["recovery"]), "UNKNOWN_RECOVERY")
    return dict(masked=a, regrouped=b, changed_count=[first["changed_count"], second["changed_count"]],
                evaluated={k: evaluated[k] for k in ("vertices", "polygons", "bounds")},
                shared_unchanged=True, hidden_blocked=True, injected_restored=True, timeout_restored=True,
                stale_refused=True, nested_restored=True, external_conflict=True, geometry_changed=False)


def run(root):
    from BlenderTools import _changes

    path = root / "baseline.blend"
    uid, peer, plain = build(path)
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = state()
    original = inspect(uid, MASK, SETS)
    check(state() == before and bpy.data.is_dirty == dirty, "query changed state")
    missing(plain, before)
    effects = exercise(uid, peer, before)
    check(inspect(uid, MASK, SETS) == original and state() == before and not _changes._pending,
          "final restoration")
    check(digest(path) == fingerprint and bpy.data.is_dirty == dirty, "baseline changed")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  original=original, effects=effects, shared_owners=2, missing_layers_restored=True,
                  preview_restored=True, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (root / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_SCULPT=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_uv import BASE, FACES, POINTS, attributes
    import BlenderTools as bt

    run(destination(__file__))
