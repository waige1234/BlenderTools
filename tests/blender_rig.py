"""独立工厂场景。两套不同骨长的骨架、共享静止数据的对照和单骨蒙皮。"""

import json
import math
import os
from pathlib import Path
import sys


EPS = 2e-5


def active(uid, mode):
    c = bpy.context
    obj = c.active_object
    check(obj is not None and obj.session_uid == uid and obj.mode == mode
          and c.selected_objects == [obj], "active armature identity")
    return obj


def select(obj):
    c = bpy.context
    check(c.mode == "OBJECT", "selection in wrong mode")
    for other in list(c.selected_objects):
        other.select_set(False)
    obj.select_set(True)
    c.view_layer.objects.active = obj
    c.view_layer.update()


def switch(uid, start, end):
    active(uid, start)
    check(bpy.ops.object.mode_set.poll(), "mode poll")
    check(bpy.ops.object.mode_set(mode=end) == {"FINISHED"}, "mode switch")
    bpy.context.view_layer.update()
    return active(uid, end)


def link(name, data):
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def remove(uid, mid):
    obj = next(o for o in bpy.context.view_layer.objects if o.session_uid == uid)
    check(bpy.context.mode == obj.mode == "OBJECT" and obj.data.session_uid == mid
          and obj.users == 1 and list(obj.users_collection) == [bpy.context.scene.collection],
          "object cleanup conflict")
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if not data.users:
        check(not bpy.data.user_map(subset=[data])[data], "armature still referenced")
        bpy.data.armatures.remove(data, do_unlink=False)


def build(name, lengths):
    obj = link(name, bpy.data.armatures.new(name + "_Rest"))
    uid, mid = obj.session_uid, obj.data.session_uid
    select(obj)
    check(not success(bt.armature(uid=uid))["total"] and not success(bt.pose_bones(uid=uid))["total"]
          and not success(bt.bone_collections(uid=uid))["total"], "expected empty armature")
    failure(bt.armature(uid=uid, source="EDIT"), "WRONG_MODE")
    main = obj.data.collections.new("Main")
    ends = obj.data.collections.new("Ends", parent=main)
    obj.data.collections.new("Empty")
    edit = switch(uid, "OBJECT", "EDIT").data.edit_bones
    root = edit.new("Root")
    root.head, root.tail = (0, 0, 0), (0, lengths[0], 0)
    root.use_deform = False
    main.assign(root)
    child = edit.new("Child")
    child.head, child.tail = root.tail, (0, sum(lengths), 0)
    child.parent, child.use_connect = root, True
    child.roll = 0
    main.assign(child)
    ends.assign(child)
    fields = bt.help("armature")["fields"]
    editing = success(bt.armature(uid=uid, source="EDIT", fields=fields))
    check(editing["mode"] == "EDIT" and editing["bone_total"] == 2
          and editing["items"][1]["tail"] == [0, sum(lengths), 0]
          and set(editing["items"][1]["collections"]) == {"Main", "Ends"}, editing)
    failure(bt.armature(uid=uid), "WRONG_MODE")
    failure(bt.pose_bones(uid=uid), "WRONG_MODE")
    failure(bt.constraints(uid=uid), "WRONG_MODE")
    failure(bt.bone_collections(uid=uid), "WRONG_MODE")
    active(uid, "EDIT")
    obj = switch(uid, "EDIT", "OBJECT")
    rest = success(bt.armature(uid=uid, fields=fields))
    a, b = rest["items"]
    check(rest["root_total"] == 1 and not a["deform"] and b["deform"] and b["connected"]
          and b["parent"] == "Root" and b["depth"] == 1 and b["matrix"] == editing["items"][1]["matrix"]
          and b["head"] == [0, lengths[0], 0] and b["tail"] == [0, sum(lengths), 0], rest)
    page = success(bt.armature(uid=uid, limit=1, offset=1, fields=["name", "collections"]))
    check(page["items"][0]["collections_truncated"] and page["items"][0]["collection_total"] == 2, page)
    groups = success(bt.bone_collections(uid=uid, fields=bt.help("bone_collections")["fields"]))
    items = {row["name"]: row for row in groups["items"]}
    check(groups["total"] == 3 and set(items["Main"]["bones"]) == {"Root", "Child"}
          and items["Ends"]["parent"] == "Main" and items["Ends"]["depth"] == 1
          and items["Ends"]["bones"] == ["Child"] and not items["Empty"]["bones"], groups)
    failure(bt.pose_bones(uid=uid, bone="Missing"), "BONE_NOT_FOUND")
    return obj, (uid, mid)


def pose(uid, space, bone="Child"):
    page = success(bt.pose_bones(uid=uid, bone=bone, space=space, fields=bt.help("pose_bones")["fields"]))
    row, = page["items"]
    check(page["total"] == 1 and page["space"] == space and row["name"] == bone, page)
    return row


