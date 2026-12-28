"""限定工厂后台。只读示例逐个比较快捷入口和批量入口，写操作不参与。"""

import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns


def snapshot():
    c = bpy.context
    cube = c.scene.objects["Cube"]
    return dict(context=fx.snapshot(), active_uid=c.object.session_uid,
                mesh=[cube.data.session_uid, cube.data.users, len(cube.data.vertices), len(cube.data.polygons)],
                coordinates=[list(v.co) for v in cube.data.vertices],
                materials=[m.name for m in cube.data.materials],
                modifiers=[m.name for m in cube.modifiers], actions=len(bpy.data.actions))


def samples(entries, overrides=None):
    rows = {}
    for key, spec in entries.items():
        if overrides is not None and key not in overrides:
            continue
        if not spec["read_only"] or spec["template"]:
            continue
        example = bt.help(key)["example"]
        if overrides is not None:
            example["args"] = overrides[key]
        before = snapshot()
        start = perf_counter_ns()
        reply = getattr(bt, key)(**example["args"])
        elapsed = perf_counter_ns()-start
        check(snapshot() == before, "shortcut changed context "+key)
        batch = bt.batch([example])
        check(snapshot() == before, "batch changed context "+key)
        other = batch["results"][0]
        field = "data" if reply["ok"] else "error"
        data = reply.get("data", {})
        rows[key] = dict(ready=data.get("ready"), result="OK" if reply["ok"] else reply["error"]["code"],
                         same=reply["ok"] == batch["ok"] and reply[field] == other.get(field),
                         elapsed_ns=elapsed, bytes=len(json.dumps(reply, ensure_ascii=False,
                                                                  allow_nan=False).encode("utf8")))
    return rows


def resolved():
    import blender_regression as role
    import blender_assets as assets
    import blender_rig_check as rigs
    import blender_skin as skin
    from blender_animation import add_curve
    from blender_phase_one import failure

    role.bpy, role.rig_fx, role.assets, role.add_curve = bpy, rigs, assets, add_curve
    role.check, role.skin = check, skin
    rigs.bpy, rigs.skin, rigs.bt = bpy, skin, bt
    rigs.check, rigs.failure, assets.bpy = check, failure, bpy
    scene = bpy.context.scene
    role.create(scene)
    obj = scene.objects["Character"]
    rig = obj.parent
    ad = rig.animation_data
    uid, arm = obj.session_uid, rig.session_uid
    mat = obj.data.materials[0].session_uid
    slot = dict(action_uid=ad.action.session_uid, slot_handle=ad.action_slot.handle)
    data = bpy.data.curves.new("Spline", "CURVE")
    data.splines.new("BEZIER").bezier_points.add(1)
    curve = bpy.data.objects.new("Path", data)
    scene.collection.objects.link(curve)
    bpy.context.view_layer.update()
    cases = {}
    for name in ("geometry_nodes", "geometry_result", "geometry_instances", "geometry_attributes",
                 "weight_groups", "weights", "plan_single_user", "plan_weld", "plan_bevel"):
        cases[name] = dict(uid=uid)
    cases["plan_bevel"]["width"] = .1
    for name in ("armature", "bone_collections", "pose_bones", "constraints"):
        cases[name] = dict(uid=arm)
    for name in ("pose_dependencies", "constraint_dependencies"):
        cases[name] = dict(uid=arm, bone="A")
    for name in ("material_slots", "material_dependencies", "plan_bake", "plan_animation_export"):
        cases[name] = dict(object_uid=uid)
    cases["plan_animation_export"] = dict(object_uid=arm, format="FBX")
    for name in ("material_users", "texture_dependencies", "shader_nodes"):
        cases[name] = dict(material_uid=mat)
    cases.update(action_slots=dict(action_uid=slot["action_uid"]), action_bindings=slot,
                 fcurves=dict(slot, frames=[1, 3, 5]),
                 keyframes=dict(slot, data_path="location", array_index=0),
                 plan_pose_edit=dict(uid=arm, bone="A", location=[0, 0, .1]),
                 plan_weight_edit=dict(uid=uid, modifier="Skin", armature_uid=arm,
                                       indices=[1], operation="NORMALIZE"),
                 plan_sculpt_edit=dict(uid=uid, attribute="MASK", indices=[1], value=.25, create=True),
                 curve=dict(uid=curve.session_uid), curve_points=dict(uid=curve.session_uid, spline=0),
                 plan_curve_edit=dict(uid=curve.session_uid, point=0, co=[0, 1, 0]))
    return cases


def role_snapshot():
    import blender_regression as role
    curve = bpy.context.scene.objects["Path"].data
    return dict(role=role.state(), points=[list(p.co) for p in curve.splines[0].bezier_points],
                objects=sorted(o.name for o in bpy.context.scene.objects))


def combined():
    steps = [dict(tool="scene", args=dict(fields=["active", "mode", "frame"])),
             dict(tool="mesh", args=dict(fields=["vertices", "polygons", "shared"])),
             dict(tool="compatibility"), dict(tool="quality_regression")]
    report = bt.batch(steps)
    check(report["ok"] and report["completed"] == len(steps), report)
    return [x["data"] for x in report["results"]]


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    folder = Path(__file__).resolve().parent
    sys.path[:0] = [str(folder), str(folder.parent)]
    from blender_phase_one import destination, check, success
    from blender_cache_package import setup
    from tools.audit_compatibility import declarations
    import BlenderTools as bt

    root = destination(__file__)
    check(Path(os.environ["BLENDER_USER_RESOURCES"]).resolve() == root.parent/"profile", "profile")
    _, fx = setup()
    report = dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  before=snapshot())
    report["entries"] = declarations()
    report["samples"] = samples(report["entries"])
    report["combined"] = combined()
    report["after"] = snapshot()
    check(report["before"] == report["after"], "context drift")
    original = root/"original.blend"
    report["original"] = fx.store(original)
    fx.reopen(original, report["original"])
    report["factory"] = fx.snapshot()
    report["args"] = resolved()
    report["role_before"] = role_snapshot()
    report["resolved"] = samples(report["entries"], report["args"])
    report["readings"] = {key: success(bt.call(key, **report["args"][key]))["items"]
                          for key in ("weights", "armature", "keyframes", "curve_points", "material_slots")}
    report["role_after"] = role_snapshot()
    check(report["role_before"] == report["role_after"], "role drift")
    fx.reopen(original, report["original"])
    report["restored"] = fx.snapshot()
    check(report["factory"] == report["restored"], "fixture restoration")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, allow_nan=False)
