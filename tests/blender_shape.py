"""第三阶段第四批。检查相对形态键、遮罩、骨架求值和独立副本恢复。"""

from copy import deepcopy
import json
from math import dist
import os
from pathlib import Path
import sys
from unittest.mock import patch


INDICES = (1, 2, 4)
DELTA = (1.0, 0.0, 0.5)
MASK = (0, 0.5, 0, 0, 1, 0)


def detail_point(i, changed):
    x, y, z = _shape(i, 1)
    if i in (1, 4):
        y += 1
    if i in changed:
        x += DELTA[0]
        y += DELTA[1]
        z += DELTA[2]
    return x, y, z


def setup():
    rig, skin, peer = fixture.setup()
    mask = skin.vertex_groups["Mask"]
    mask.add([2], 0.0, "REPLACE")
    mask.add([4], 1.0, "REPLACE")
    detail = skin.shape_key_add(name="Detail", from_mix=False)
    offset = skin.data.shape_keys.key_blocks["Offset"]
    offset.value = 0.25
    detail.relative_key = offset
    detail.vertex_group = "Mask"
    detail.value = 0.5
    for i in range(len(BASE)):
        detail.data[i].co = detail_point(i, ())
    # 指定目标与活动键有意不同。对照对象和网格编辑目标均保持未选中。
    skin.active_shape_key_index = 1
    bpy.context.view_layer.update()
    check(skin.active_shape_key == offset and not skin.select_get() and not peer.select_get(),
          "unexpected shape context")
    return rig, skin, peer


def sample(skin, peer):
    state = fixture.sample(skin, peer)
    for name, obj in (("skin", skin), ("peer", peer)):
        state[name].update(active_key=obj.active_shape_key_index, only=obj.show_only_shape_key,
                           selection=[k.select for k in obj.data.shape_keys.key_blocks],
                           settings=[(k.mute, k.lock_shape, k.slider_min, k.slider_max, k.interpolation)
                                     for k in obj.data.shape_keys.key_blocks])
    return state


def expected(i, changed, armature):
    # 两个相对键分别使用直接父的差量。先取遮罩和滑块，再按三根变形骨的相对权重混合。
    base, parent, leaf = BASE[i], _shape(i, 1), detail_point(i, changed)
    x, y, z = (v + MASK[i] * (0.25*(u-v) + 0.5*(w-u))
               for v, u, w in zip(base, parent, leaf, strict=True))
    a, b, c = (fixture.ROWS[i].get(k, 0) for k in ("A", "B", "C"))
    total = a + b + c
    if not armature or not total:
        return _world((x, y, z))
    return _world((((b+c)*x - a*y)/total, (a*x + b*(y+1) + c*(y-1))/total, z + 2*b/total))


def compare(state, changed):
    errors = []
    for name, indices, armature in (("target", changed, True), ("control", (), False)):
        check(len(state[name]) == len(BASE), "changed vertex count")
        for i, xyz in enumerate(state[name]):
            wanted = expected(i, indices, armature)
            error = dist(xyz, wanted)
            check(error <= EPS, (name, i, xyz, wanted, error))
            errors.append(error)
    return max(errors)


def inspect(skin, changed):
    uid = skin.session_uid
    keys = success(bt.shape_keys(uid=uid))
    basis, offset, detail = keys["items"]
    check(keys["use_relative"] and keys["basis"] == "Basis" and keys["invalid_total"] == 0
          and keys["key_total"] == 3 and keys["key_uid"] == skin.data.shape_keys.session_uid
          and keys["shared"] == (not changed), keys)
    check(basis["is_basis"] and basis["depth"] == 0 and offset["relative_key"] == "Basis"
          and offset["dependent_total"] == 1 and detail["relative_key"] == "Offset"
          and detail["depth"] == 2 and detail["status"] == "OK" and detail["mask_exists"]
          and detail["vertex_group"] == "Mask" and detail["value"] == 0.5, keys)
    page = success(bt.shape_keys(uid=uid, offset=1, limit=1, fields=["name", "dependents"]))
    check(page["next_offset"] == 2 and page["items"][0]["dependents"] == ["Detail"], page)
    row, = success(bt.shape_keys(uid=uid, key="Detail", fields=[
        "name", "chain", "evaluated_value", "changed_count", "max_delta", "samples"]))["items"]
    indices = sorted(set(changed) | {1, 4})
    check(row["chain"] == ["Offset", "Basis"] and row["evaluated_value"] == 0.5
          and row["changed_count"] == len(indices)
          and [s["vertex"] for s in row["samples"]] == indices, row)
    distances = []
    for point in row["samples"]:
        i = point["vertex"]
        vector = [v - u for v, u in zip(detail_point(i, changed), _shape(i, 1), strict=True)]
        distances.append(dist(vector, (0, 0, 0)))
        check(point["delta"] == vector and abs(point["distance"] - distances[-1]) <= EPS, point)
    check(abs(row["max_delta"] - max(distances)) <= EPS, row)
    return row


def plan(skin, key="Detail", indices=INDICES, delta=DELTA):
    return success(bt.plan_shape_edit(uid=skin.session_uid, key=key, indices=list(indices),
                                      delta=list(delta), limit=1))


