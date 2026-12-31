"""离线核对公开声明，或用独立工厂进程检查当前构建和只读示例。"""

import argparse
from hashlib import sha256
import inspect
import json
from pathlib import Path
import sys

if __package__:
    from .run_material_test import _launch, read, require
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from run_material_test import _launch, read, require

import BlenderTools as bt


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


# 独立于包内帮助的人工审定工作流。必须同时匹配执行、恢复和凭据来源。
REPORTS = {"plan_"+k for k in ("retarget", "animation_export", "export", "bake",
                               "cache_impact", "cache_invalidation", "cache_playback")}
MODEL = {"plan_"+k for k in (
    "move boolean bevel single_user weld uv_transform uv_pack material_edit texture_edit udim_edit "
    "compositor_edit geometry_input_edit curve_edit sculpt_edit weight_edit shape_edit pose_edit "
    "constraint_edit keyframe_edit nla_edit retarget_transfer support_edit adaptive_support support_ik"
).split()}
EXECUTORS = dict.fromkeys(MODEL, "model")
EXECUTORS.update(plan_cache_repair="repair_cache_copy", plan_bake_execution="bake",
                 plan_render_still="render_still", plan_render_sequence="render_sequence",
                 plan_viewport="apply_viewport", plan_clip_exchange="export_clips", plan_clip_conform="conform_clip")

RECOVERY = {
    "model": ("restore_model", "token", "data.recovery"),
    "export_clips": ("restore_exchange", "receipt", "data.receipt"),
    "conform_clip": ("restore_clip", "token", "data.token"),
    "repair_cache_copy": ("restore_cache_copy", "token", "data.recovery"),
    "apply_viewport": ("restore_viewport", "token", "data.recovery"),
    "render_still": ("restore_still", "token", "error.details.recovery"),
    "render_sequence": ("restore_sequence", "token", "error.details.recovery"),
    "bake": ("restore_bake", "token", "error.details.recovery"),
}


def valid_route(name, doc):
    """核对工作流、恢复凭据和参数。报告须显式声明空入口。"""
    fields = ("execute", "restore", "restore_arg", "restore_from")
    notes = doc.get("recovery_notes")
    if not all(k in doc for k in fields) or not isinstance(notes, str) or not notes.strip():
        return False
    actual = tuple(doc[k] for k in fields)
    if name in REPORTS:
        return actual == (None, None, None, None)
    target = EXECUTORS.get(name)
    if target not in RECOVERY or actual != (target, *RECOVERY[target]):
        return False
    return (target in bt.WRITES and "plan" in inspect.signature(bt.WRITES[target]).parameters
            and doc["restore"] in bt.WRITES
            and doc["restore_arg"] in inspect.signature(bt.WRITES[doc["restore"]]).parameters)


def route_row(doc):
    """保留独立清单的预期值和帮助的实际声明，便于离线及实机对照。"""
    return dict(workflow=EXECUTORS.get(doc["name"]), declared=doc["execute"], restore=doc["restore"],
                restore_arg=doc["restore_arg"], restore_from=doc["restore_from"],
                recovery_notes=doc["recovery_notes"])


def declarations():
    """逐项核对注册、签名、示例参数与读写限制。此处不运行示例。"""
    catalog = bt.catalog()
    names = [row["name"] for row in catalog]
    require(len(names) == len(set(names)) and set(names) == set(bt.QUERIES) | set(bt.WRITES)
            and not bt.QUERIES.keys() & bt.WRITES.keys()
            and set(bt.__all__) == set(names) | {"batch", "catalog", "call", "help"}, "registry")
    require({k for k in names if k.startswith("plan_")} == REPORTS | EXECUTORS.keys()
            and REPORTS.isdisjoint(EXECUTORS) and set(EXECUTORS.values()) == RECOVERY.keys(), "workflow registry")
    allowed = bt.help("start_task")["allowed_steps"]
    require(len(set(allowed)) == len(allowed) and set(allowed) <= bt.QUERIES.keys(), "task steps")
    entries = {}
    for row in catalog:
        name = row["name"]
        doc = bt.help(name)
        example = doc["example"]
        readonly = name in bt.QUERIES
        shortcut = getattr(bt, name)
        fn = (bt.QUERIES if readonly else bt.WRITES)[name]
        signature = inspect.signature(shortcut)
        params = list(signature.parameters.values())
        require(doc["name"] == shortcut.__name__ == example["tool"] == name
                and row["signature"] == doc["signature"] == name+str(signature)
                and params[-1].name == "timeout" and params[-1].kind == inspect.Parameter.KEYWORD_ONLY
                and params[:-1] == list(inspect.signature(fn).parameters.values()), "signature "+name)
        require(row["read_only"] is readonly and doc["batch"] is readonly and doc["read_only"] is readonly
                and doc["description"] and doc["requires"]
                and set(doc["default_fields"]) <= set(doc["fields"]), "metadata "+name)
        for key in ("execute", "restore"):
            require(doc.get(key) is None or doc[key] in bt.WRITES, "invalid "+key+" "+name)
        if name.startswith("plan_"):
            require(readonly and valid_route(name, doc), "invalid workflow "+name)
        args = example["args"]
        signature.bind(**args)
        inspect.signature(fn).bind(**args)
        template = "<" in str(args) or "/path/" in str(args)
        if not readonly:
            require(bt.batch([example])["error"]["code"] == "WRITE_IN_BATCH", "write in batch "+name)
        elif not template:
            require(callable(bt._prepare(name, args)), "query preflight "+name)
        entries[name] = dict(read_only=readonly, template=template, task=name in allowed,
                             offline=doc.get("offline", False), digest=digest(doc))
    return entries


