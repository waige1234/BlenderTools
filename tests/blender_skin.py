"""第三阶段第二批。工厂后台创建真实绑定、诊断和锁定权重对照。"""

import json
import os
from pathlib import Path
import sys


NAMES = ("A", "B", "C", "D", "E", "Helper", "Loose", "Mask", "Empty")
ROWS = (
    {}, {"Helper": 1}, {"Loose": 0.75, "Mask": 0.5}, {"A": 0.25, "B": 0.75},
    {"A": 0.25, "B": 0.25}, {"A": 0.75, "C": 0.5},
    {"A": 0.125, "B": 0.25, "C": 0.125, "D": 0.25, "E": 0.25}, {"B": 0.0},
    {"A": 0.5}, {"B": 0.5, "D": 0.125, "E": 0.125, "Helper": 0.25, "Loose": 0.75},
    {"A": 0.5, "C": 0.5, "D": 0.125}, {"B": 0.75, "D": 0.75},
)


def weights(obj):
    return [{obj.vertex_groups[e.group].name: e.weight for e in v.groups} for v in obj.data.vertices]


def state(obj):
    return (snapshot(), weights(obj), [(g.name, g.index, g.lock_weight) for g in obj.vertex_groups],
            obj.vertex_groups.active_index, bpy.data.is_dirty)


def inspect(obj, rig):
    uid, rid = obj.session_uid, rig.session_uid
    before = state(obj)
    bound = success(bt.bindings(uid=uid, fields=bt.help("bindings")["fields"]))
    target, = bound["items"]
    check(bound["locked_groups"] == 3 and bound["vertex_groups"] == 9
          and target["index"] == 1 and target["object"]["uid"] == rid and target["available"]
          and target["data_uid"] == rig.data.session_uid and target["bone_total"] == 6
          and target["deform_total"] == 5 and target["mask_exists"] and target["invert_vertex_group"], bound)
    settings = success(bt.modifiers(uid=uid))["items"][1]["settings"]
    check(settings["object"] == target["object"] and settings["vertex_group"] == "Mask", settings)
    groups = success(bt.weight_groups(uid=uid, armature_uid=rid, fields=bt.help("weight_groups")["fields"]))
    check(groups["group_counts"] == dict(DEFORM=5, AUXILIARY=1, UNMATCHED=3), groups)
    check([g["name"] for g in groups["items"] if g["locked"]] == ["A", "C", "Helper"], groups)
    orphan = success(bt.weight_groups(uid=uid, kind="UNMATCHED", limit=2))
    check(orphan["total"] == 3 and orphan["next_offset"] == 2
          and [g["name"] for g in orphan["items"]] == ["Loose", "Mask"] and orphan["items"][1]["mask"], orphan)
    empty, = success(bt.weight_groups(uid=uid, kind="UNMATCHED", offset=2))["items"]
    check(empty["name"] == "Empty" and empty["assignments"] == 0, empty)
    b = groups["items"][1]
    check(b["assignments"] == b["positive"]+1 and 7 not in b["vertices"], b)
    full = success(bt.weights(uid=uid, modifier="Bind", armature_uid=rid, limit=20,
                              fields=bt.help("weights")["fields"]))
    cases = {"unbound": [0, 1, 2, 7], "sum_anomalies": [4, 5, 8, 9, 10, 11], "over_limit": [6]}
    check(full["affected"] == 11 and full["total"] == 12 and full["settings"] == settings, full)
    for key, indices in cases.items():
        check(full[key] == dict(count=len(indices), indices=indices, truncated=False), full[key])
    rows = full["items"]
    check(rows[7]["entries"][0]["weight"] == 0 and rows[6]["influences"] == 5, rows[6:8])
    check(rows[9]["weight_sum"] == 0.75 and rows[9]["influences"] == 3, rows[9])
    for i, reason in ((1, "UNBOUND"), (5, "LOCKED_SUM_EXCEEDED"), (6, "OVER_LIMIT"),
                      (8, "NO_ADJUSTABLE"), (10, "NO_REMAINDER")):
        p = rows[i]["preview"]
        check(p["status"] == "BLOCKED" and reason in p["blockers"] and not p["changes"], p)
    check(rows[3]["preview"]["status"] == "NO_CHANGE", rows[3])
    proposals = [r["index"] for r in rows if r["preview"]["status"] == "READY"]
    check(proposals == [4, 9, 11], proposals)
    for row in rows:
        for change in row["preview"]["changes"]:
            check(change["name"] in ("B", "D", "E") and not obj.vertex_groups[change["index"]].lock_weight,
                  "locked or non-deforming proposal")
    tiny = success(bt.weights(uid=uid, issue="SUM", offset=3, limit=1, fields=["index", "entries", "preview"]))
    point, = tiny["items"]
    check(tiny["total"] == 6 and tiny["next_offset"] == 4 and tiny["unbound"]["count"] == 4
          and tiny["sum_anomalies"]["indices"] == [4] and tiny["sum_anomalies"]["truncated"]
          and point["index"] == 9 and point["entries_truncated"] and point["entry_total"] == 5
          and point["preview"]["change_total"] == 3 and point["preview"]["changes_truncated"], tiny)
    alt = success(bt.weights(uid=uid, max_influences=2, tolerance=0.25))
    check(alt["over_limit"]["indices"] == [6, 9, 10] and alt["sum_anomalies"]["indices"] == [4, 8, 11], alt)
    check(success(bt.weights(uid=uid, issue="ANY"))["total"] == 11 and state(obj) == before,
          "inspection touched data")
    # 仅在本次独立样例中用宿主 API 验证预览数值。公开工具不写权重。
    change, = rows[4]["preview"]["changes"]
    check(change == dict(index=1, name="B", before=0.25, after=0.75), change)
    group = obj.vertex_groups["B"]
    check(not group.lock_weight and obj.data.users == 1 and weights(obj) == list(ROWS), "unsafe test edit")
    try:
        group.add([4], change["after"], "REPLACE")
        bpy.context.view_layer.update()
        expected = list(ROWS)
        expected[4] = dict(ROWS[4], B=0.75)
        check(weights(obj) == expected and state(obj)[2:] == before[2:], "other assignment changed")
        fixed = success(bt.weights(uid=uid, offset=4, limit=1, fields=["preview"]))
        check(fixed["sum_anomalies"]["count"] == 5
              and fixed["items"][0]["preview"]["status"] == "NO_CHANGE", fixed)
    finally:
        check(not group.lock_weight and group.weight(4) == change["after"], "test edit conflict")
        group.add([4], change["before"], "REPLACE")
        bpy.context.view_layer.update()
    check(state(obj) == before, "lock test restoration")
    return dict(**cases, affected=full["affected"], groups=groups["group_counts"], ready=proposals,
                changed=change, locked_preserved=True, paged=True, restored=True)