def expected(space, angle):
    # 独立推导，骨长为 2、1，父骨绕 Z 旋转 90 度并平移 X=1。
    # 骨架对象自身旋转 90 度、等比缩放 2、平移 (5,3,1)。
    head, degrees, scale = {
        "LOCAL": ([0, 0, 0], angle - 90, 1),
        "PARENT": ([0, 2, 0], angle - 90, 1),
        "LOCAL_WITH_PARENT": ([-1, -2, 0], angle, 1),
        "POSE": ([-1, 0, 0], angle, 1),
        "WORLD": ([5, 1, 1], angle + 90, 2),
    }[space]
    rad = math.radians(degrees)
    x, y = scale * math.cos(rad), scale * math.sin(rad)
    return [[x, -y, 0, head[0]], [y, x, 0, head[1]], [0, 0, scale, head[2]], [0, 0, 0, 1]]


def sample(uid, angle):
    before = snapshot()
    dirty = bpy.data.is_dirty
    end_error = angle_error = matrix_error = 0
    readings = {}
    for space in bt.help("pose_bones")["spaces"]:
        row = pose(uid, space)
        want = expected(space, angle)
        mat = row["matrix"]
        head = [r[3] for r in want[:3]]
        tail = [r[3] + r[1] for r in want[:3]]
        err = max(abs(a-b) for x, y in zip(mat, want, strict=True) for a, b in zip(x, y, strict=True))
        end = max(math.dist(row["head"], head), math.dist(row["tail"], tail))
        diff = math.atan2(mat[1][0], mat[0][0]) - math.atan2(want[1][0], want[0][0])
        rot = abs(math.remainder(diff, 2 * math.pi))
        check(max(err, end, rot) < EPS, (space, angle, err, end, rot, mat, want))
        check(row["rotation_mode"] == "XYZ" and abs(row["rotation"][2]+math.pi/6) < EPS
              and row["locks"]["location"] == [True, False, True]
              and row["rest_matrix"][1][3] == 2 and abs(row["matrix_basis"][1][0]+0.5) < EPS
              and abs(row["length"]-math.dist(head, tail)) < EPS, row)
        matrix_error, end_error, angle_error = max(matrix_error, err), max(end_error, end), max(angle_error, rot)
        readings[space] = dict(head=row["head"], tail=row["tail"])
    check(snapshot() == before and dirty == bpy.data.is_dirty, "query changed sample")
    return dict(spaces=readings, matrix_error=matrix_error, end_error=end_error, angle_error=angle_error,
                raw_z=-30, pose_z=angle)