def summary(entries):
    return dict(total=len(entries), reads=sum(e["read_only"] for e in entries.values()),
                writes=sum(not e["read_only"] for e in entries.values()),
                plans=sum(k.startswith("plan_") for k in entries),
                templates=sum(e["template"] for e in entries.values()),
                task_steps=sum(e["task"] for e in entries.values()),
                offline=sum(e["offline"] for e in entries.values()), digest=digest(entries))


# 工厂 Cube 不能提供所有依赖。按工具限定预期错误，任意失败均不能充作正例。
EXPECTED = {
    "ACTION_NOT_FOUND": "action_slots action_bindings fcurves keyframes",
    "NOT_ARMATURE": "armature bone_collections pose_bones constraints",
    "NOT_CURVE": "curve curve_points",
    "NO_BINDING": "weight_groups weights",
    "SAVED_SOURCE_REQUIRED": "cache_manifest cache_slots_manifest",
    "TRACK_NOT_FOUND": "nla_time",
    "UNKNOWN_TASK": "task_status task_result",
    "NOT_FOUND": (
        "atlas_projection geometry_nodes geometry_inputs geometry_attributes geometry_instances geometry_result "
        "compositor_sockets simulation_result plan_bake material_dependencies plan_animation_export "
        "material_slots material_users texture_dependencies udim_tiles shader_instances shader_nodes "
        "shader_sockets pose_dependencies constraint_dependencies plan_move plan_boolean plan_bevel "
        "plan_single_user plan_weld plan_uv_transform plan_uv_pack plan_material_edit plan_texture_edit plan_udim_edit "
        "plan_geometry_input_edit plan_curve_edit plan_sculpt_edit plan_weight_edit plan_shape_edit "
        "plan_pose_edit plan_constraint_edit plan_keyframe_edit plan_nla_edit plan_retarget_transfer "
        "plan_support_edit plan_adaptive_support plan_support_ik plan_retarget retarget_motion"),
}
RESOLVED = set((
    "geometry_nodes geometry_attributes geometry_instances geometry_result plan_bake material_dependencies "
    "plan_animation_export material_slots material_users texture_dependencies shader_nodes curve curve_points "
    "armature bone_collections pose_bones constraints pose_dependencies constraint_dependencies weight_groups "
    "weights plan_bevel plan_single_user plan_weld plan_curve_edit plan_sculpt_edit plan_weight_edit "
    "plan_pose_edit action_slots action_bindings fcurves keyframes").split())


def check_samples(entries, samples, resolved):
    expected = {k: code for code, group in EXPECTED.items() for k in group.split()}
    require(samples.keys() == {k for k, v in entries.items() if v["read_only"] and not v["template"]}
            and expected.keys() <= samples.keys() and resolved.keys() == RESOLVED, "example coverage")
    for group in (samples, resolved):
        for k, row in group.items():
            outcome = expected.get(k, "OK") if group is samples else "OK"
            require(row["same"] is True and row["result"] == outcome
                    and row["elapsed_ns"] > 0 and row["bytes"] > 0, "call/batch "+k)
    return dict(factory_ok=len(samples)-len(expected), rejected=len(expected), resolved=len(resolved),
                positive=len((samples.keys()-expected.keys()) | resolved.keys()),
                pending=sorted(expected.keys()-resolved.keys()),
                blocked_plans=sorted(k for k, v in resolved.items() if v["ready"] is False))


