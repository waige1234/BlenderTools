"""用独立专项样例补验兼容性审计的拒绝项、只读模板和写入边界。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import audit_compatibility as audit
from tools import run_blender_test, run_material_test, run_texture_test, run_udim_test
from tools import run_geometry_input_test, run_compositor_test, run_compositor_edit_test
from tools import run_physics_test, run_tasks_test, run_still_test, run_sequence_test
from tools import run_bake_execution_test, run_viewport_test
from tools import run_cache_package_test, run_cache_gaps_test, run_clip_exchange_test, run_fidelity_test
from tools import run_delivery_workflows
from tools.coverage_cases import CASES, DEPENDENCIES, BOUNDARIES
from tools.run_material_test import _background, read, require


REVIEWS = {
    "atlas_camera": lambda path: run_delivery_workflows._check(path, "atlas_camera"),
    "atlas_filter": lambda path: run_delivery_workflows._check(path, "atlas_filter"),
    "atlas_edge_check": lambda path: run_delivery_workflows._check(path, "atlas_edge_check"),
    "uv_pack": lambda path: run_delivery_workflows._check(path, "uv_pack"),
    "materials": run_material_test.review, "material_edit": run_material_test.review_edit,
    "texture_edit": run_texture_test.review, "udim_edit": run_udim_test.review,
    "geometry_input_edit": run_geometry_input_test.review, "compositor": run_compositor_test.review,
    "compositor_edit": run_compositor_edit_test.review, "physics": run_physics_test.review,
    "tasks": lambda p: run_tasks_test._host(p, "MANUAL"),
    "still": run_still_test.review, "sequence": run_sequence_test.review,
    "bake_execution": run_bake_execution_test.review, "viewport": run_viewport_test.review,
    "bake_window": lambda p: run_bake_execution_test.review(p, window=True),
}
CACHE = {"package": run_cache_package_test, "gaps": run_cache_gaps_test}
EXCHANGE = {"clips": run_clip_exchange_test, "fidelity": run_fidelity_test}
WINDOW = {"viewport", "bake_window"}
REPORT = "coverage.json"


def requirements(entries):
    rejected = {k for group in audit.EXPECTED.values() for k in group.split()} - audit.RESOLVED
    templates = {k for k, v in entries.items() if v["template"] and v["read_only"]}
    writes = {k for k, v in entries.items() if not v["read_only"]}
    require(templates == DEPENDENCIES.keys() and writes == BOUNDARIES.keys(), "dependency list drift")
    tools = {}
    for name, names in CASES.items():
        for key in names.split():
            require(key not in tools, "duplicate case "+key)
            kind = "write" if key in writes else "template" if key in templates else "query"
            tools[key] = dict(case=name, kind=kind)
            if key in templates:
                tools[key]["requires"] = DEPENDENCIES[key]
            if key in writes:
                tools[key]["protection"] = BOUNDARIES[key]
    require(tools.keys() == rejected | templates | writes, "missing case or duplicate baseline")
    return tools


def launch(exe, path, name):
    if name == "baseline":
        script = "blender_compatibility.py"
    elif name in WINDOW:
        return run_viewport_test.launch(exe, path, bake=name == "bake_window", record_calls=True)
    elif name in CACHE:
        return CACHE[name].run(exe, path)
    elif name in EXCHANGE:
        return EXCHANGE[name].run(exe, path, "GLB")
    else:
        script = "blender_"+name+".py"
    _, code = _background(exe, path, script, record_calls=name != "baseline")
    require(code == 0, "host exit "+str(code))


def _legacy(path, name):
    folder = path/"result"
    data = read(folder/"result.json")
    require(data["ok"] and data["restored"] and read(path/"exit.json") == dict(pid=data["pid"], code=0),
            "legacy restoration")
    run_blender_test.verify_files(folder, data, name)
    return data


def _observations(path, name, host):
    lines = (path/"calls.jsonl").read_text(encoding="utf8").splitlines()
    meta, *rows = map(json.loads, lines)
    require(meta["pid"] == host["pid"] and meta["build"] == host["build"]
            and meta["background"] is (name not in WINDOW), "trace identity")
    return check_calls(name, rows)


# 同一次正常调用必须提供整组依赖，不能从多次不完整的调用拼出。
INPUTS = {
    "atlas_projection": {"uid", "layer", "image_size", "probes"},
    "atlas_edges": {"path", "profile"},
    "atlas_mipmaps": {"path", "profile"},
    "plan_uv_pack": {"object_uids", "layer"},
    "plan_viewport": {"view_id", "mode"},
    "plan_bake_execution": {"object_uid", "uv_layer", "output_dir"},
    "plan_render_still": {"scene_uid", "output_dir"},
    "plan_render_sequence": {"scene_uid", "frames", "output_dir"},
    "plan_compositor_edit": {"scene_uid", "tree_uid", "path", "node", "identifier",
                             "replacement", "output_dir"},
}


def check_calls(name, rows):
    tools = {}
    for key in CASES[name].split():
        calls = [r for r in rows if r["tool"] == key]
        ok = [r for r in calls if r["ok"] is True and r.get("ready", True) is True
              and not r.get("blocked") and r.get("status") != "BLOCKED"
              and (r.get("status") == "PASS" and r.get("complete") and r.get("checked_pixels", 0) > 0
                   if key in ("atlas_edges", "atlas_mipmaps") else r.get("items", 1) > 0)
              and INPUTS.get(key, set()) <= set(r["args"])]
        if key in ("finish_bake", "resume_bake", "bake"):
            ok = [r for r in ok if r.get("status") == "FINISHED" and r.get("restored")]
        if key == "cancel_task":
            ok = [r for r in ok if r.get("state") == "CANCELLED"]
        if key == "advance_task":
            ok = [r for r in ok if r.get("completed", 0) > 0]
        require(ok, "missing positive result "+key)
        errors = sorted({r["error"] for r in calls if not r["ok"]})
        tools[key] = dict(positive=len(ok), calls=len(calls), errors=errors,
                          arguments=sorted({arg for r in ok for arg in r["args"]}))
    return tools


def _exchange(path, name):
    source = read(path/"export.json")
    result = EXCHANGE[name].verify(path, source)
    saved = read(path/"receipt.json")
    require(source["format"] == "GLB" and source["restored"] and saved["build"] == source["build"]
            and all(saved[k] == v for k, v in result.items()), "exchange receipt")
    return dict(build=source["build"], pids=result["processes"], restored=True)


def _stage(path, name):
    if name in CACHE:
        result = CACHE[name].review(path)
    elif name in EXCHANGE:
        result = _exchange(path, name)
    else:
        if name == "baseline":
            result = audit.review(path)
        elif name in REVIEWS:
            result = REVIEWS[name](path)
        else:
            result = _legacy(path, name)
        result = dict(result, pids=[result["pid"]])
    require(result["restored"] and result["pids"] and result["build"]
            and all(type(pid) is int and pid > 0 for pid in result["pids"])
            and len(set(result["pids"])) == len(result["pids"]), "invalid host or recovery")
    details = dict(build=result["build"], pids=result["pids"], restored=True)
    if name == "baseline":
        details["examples"] = result["examples"]
    elif name not in CACHE and name not in EXCHANGE:
        details["observed"] = _observations(path, name, result)
    return details


# 仅要求该场景确实演练过的拒绝路径。恢复、取消和继续交付分别由原专项复核。
GUARDS = {
    "apply_viewport": {"STALE_PLAN", "BUSY", "UNSAFE_VIEW"},
    "render_sequence": {"OUTPUT_CHANGED", "STALE_PLAN", "RESTORE_CONFLICT"},
    "render_still": {"UNSAFE_OUTPUT", "STALE_PLAN", "RESTORE_CONFLICT"},
    "bake": {"STALE_PLAN", "RESTORE_CONFLICT", "DELIVERY_FAILED"},
    "model": {"STALE_PLAN"}, "restore_model": {"RESTORE_CONFLICT", "UNKNOWN_RECOVERY"},
    "restore_viewport": {"RESTORE_CONFLICT", "UNKNOWN_RECOVERY"},
    "restore_bake": {"RESTORE_CONFLICT", "UNKNOWN_RECOVERY"},
    "resume_bake": {"OUTPUT_OCCUPIED", "SOURCE_CHANGED", "INVALID_RENDER", "UNKNOWN_RECOVERY"},
    "finish_bake": {"CANCELLED", "UNKNOWN_JOB"}, "restore_still": {"RESTORE_CONFLICT", "UNKNOWN_RECOVERY"},
    "restore_sequence": {"RESTORE_CONFLICT", "UNKNOWN_RECOVERY"},
    "start_task": {"TASK_ID_CONFLICT", "TASK_RELEASED"}, "release_task": {"BUSY"},
}


def _supplement(path, name, details):
    """多进程场景以原始专项回执核查输入及结果，不从脚本源码推断成功。"""
    if name in CACHE:
        record = read(path/"receipt.json")
        src = read(path/"producer"/"result"/"receipt.json")
        dst = read(path/"receiver"/"result"/"receipt.json")
        if name == "package":
            m = src["good"]["manifest"]
            require(m == dst["manifest"] and len(m["frames"]) == 32
                    and record["conflict"] == "RESTORE_CONFLICT" and record["repaired"]["complete"]
                    and record["restored"]["restored"] and record["restored"]["reverted"] == 2, "package")
            details["cache"] = dict(frames=32, repaired=2, conflict=record["conflict"])
        else:
            m = src["manifest"]
            plans = dst["plans"]
            require(m == dst["manifest"] and len(m["slots"]) == 4 and plans["fixed"]["complete"]
                    and not plans["partial"]["complete"] and record["untouched"], "slots")
            details["cache"] = dict(slots=len(m["slots"]), frames=plans["fixed"]["checked_frames"],
                                    visits=len(plans["fixed"]["items"]),
                                    reverted=[r["reverted"] for r in record["restored"]])
    elif name in EXCHANGE:
        src = read(path/"export.json")
        if name == "clips":
            require(all(src["guards"][k] is True for k in ("conflict", "replay", "existing", "stale")),
                    "export guards")
            details["exchange"] = dict(clips=len(src["readers"]), removed=src["cleanup"]["removed"])
        else:
            receipts = [read(p) for p in sorted(path.glob("read-dense-*/import.json"))]
            require(len(receipts) == 6 and all(r["restored"] and r["guards"]["conflict"]
                    and r["guards"]["replay"] and not r["plan"].get("blockers") for r in receipts),
                    "clip recovery")
            details["exchange"] = dict(corrected=len(receipts), faithful=read(path/"receipt.json")["faithful"])
    else:
        for key, row in details.get("observed", {}).items():
            require(GUARDS.get(key, set()) <= set(row["errors"]), "missing guard "+key)


def _inputs(path, name):
    if name in CACHE:
        files = [path/"receipt.json"]
        for sub in ("producer", "receiver"):
            files.extend([path/sub/"exit.json", path/sub/"result"/"receipt.json"])
    elif name in EXCHANGE:
        files = [path/"receipt.json", path/"export.json"]
        for f in ("import.json", "expected.json"):
            files.extend(sorted(path.glob("read-*/"+f)))
    else:
        fn = "result.json" if name in run_blender_test._STAGES else "receipt.json"
        files = [path/"exit.json", path/"result"/fn]
        if name != "baseline":
            files.append(path/"calls.jsonl")
    return {p.relative_to(path).as_posix(): sha256(p.read_bytes()).hexdigest() for p in files}


def _inspect(path, name):
    details = _stage(path, name)
    _supplement(path, name, details)
    return dict(status="PASS", hashes=_inputs(path, name), **details)


def summarize(stages, entries):
    tools = requirements(entries)
    require(stages.keys() == CASES.keys() | {"baseline"}, "stage list")
    errors = []
    passed = [v for v in stages.values() if v["status"] == "PASS"]
    if len({v["build"] for v in passed}) > 1:
        errors.append("MIXED_BUILD")
    base = stages["baseline"]
    if base["status"] == "PASS":
        require(set(base["examples"]["pending"]) == {k for k, v in tools.items() if v["kind"] == "query"},
                "baseline pending list")
    for key, row in tools.items():
        stage = stages[row["case"]]
        row["status"] = stage["status"]
        if stage["status"] == "PASS":
            row["evidence"] = stage["observed"][key] if "observed" in stage else (
                stage["cache"] if "cache" in stage else stage["exchange"])
    totals = {kind: sum(r["status"] == "PASS" and r["kind"] == kind for r in tools.values())
              for kind in ("query", "template", "write")}
    baseline = base["examples"]["positive"] if base["status"] == "PASS" else 0
    return dict(schema=1, status="PASS" if len(passed) == 1+len(CASES) and not errors else "FAIL",
                errors=errors, declarations=audit.summary(entries), verified=len(passed),
                processes=sum(len(v["pids"]) for v in passed), counts=totals,
                read_results=baseline+totals["query"]+totals["template"], tools=tools, stages=stages)


def collect(root, exe=None):
    entries = audit.declarations()
    requirements(entries)
    stages = {}
    for name in ("baseline", *CASES):
        path = root/name
        try:
            if exe:
                launch(exe, path, name)
            stages[name] = _inspect(path, name)
        except subprocess.TimeoutExpired:
            stages[name] = dict(status="ERROR", reason="HOST_TIMEOUT_CHECK_PROCESS")
            # 无法确认退出时不要重发操作或继续启动宿主。
            for remaining in CASES:
                stages.setdefault(remaining, dict(status="NOT_RUN"))
            break
        except FileNotFoundError:
            stages[name] = dict(status="INCOMPLETE", reason="MISSING_EVIDENCE")
        except (RuntimeError, AssertionError, OSError, ValueError, KeyError, IndexError, TypeError,
                AttributeError, ArithmeticError) as exc:
            stages[name] = dict(status="FAIL", reason=str(exc)[:200] if isinstance(exc, RuntimeError)
                                else type(exc).__name__)
    return summarize(stages, entries)


def run(blender, output):
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    result = collect(root, exe)
    with (root/REPORT).open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, allow_nan=False, indent=2)
    return result


def review(output):
    """始终从固定子目录复算，报告中提供的路径不能指定复核对象。"""
    root = Path(output).resolve(strict=True)
    result = collect(root)
    try:
        recorded = read(root/REPORT)
    except (OSError, ValueError, RecursionError):
        recorded = None
    if recorded != result:
        if isinstance(recorded, dict) and isinstance(recorded.get("stages"), dict):
            stages = result["stages"]
            changed = [k for k, v in stages.items() if v != recorded["stages"].get(k)]
            for name in changed:
                if stages[name]["status"] == "PASS":
                    stages[name] = dict(status="FAIL", reason="EVIDENCE_CHANGED")
            result = summarize(stages, audit.declarations())
            result["changed"] = changed
        result["status"] = "FAIL"
        result["errors"].append("REPORT_MISMATCH")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    options.add_argument("--requirements", action="store_true")
    parser.add_argument("output", nargs="?")
    args = parser.parse_args()
    if args.requirements:
        if args.output:
            parser.error("离线依赖清单无需输出目录")
        print(json.dumps(requirements(audit.declarations()), ensure_ascii=False))
        return 0
    if not args.output:
        parser.error("请指定本轮目录")
    try:
        result = review(args.output) if args.review else run(args.blender, args.output)
    except (OSError, RuntimeError) as exc:
        result = dict(status="FAIL", errors=[type(exc).__name__])
    print(json.dumps(result, allow_nan=False))
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
