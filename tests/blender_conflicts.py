"""在独立工厂副本验证切换操作、共享引用冲突、分步恢复和重开。"""

import json
import os
from pathlib import Path
import sys


NAMES = ("Cube", "PeerA", "Second", "PeerB")


def context():
    c = bpy.context
    return dict(mode=c.mode, active=c.object.name if c.object else None,
                selected=sorted(o.name for o in c.selected_objects), frame=c.scene.frame_current,
                layer=c.view_layer.name, scene=c.scene.name)


def switch(name, mode):
    layer = bpy.context.view_layer
    for obj in bpy.context.selected_objects:
        obj.select_set(False)
    layer.objects.active = layer.objects[name] if name else None
    if name:
        layer.objects.active.select_set(True)
    before = context()
    op = bpy.ops.object.mode_set
    probe = success(bt.compatibility())
    declared = next(row for row in probe["operators"] if row["name"] == "object.mode_set")
    check(context() == before, "compatibility changed context")
    allowed = op.poll()
    message = None
    if not allowed:
        result = "POLL_BLOCKED"
    else:
        try:
            result = next(iter(op(mode=mode)))
        except (TypeError, RuntimeError) as exc:
            result, message = type(exc).__name__, str(exc)
    return dict(poll=allowed, declared=declared, requested=mode, result=result, message=message,
                before=before, after=context())


def modes():
    rows = [switch(None, "EDIT"), switch("Camera", "EDIT"), switch("Cube", "EDIT")]
    check(bpy.context.mode == "EDIT_MESH", rows)
    rejected = bt.quality_regression()
    failure(rejected, "WRONG_MODE")
    check(context() == rows[-1]["after"], "query changed mode")
    # 退出编辑模式时保持当前选择。
    check(bpy.ops.object.mode_set.poll() and bpy.ops.object.mode_set(mode="OBJECT") == {"FINISHED"}, "leave")
    return dict(attempts=rows, rejected=rejected["error"], returned=context())


def target(i):
    return bpy.context.scene.objects[NAMES[i]]


def state():
    bpy.context.view_layer.update()
    meshes = [target(i).data for i in range(4)]
    assets = success(bt.quality_regression(cases=[dict(tool="asset_check",
                         args=dict(rules=dict(max_mesh_objects=1)), expect="FAIL")]))
    return dict(context=context(), count=len(bpy.data.meshes), names=[m.name for m in meshes],
                owners=[next(i for i, v in enumerate(meshes) if v == m) for m in meshes],
                users=[m.users for m in meshes], vertices=[len(m.vertices) for m in meshes],
                points=[list(m.vertices[0].co) for m in meshes],
                sharing=assets["items"][0]["violations"]["sharing"])


def split(index):
    plan = success(bt.plan_single_user(uid=target(index).session_uid))
    check(plan["ready"], "split plan")
    return success(bt.model(plan=plan, keep=True))["recovery"]


def exercise(root, report):
    report["mode"] = modes()
    for i in (1, 2, 3):
        obj = target(0).copy()
        obj.name = NAMES[i]
        obj.data = target(0).data.copy() if i == 2 else target(i-1).data
        bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    path = root/"shared.blend"
    report["shared"] = fx.store(path)
    fx.reopen(path, report["shared"])
    report["base"] = state()
    first, second = split(0), split(2)
    report["split"] = state()
    # 模拟第三方在第二个副本上新增使用者。只有该使用者可决定何时解除引用。
    original = target(3).data
    target(3).data = target(2).data
    report["joined"] = state()
    denied = bt.restore_model(token=second)
    failure(denied, "RESTORE_CONFLICT")
    report["conflict"] = denied["error"]["code"]
    report["guarded"] = state()
    check(report["guarded"] == report["joined"], "conflicting restore changed data")
    # 在冲突仍存在时单独恢复第一对。
    success(bt.restore_model(token=first))
    report["partial"] = state()
    denied = bt.restore_model(token=second)
    failure(denied, "RESTORE_CONFLICT")
    report["retry"] = denied["error"]["code"]
    report["protected"] = state()
    check(report["protected"] == report["partial"], "second conflict")
    target(3).data = original
    success(bt.restore_model(token=second))
    report["restored"] = state()
    stale = bt.restore_model(token=second)
    failure(stale, "UNKNOWN_RECOVERY")
    report["consumed"] = stale["error"]["code"]
    check(report["restored"] == report["base"], "restoration")
    target(0).data.vertices[0].co.x += 3
    report["changed"] = state()
    fx.reopen(path, report["shared"])
    report["reopened"] = state()
    check(report["reopened"] == report["base"], "reopened")


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    from blender_phase_one import check, success, failure, destination
    from blender_cache_package import setup
    import BlenderTools as bt

    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    _, fx = setup()
    original = root/"original.blend"
    report = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  original=fx.store(original))
    fx.reopen(original, report["original"])
    report["before"] = fx.snapshot()
    exercise(root, report)
    fx.reopen(original, report["original"])
    report["after"] = fx.snapshot()
    check(report["before"] == report["after"], "factory restoration")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(report, f, allow_nan=False)