def guards(skin, peer, baseline, request):
    reasons = {}

    def block(label, reason, key="Detail"):
        result = plan(skin, key)
        check(result["status"] == "BLOCKED" and not result["ready"] and reason in result["blockers"],
              result)
        failure(bt.model(plan=result), "SHAPE_BLOCKED")
        reasons[label] = result["blockers"]

    def detail():
        return skin.data.shape_keys.key_blocks["Detail"]

    block("basis", "BASIS", "Basis")
    block("parent", "DEPENDENT_KEYS", "Offset")
    with fixture.temporary(detail, "lock_shape", True, skin):
        block("locked", "LOCKED_SHAPE")
    with fixture.temporary(lambda: skin, "show_only_shape_key", True, skin):
        block("pin", "PINNED_SHAPE")
    with fixture.temporary(detail, "vertex_group", "Unknown", skin):
        block("mask", "MISSING_MASK")
    with fixture.temporary(lambda: skin.data.shape_keys, "use_relative", False, skin):
        check(not success(bt.shape_keys(uid=skin.session_uid))["use_relative"], "absolute keys")
        block("absolute", "ABSOLUTE_KEYS")
    with fixture.temporary(detail, "value", 0.125, skin):
        failure(bt.model(plan=request), "STALE_PLAN")
    noop = plan(skin, delta=(0, 0, 0))
    check(noop["status"] == "NO_CHANGE" and not noop["ready"], noop)
    failure(bt.model(plan=noop), "NO_CHANGE")
    check(sample(skin, peer) == baseline, "guard restoration")
    return reasons


def faults(request, skin, peer, baseline):
    from BlenderTools import _shape_edit

    for hook, count in (("_write", 2), ("_attach", 1)):
        original = getattr(_shape_edit, hook)
        calls = 0

        def interrupt(*args):
            nonlocal calls
            original(*args)
            calls += 1
            if calls == count:
                raise RuntimeError("interrupted after " + hook)

        with patch.object(_shape_edit, hook, side_effect=interrupt):
            failed = bt.model(plan=request, keep=True)
        failure(failed, "CHANGE_FAILED")
        check(calls == count and failed["error"]["details"]["restored"]
              and sample(skin, peer) == baseline, ("failed compensation", hook, failed))


def conflicts(token, skin, peer, edited):
    def mask():
        index = peer.vertex_groups["Mask"].index
        return next(g for g in peer.data.vertices[1].groups if g.group == index)

    # 副本上的零遮罩点没有求值位移，仍须发现原始坐标被外改。原件的遮罩和相对键也要检查。
    for locate, key, value, owner in (
        (lambda: skin.data.shape_keys.key_blocks["Detail"].data[2].co, "z", 4.0, skin),
        (mask, "weight", 0.75, peer),
        (lambda: peer.data.shape_keys.key_blocks["Offset"], "value", 0.5, peer),
        (lambda: skin.data.shape_keys.key_blocks["Detail"], "select",
         not skin.data.shape_keys.key_blocks["Detail"].select, skin),
    ):
        with fixture.temporary(locate, key, value, owner):
            external = sample(skin, peer)
            check(external != edited and external["target"] == edited["target"], ("conflict", key))
            failure(bt.restore_model(token=token), "RESTORE_CONFLICT")
            check(sample(skin, peer) == external, ("conflict overwritten", key))
        check(sample(skin, peer) == edited, ("conflict cleanup", key))