def modes(uid, rid):
    """只在合成样本显式切换上下文，核实三个入口不会代替调用者切模式。"""
    c = bpy.context
    view = c.view_layer

    def activate(expected):
        for o in list(c.selected_objects):
            o.select_set(False)
        target = next(o for o in view.objects if o.session_uid == expected)
        target.select_set(True)
        view.objects.active = target
        view.update()

    def switch(expected, mode):
        check(c.active_object.session_uid == expected and bpy.ops.object.mode_set.poll(), "mode poll")
        check(bpy.ops.object.mode_set(mode=mode) == {"FINISHED"}, "mode switch")
        view.update()
        check(c.active_object.session_uid == expected and c.active_object.mode == mode, "mode identity")

    def compare(mode):
        target = next(o for o in view.objects if o.session_uid == uid)
        before = state(target)
        result = bt.batch([dict(tool=k, args=dict(uid=uid)) for k in ("bindings", "weight_groups", "weights")])
        check(result["ok"] and result["completed"] == 3 and result["results"][2]["data"]["affected"] == 11
              and state(target) == before and c.mode == mode, result)

    switch(rid, "POSE")
    compare("POSE")
    switch(rid, "OBJECT")
    activate(uid)
    switch(uid, "EDIT")
    for name in ("bindings", "weight_groups", "weights"):
        failure(bt.call(name, uid=uid), "WRONG_MODE")
    switch(uid, "OBJECT")
    switch(uid, "WEIGHT_PAINT")
    compare("PAINT_WEIGHT")
    switch(uid, "OBJECT")
    check(weights(c.active_object) == list(ROWS), "mode transfer changed weights")
    activate(rid)