def check_role(r):
    raw, data = r["role_before"], r["readings"]
    role = raw["role"]
    require(raw == r["role_after"] and r["args"].keys() == RESOLVED, "role inputs")
    require([[b["name"], b["parent"]] for b in data["armature"]] == role["bones"]
            and len(role["bones"]) == 6 and [p["co"] for p in data["curve_points"]] == raw["points"]
            and len(raw["points"]) == 2, "armature/curve")
    require([[[k["frame"], k["value"]], k["interpolation"]] for k in data["keyframes"]] == role["keys"]
            and [k["frame"] for k in data["keyframes"]] == [1, 3, 5], "keys")
    require([s["material"]["name"] for s in data["material_slots"]] == role["material"] == ["Surface"]
            and role["weights"] == [{"A": 1}, {"A": .5, "B": .5}, {"B": 1}]
            and [(v["weight_sum"], v["locked_sum"]) for v in data["weights"]] == [(1, 1), (1, .5), (1, 0)],
            "material/skin")


def check_probe(probe):
    fields = probe["rna"]
    require(fields["total"] == sum(map(len, bt._compatibility.RNA.values()))
            and not fields["missing"] and not fields["incompatible"], "RNA mismatch")
    rows = probe["operators"]
    names = {op["name"] for op in rows}
    require(len(names) == len(rows) and names == (bt._compatibility.OPERATORS.keys() | {
        "export_scene.fbx", "import_scene.fbx", "wm.fbx_import", "export_scene.gltf",
        "import_scene.gltf", "wm.usd_export", "wm.usd_import"}), "operator coverage")
    require(not probe["unavailable"] and all(x["registered"] and not x["missing"]
            and not x["incompatible"] for x in rows), "operator declaration")
    require(probe["context_blocked"] == [x["name"] for x in rows if not x["poll"]], "poll results")
    require([x["format"] for x in probe["formats"]] == ["FBX", "GLTF", "GLB", "USD"]
            and not any(x["blockers"] for x in probe["formats"]), "exchange declarations")
    return dict(fields=fields["total"], operators=len(rows), context_blocked=probe["context_blocked"],
                dynamic={x["name"]: x["dynamic"] for x in rows if x["dynamic"]})


def matrix(entries, samples, resolved):
    """未运行、真实拒绝、预检未就绪和成功读数分别保留。"""
    rows = {}
    for k, spec in entries.items():
        state = "WRITE_SKIPPED" if not spec["read_only"] else "TEMPLATE" if spec["template"] else "NOT_RUN"
        rows[k] = dict(spec, factory=samples.get(k, dict(result=state)),
                       fixture=resolved.get(k, dict(result="NOT_RUN")))
        if k.startswith("plan_"):
            rows[k].update(route_row(bt.help(k)))
    return rows


def review(output, *, details=False):
    root = Path(output)
    r = read(root/"result"/"receipt.json")
    require(read(root/"exit.json") == dict(pid=r["pid"], code=0)
            and r["before"] == r["after"] and r["factory"] == r["restored"]
            and sha256((root/"result"/"original.blend").read_bytes()).hexdigest() == r["original"], "restoration")
    entries = declarations()
    require(entries == r["entries"], "declarations changed")
    scene, mesh, probe, quality = r["combined"]
    require(scene["active"]["uid"] == r["before"]["active_uid"] and scene["active"]["name"] == "Cube"
            and scene["mode"] == probe["mode"] == "OBJECT" and scene["frame"] == 1
            and mesh == dict(vertices=8, polygons=6, shared=False)
            and quality["status"] == "MISMATCH" and quality["mismatches"] == [1, 2]
            and [x["actual"] for x in quality["items"]] == ["PASS", "FAIL", "EMPTY"], "combined batch")
    require(probe["background"] and probe["version"] == r["version"] and probe["build"] == r["build"],
            "host identity")
    check_role(r)
    result = dict(version=r["version"], build=r["build"], pid=r["pid"],
                  reference_match=probe["reference_match"], restored=True, declarations=summary(entries),
                  probe=check_probe(probe), examples=check_samples(entries, r["samples"], r["resolved"]))
    if details:
        result["tools"] = matrix(entries, r["samples"], r["resolved"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("--details", action="store_true", help="保留每个入口的声明与用例状态")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    if bool(args.blender or args.review) != bool(args.output):
        parser.error("实机运行或复核须指定目录，离线声明核查不需要目录")
    if args.blender:
        _launch(args.blender, args.output, "blender_compatibility.py")
    if args.output:
        result = review(args.output, details=args.details)
    else:
        entries = declarations()
        result = summary(entries)
        if args.details:
            result["tools"] = matrix(entries, {}, {})
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