def exercise(skin, peer):
    initial = sample(skin, peer)
    source = initial["skin"]
    check(source["users"] == 2 and source["mesh"] == initial["peer"]["mesh"]
          and source["key"] == initial["peer"]["key"] and source["active_key"] == 1
          and [row.get("Mask", 0) for row in source["weights"]] == list(MASK), "shared baseline")
    baseline_error = compare(initial, ())
    dirty = bpy.data.is_dirty
    original = inspect(skin, ())
    request = plan(skin)
    check(request["ready"] and request["changed_count"] == 3 and request["changes_truncated"]
          and request["zero_mask_count"] == 1 and request["changes"][0]["mask_weight"] == 0.5
          and len(request["changes"]) == 1 and sample(skin, peer) == initial
          and bpy.data.is_dirty == dirty, request)
    refusals = guards(skin, peer, initial, request)
    preview = success(bt.model(plan=request))
    check(preview["restored"] and not preview["recovery"] and preview["geometry_changed"]
          and preview["attributes_verified"] and sample(skin, peer) == initial, "preview restoration")
    faults(request, skin, peer, initial)
    effects = {}
    for label, indices, moves in (("zero", (2,), []), ("mixed", INDICES, [1, 4])):
        wanted = request if label == "mixed" else plan(skin, indices=indices)
        result = success(bt.model(plan=json.loads(json.dumps(wanted)), keep=True))
        token = result["recovery"]
        check(token and not result["restored"] and result["attributes_verified"]
              and result["changed_count"] == len(indices) and result["geometry_changed"] == bool(moves)
              and result["original_data_uid"] == source["mesh"], result)
        edited = sample(skin, peer)
        copy_uid, key_uid = result["copy_data_uid"], edited["skin"]["key"]
        expected_copy = deepcopy(source)
        expected_copy.update(users=1, mesh=copy_uid, key=key_uid, owner=copy_uid)
        for i in indices:
            expected_copy["keys"][2][-1][i] = detail_point(i, indices)
        check(copy_uid != source["mesh"] and key_uid not in initial["keys"]
              and result["copy_key_uid"] == key_uid and result["key_uid"] == source["key"]
              and result["zero_mask_count"] == 1
              and edited["keys"] == sorted(initial["keys"] + [key_uid])
              and edited["skin"] == expected_copy and edited["peer"] == dict(initial["peer"], users=1)
              and edited["scene"]["objects"] == initial["scene"]["objects"]
              and edited["scene"]["context"] == initial["scene"]["context"], "unexpected side effects")
        error = compare(edited, indices)
        distances = [dist(p, q) for p, q in zip(initial["target"], edited["target"], strict=True)]
        check([i for i, d in enumerate(distances) if d > EPS] == moves, distances)
        evidence = fixture.receipt(result, initial, edited, indices)
        observed = inspect(skin, indices)
        if label == "mixed":
            check(preview["after"] == result["after"], "preview mismatch")
            conflicts(token, skin, peer, edited)
        restored = success(bt.restore_model(token=token))
        check(restored["restored"] and restored["baseline"] == result["before"]
              and sample(skin, peer) == initial and inspect(skin, ()) == original, "recovery mismatch")
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
        effects[label] = dict(**evidence, changes=len(indices), moved=moves, max_error=error,
                              max_delta=observed["max_delta"], restored=True,
                              points=[dict(index=i, before=initial["target"][i], after=edited["target"][i],
                                           distance=distances[i], mask=MASK[i]) for i in indices])
    return dict(effects=effects, blockers=refusals, baseline_error=baseline_error, tolerance=EPS,
                vertices=len(BASE), chain=original["chain"], original_max_delta=original["max_delta"],
                shared_unchanged=True, preview_restored=True, partial_write_restored=True, attach_restored=True,
                conflict_checks=["masked_coordinate", "source_mask", "source_slider", "selection"],
                stale_refused=True)


def run(folder):
    from BlenderTools import _changes
    from shape_animation import exercise_animation

    path = folder / "baseline.blend"
    c, d = bpy.context, bpy.data
    check(c.mode == "OBJECT" and not d.armatures and not d.shape_keys and not os.path.lexists(path)
          and bpy.ops.wm.save_as_mainfile.poll(), "factory only")
    check(bpy.ops.wm.save_as_mainfile(filepath=str(path)) == {"FINISHED"} and path.samefile(d.filepath),
          "save failed")
    fingerprint, dirty, before = digest(path), d.is_dirty, snapshot()
    animation = exercise_animation(bt, bpy, check, success, failure)
    check(snapshot() == before and not d.armatures and not d.shape_keys, "animation restoration")
    rig, skin, peer = setup()
    mesh, arm = skin.data, rig.data
    objects = [(obj, obj.session_uid) for obj in (peer, skin, rig)]
    blocks = [(seq, data, data.session_uid) for seq, data in ((d.meshes, mesh), (d.armatures, arm))]
    audit = exercise(skin, peer)
    check(not _changes._pending and c.mode == "OBJECT" and skin.data == peer.data == mesh
          and mesh.users == 2 and rig.data == arm and arm.users == 1, "pending recovery")
    for obj, uid in objects:
        check(obj.session_uid == uid and obj.users == 1 and list(obj.users_collection) == [c.scene.collection],
              "object cleanup conflict")
        d.objects.remove(obj, do_unlink=True)
    for seq, data, uid in blocks:
        check(data.session_uid == uid and not data.users and not d.user_map(subset=[data])[data],
              "data cleanup conflict")
        seq.remove(data, do_unlink=False)
    selected = {row[0] for row in before["objects"] if row[1]}
    for obj in c.view_layer.objects:
        if obj.session_uid in selected:
            obj.select_set(True)
        if obj.session_uid == before["context"][-1]:
            c.view_layer.objects.active = obj
    c.view_layer.update()
    check(snapshot() == before and not d.armatures and not d.shape_keys and digest(path) == fingerprint,
          "factory restoration")
    result = dict(ok=True, pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  files={path.name: fingerprint}, dirty_before=dirty, dirty_after=d.is_dirty,
                  audit=audit, animation=animation, restored=True)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True)
    with (folder / "result.json").open("x", encoding="utf-8") as fp:
        fp.write(encoded + "\n")
    print("BT_SHAPE=" + encoded, flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_skin import weights
    from skin_deform import BASE, EPS, ORIGIN, _shape, _world, _points
    import blender_weight_edit as fixture
    import BlenderTools as bt

    # 复用上批台架仅在脚本入口加载的依赖，退出后还原该测试模块。
    with patch.multiple(fixture, create=True, bpy=bpy, check=check, snapshot=snapshot, weights=weights,
                        BASE=BASE, EPS=EPS, ORIGIN=ORIGIN, _shape=_shape, _points=_points):
        run(destination(__file__))