def diagnose():

    c, d = bpy.context, bpy.data
    layer = c.view_layer
    before = snapshot()
    rig = d.objects.new("BT_Binding", d.armatures.new("BT_Rest"))
    c.scene.collection.objects.link(rig)
    layer.update()
    rid, aid = rig.session_uid, rig.data.session_uid
    for other in list(c.selected_objects):
        other.select_set(False)
    rig.select_set(True)
    layer.objects.active = rig
    layer.update()
    check(c.active_object == rig and bpy.ops.object.mode_set.poll(), "rig mode")
    check(bpy.ops.object.mode_set(mode="EDIT") == {"FINISHED"}, "edit mode")
    for i, name in enumerate(NAMES[:6]):
        bone = c.active_object.data.edit_bones.new(name)
        bone.head, bone.tail = (i, 0, 0), (i, 1, 0)
        bone.use_deform = name != "Helper"
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "exit")
    layer.update()
    rig = c.active_object
    check(rig.session_uid == rid and rig.data.session_uid == aid, "rig identity")
    mesh = d.meshes.new("BT_Weights")
    mesh.from_pydata([(i % 4, i // 4, 0) for i in range(len(ROWS))], [],
                     [(i, i+1, i+5, i+4) for i in (0, 1, 2, 4, 5, 6)])
    mesh.update()
    obj = d.objects.new("BT_Skin", mesh)
    c.scene.collection.objects.link(obj)
    obj.parent = rig
    layer.update()
    uid, mid = obj.session_uid, mesh.session_uid
    for name in NAMES:
        group = obj.vertex_groups.new(name=name)
        for i, values in enumerate(ROWS):
            if name in values:
                group.add([i], values[name], "REPLACE")
        group.lock_weight = name in {"A", "C", "Helper"}
    parent = success(bt.bindings(uid=uid))
    check(not parent["total"] and parent["parent"]["uid"] == rid, parent)
    failure(bt.weights(uid=uid), "NO_BINDING")
    obj.modifiers.new("Before", "MIRROR").show_viewport = False
    mod = obj.modifiers.new("Bind", "ARMATURE")
    check(success(bt.bindings(uid=uid))["items"][0]["status"] == "NO_TARGET", "missing target")
    failure(bt.weights(uid=uid), "BINDING_UNAVAILABLE")
    mod.object = rig
    mod.vertex_group, mod.invert_vertex_group = "Mask", True
    mod.use_vertex_groups, mod.use_bone_envelopes = True, False
    other = obj.modifiers.new("Disabled", "ARMATURE")
    other.object, other.show_viewport = rig, False
    other.use_vertex_groups, other.use_bone_envelopes = False, True
    layer.update()
    page = success(bt.bindings(uid=uid, offset=1, limit=1))
    check(page["total"] == 2 and not page["items"][0]["show_viewport"]
          and page["items"][0]["index"] == 2, page)
    failure(bt.weights(uid=uid, armature_uid=rid), "AMBIGUOUS_BINDING")
    failure(bt.weight_groups(uid=uid), "AMBIGUOUS_BINDING")
    failure(bt.weights(uid=uid, modifier="Bind", armature_uid=uid), "IDENTITY_MISMATCH")
    configured = success(bt.weights(uid=uid, modifier="Disabled", armature_uid=rid))
    check(not configured["show_viewport"] and not configured["settings"]["use_vertex_groups"]
          and configured["settings"]["use_bone_envelopes"], configured)
    obj.modifiers.remove(other)
    layer.update()
    audit = inspect(obj, rig)
    modes(uid, rid)
    obj = next(o for o in layer.objects if o.session_uid == uid)
    rig = next(o for o in layer.objects if o.session_uid == rid)
    mesh = obj.data
    check(obj.session_uid == uid and obj.data.session_uid == mid and obj.users == 1
          and list(obj.users_collection) == [c.scene.collection], "mesh ownership")
    d.objects.remove(obj, do_unlink=True)
    check(mesh.users == 0 and not d.user_map(subset=[mesh])[mesh], "mesh conflict")
    d.meshes.remove(mesh, do_unlink=False)
    data = rig.data
    check(rig.session_uid == rid and data.session_uid == aid and rig.users == 1
          and list(rig.users_collection) == [c.scene.collection], "armature ownership")
    d.objects.remove(rig, do_unlink=True)
    check(data.users == 0 and not d.user_map(subset=[data])[data], "armature conflict")
    d.armatures.remove(data, do_unlink=False)
    selected = {row[0] for row in before["objects"] if row[1]}
    for item in layer.objects:
        if item.session_uid in selected:
            item.select_set(True)
        if item.session_uid == before["context"][-1]:
            layer.objects.active = item
    layer.update()
    check(snapshot() == before, "factory snapshot")
    return dict(audit, parent_only=True, missing_target=True, ambiguous_refused=True,
                modes=["OBJECT", "POSE", "PAINT_WEIGHT"], edit_refused=True)


def run(folder):
    path = folder / "baseline.blend"
    check(bpy.context.mode == "OBJECT" and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "factory baseline only")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = snapshot()
    check(not success(bt.objects(type="ARMATURE", scope="SCENE"))["total"], "expected no rigs")
    check(not success(bt.bindings())["total"], "unexpected armature modifier")
    failure(bt.weights(), "NO_BINDING")
    failure(bt.weight_groups(), "NO_BINDING")
    audit = diagnose()
    skin = skin_deform.exercise(bt, bpy, check, success)
    check(snapshot() == before and digest(path) == fingerprint and not bpy.data.armatures,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  audit=audit, skin=skin, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_SKIN=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt
    import skin_deform

    run(destination(__file__))