def chains():
    c = bpy.context
    before = snapshot()
    armatures = {item.session_uid for item in bpy.data.armatures}
    source, ids_b = build("BT_Long", (3, 2))
    source.pose.bones["Root"].rotation_mode = "XYZ"
    source.pose.bones["Root"].rotation_euler.z = math.pi / 2
    obj, ids_a = build("BT_Short", (2, 1))
    uid = ids_a[0]
    obj.location = (5, 3, 1)
    obj.rotation_euler.z = math.pi / 2
    obj.scale = (2, 2, 2)
    peer = link("BT_Shared", obj.data)
    ids_peer = (peer.session_uid, ids_a[1])
    root, child = obj.pose.bones["Root"], obj.pose.bones["Child"]
    root.location.x = 1
    root.rotation_mode = "XYZ"
    root.rotation_euler.z = math.pi / 2
    child.rotation_mode = "XYZ"
    child.rotation_euler.z = -math.pi / 6
    child.lock_location = (True, False, True)
    c.view_layer.update()
    peer_rest = pose(ids_peer[0], "WORLD")
    source_pose = pose(ids_b[0], "POSE")
    check(peer_rest["tail"] == [0, 3, 0] and math.dist(source_pose["tail"], [-5, 0, 0]) < EPS,
          (peer_rest, source_pose))
    identity = success(bt.armature(uid=uid, limit=1))
    check(identity["shared"] and identity["owner_total"] == 2 and identity["owners_truncated"]
          and identity["next_offset"] == 1, identity)
    baseline = sample(uid, 60)
    control = obj.constraints.new("LIMIT_LOCATION")
    control.mute = True
    con = child.constraints.new("COPY_ROTATION")
    con.target, con.subtarget = source, "Root"
    con.owner_space = con.target_space = "LOCAL"
    con.mix_mode = "REPLACE"
    c.view_layer.update()
    current = switch(uid, "OBJECT", "POSE")
    stack = success(bt.constraints(uid=uid, bone="Child", fields=bt.help("constraints")["fields"]))
    item, = stack["items"]
    check(stack["mode"] == "POSE" and stack["owner"] == "POSE_BONE" and item["type"] == "COPY_ROTATION"
          and item["target"]["uid"] == ids_b[0] and item["subtarget"] == "Root"
          and item["settings"]["mix_mode"] == "REPLACE" and item["evaluated"]["is_valid"]
          and item["target_space"] == item["owner_space"] == "LOCAL", stack)
    check(not success(bt.constraints(uid=uid, bone="Root"))["items"], "wrong owner")
    obj_stack = success(bt.constraints(uid=uid))
    check(obj_stack["owner"] == "OBJECT" and obj_stack["items"][0]["type"] == "LIMIT_LOCATION"
          and obj_stack["items"][0]["evaluated"]["mute"], obj_stack)
    local = sample(uid, 180)
    con = current.pose.bones["Child"].constraints[0]
    con.owner_space = con.target_space = "WORLD"
    c.view_layer.update()
    world = sample(uid, 0)
    changed, = success(bt.constraints(uid=uid, bone="Child"))["items"]
    check(changed["target_space"] == changed["owner_space"] == "WORLD", changed)
    con.influence = 0.5
    c.view_layer.update()
    half = sample(uid, 30)
    partial = success(bt.constraints(uid=uid, bone="Child"))["items"][0]
    check(partial["influence"] == partial["evaluated"]["influence"] == 0.5, partial)
    con.influence = 1
    con.mute = True
    c.view_layer.update()
    muted = sample(uid, 60)
    check(success(bt.constraints(uid=uid, bone="Child"))["items"][0]["evaluated"]["mute"], "mute")
    check(muted == baseline and pose(ids_peer[0], "WORLD") == peer_rest
          and pose(ids_b[0], "POSE") == source_pose, "peer or source affected")
    # 复核同一姿势骨上的第二个约束及其目标，不同于独立的对象约束栈。
    stack = current.pose.bones["Child"].constraints
    follow = stack.new("COPY_LOCATION")
    follow.target, follow.subtarget, follow.mute = source, "Child", True
    c.view_layer.update()
    page = success(bt.constraints(uid=uid, bone="Child", limit=1))
    check(page["total"] == 2 and page["next_offset"] == 1 and page["items"][0]["index"] == 0, page)
    next_row, = success(bt.constraints(uid=uid, bone="Child", offset=1, limit=1))["items"]
    check(next_row["index"] == 1 and next_row["type"] == "COPY_LOCATION"
          and next_row["subtarget"] == "Child" and next_row["evaluated"]["mute"], next_row)
    stack.remove(follow)
    current = switch(uid, "POSE", "OBJECT")
    check(current.data.session_uid == ids_a[1], "armature changed")
    current.pose.bones["Child"].constraints.remove(current.pose.bones["Child"].constraints[0])
    current.constraints.remove(current.constraints[0])
    c.view_layer.update()
    check(sample(uid, 60) == baseline and not success(bt.constraints(uid=uid))["items"]
          and not success(bt.constraints(uid=uid, bone="Child"))["items"], "stack restoration")
    current.data.pose_position = "REST"
    c.view_layer.update()
    displayed = success(bt.pose_bones(uid=uid, bone="Child"))
    check(displayed["pose_position"] == "REST" and displayed["items"][0]["tail"] == [0, 3, 0]
          and success(bt.armature(uid=ids_peer[0]))["pose_position"] == "REST", displayed)
    current.data.pose_position = "POSE"
    c.view_layer.update()
    check(sample(uid, 60) == baseline and pose(ids_peer[0], "WORLD") == peer_rest, "pose display restoration")
    select(next(o for o in c.view_layer.objects if o.session_uid == before["context"][-1]))
    remove(*ids_peer)
    remove(*ids_a)
    remove(*ids_b)
    c.view_layer.update()
    check(snapshot() == before and {a.session_uid for a in bpy.data.armatures} == armatures,
          "chain cleanup")
    return dict(baseline=baseline, local=local, world=world, half=half, muted=muted, lengths=[[2, 1], [3, 2]],
                stack_paged=True, rest_display_checked=True,
                edit_checked=True, collections=3, shared_unchanged=True, restored=True)


def run(folder):
    path = folder / "baseline.blend"
    check(bpy.context.mode == "OBJECT" and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "factory baseline only")
    status = bpy.ops.wm.save_as_mainfile(filepath=str(path))
    check(status == {"FINISHED"} and path.samefile(bpy.data.filepath), "save failed")
    fingerprint, dirty = digest(path), bpy.data.is_dirty
    before = snapshot()
    check(not success(bt.objects(type="ARMATURE", scope="SCENE"))["total"], "expected no rigs")
    for tool in ("armature", "bone_collections", "pose_bones", "constraints"):
        failure(bt.call(tool), "NOT_ARMATURE")
    chain = chains()
    skin = rig_deform.exercise(bt, bpy, check, success)
    check(snapshot() == before and digest(path) == fingerprint and not bpy.data.armatures,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=bpy.data.is_dirty,
                  chains=chain, skin=skin, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_RIG=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    import BlenderTools as bt
    import rig_deform

    run(destination(__file__))
