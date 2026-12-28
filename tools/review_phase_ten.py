"""只读复核第十阶段证据。完整交互对照需要两份 MCP 声明和窗口兼容性读数。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import BadZipFile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import audit_compatibility as audit, audit_delivery, run_conflicts_test, run_coverage, run_ready_test
from tools.audit_catalog import compare, read_catalog
from tools.delivery_metrics import digest, require
from tools.run_material_test import read


# 人工审定的工作流。没有 execute 字段的早期帮助不能一律当作只出报告。
REPORTS = {"plan_"+k for k in ("retarget", "animation_export", "export", "bake",
                               "cache_impact", "cache_invalidation", "cache_playback")}
MODEL = {"plan_"+k for k in (
    "move boolean bevel single_user weld uv_transform material_edit texture_edit udim_edit "
    "compositor_edit geometry_input_edit curve_edit sculpt_edit weight_edit shape_edit pose_edit "
    "constraint_edit keyframe_edit nla_edit retarget_transfer support_edit adaptive_support support_ik"
).split()}
EXECUTORS = dict.fromkeys(MODEL, "model")
EXECUTORS.update(plan_cache_repair="repair_cache_copy", plan_bake_execution="bake",
                 plan_render_still="render_still", plan_render_sequence="render_sequence",
                 plan_viewport="apply_viewport", plan_clip_exchange="export_clips", plan_clip_conform="conform_clip")


def routes(entries):
    plans = {k for k in entries if k.startswith("plan_")}
    require(plans == REPORTS | EXECUTORS.keys() and REPORTS.isdisjoint(EXECUTORS), "review plan routes")
    result = {}
    for name in sorted(plans):
        target = EXECUTORS.get(name)
        doc = audit.bt.help(name)
        require(entries[name]["read_only"] and doc.get("execute") in (None, target)
                and (not target or target in entries and not entries[target]["read_only"]), "plan route "+name)
        result[name] = dict(workflow=target, declared=doc.get("execute"))
    return result


def combine(base, coverage, ready, entries):
    """逐项对接原示例、补测、专用输入、就绪与恢复，避免按行数推断覆盖。"""
    require(coverage["status"] == "PASS" and not coverage["errors"], "coverage failed")
    require(base["declarations"] == coverage["declarations"] == audit.summary(entries)
            and base["tools"].keys() == entries.keys(), "declarations changed")
    require(base["examples"] == coverage["stages"]["baseline"]["examples"], "baseline changed")
    checked = ready["plans"]
    require(set(checked) == set(base["examples"]["blocked_plans"]), "readiness coverage")
    requirements = run_coverage.requirements(entries)
    require(requirements.keys() == coverage["tools"].keys(), "specialist list")
    links = routes(entries)
    rows = {}
    for key, spec in entries.items():
        sample = base["tools"][key]
        first, second = sample["factory"], sample["fixture"]
        row = dict(kind="write" if not spec["read_only"] else "plan" if key in links else "query",
                   factory=first["result"], fixture=second["result"],
                   offline=spec["offline"], task=spec["task"])
        if key in links:
            row.update(links[key])
        if key in requirements:
            item = coverage["tools"][key]
            require(all(item.get(k) == v for k, v in requirements[key].items()), "case mismatch "+key)
            stage = coverage["stages"][item["case"]]
            proof = item["evidence"]
            require(item["status"] == stage["status"] == "PASS" and stage["restored"] and proof,
                    "specialist evidence "+key)
            if "observed" in stage:
                require(stage["observed"][key] == proof and 0 < proof["positive"] <= proof["calls"],
                        "no positive observation "+key)
            else:
                require(proof == stage.get("cache") or proof == stage.get("exchange"), "receipt "+key)
            require("OK" not in (first["result"], second["result"]), "duplicate baseline "+key)
            row.update(source=item["case"], input_kind=item["kind"],
                       evidence="calls" if "observed" in stage else "receipt")
            for field in ("requires", "protection"):
                if field in item:
                    row[field] = item[field]
        else:
            good = [x for x in (first, second) if x["result"] == "OK"]
            require(spec["read_only"] and len(good) == 1 and good[0]["same"], "no baseline result "+key)
            row.update(source="baseline", evidence="fixture" if second["result"] == "OK" else "factory")
            if good[0].get("ready") is False:
                require(key in checked, "unverified readiness "+key)
            if key in checked:
                r = checked[key]
                require(good[0].get("ready") is False and r["ready"] > 0 and r["blocked"] > 0,
                        "missing readiness contrast "+key)
                row["readiness"] = r
        rows[key] = row
    require(sum(v["kind"] != "write" for v in rows.values()) == coverage["read_results"], "read count")
    return rows


def identities(base, full, ready, guards, package):
    require(package["status"] == "VERIFIED" and len(package["hosts"]) == 2, "host package required")
    hosts = [base, ready, guards, *package["hosts"], *full["stages"].values()]
    require(all(h["build"] == base["build"] and h["restored"] is True for h in hosts), "build or restore")
    require(all(h["version"] == base["version"] and h["reference_match"] is True
                for h in [base, *package["hosts"]]), "not the reference build")
    require(guards["version"] == base["version"], "guard version")
    require(sum(len(x["pids"]) for x in full["stages"].values()) == full["processes"], "process count")
    return full["processes"] + len(ready["pids"]) + 1 + len(package["hosts"])


def client(reference, catalog, interactive, probe):
    if not any((reference, catalog, interactive)):
        return None
    require(all((reference, catalog, interactive)), "supply reference, catalog and interactive together")
    result = compare(read_catalog(Path(reference)), read_catalog(Path(catalog)))
    counts = result["counts"]
    require(counts["before"] == counts["after"] == counts["unchanged"] > 0, "MCP input drift")
    window = read(Path(interactive))
    require(probe["background"] is True and window == dict(probe, background=False), "interactive difference")
    return counts


def verify_help(checks):
    catalog = audit.bt.catalog()
    require(checks["tools"] == len(catalog) and checks["cli"]["catalog"]["digest"] == digest(catalog)
            and checks["cli"]["mesh"]["digest"] == digest(audit.bt.help("mesh")), "offline CLI drift")


def verify_sources(repo, scope):
    expected = {k: v["sha256"] for k, v in scope["files"].items() if k.endswith(".py")}
    actual = {p.relative_to(repo).as_posix(): sha256(p.read_bytes()).hexdigest()
              for name in ("BlenderTools", "tests", "tools") for p in (repo/name).rglob("*.py")}
    require(actual == expected, "workspace Python differs from delivery")
    return len(actual)


def review(full, ready, guards, delivery, *, reference=None, catalog=None, interactive=None,
           staged=False, details=False):
    package = audit_delivery.review(delivery, staged=staged)
    scope = read(Path(delivery)/"scope.json")
    count = verify_sources(audit_delivery.REPO, scope)
    base = audit.review(Path(full)/"baseline", details=True)
    coverage = run_coverage.review(full)
    readiness = run_ready_test.review(ready)
    conflicts = run_conflicts_test.review(guards)
    entries = audit.declarations()
    rows = combine(base, coverage, readiness, entries)
    hosts = identities(base, coverage, readiness, conflicts, package)
    verify_help(package["checks"])
    probe = read(Path(full)/"baseline"/"result"/"receipt.json")["combined"][2]
    mcp = client(reference, catalog, interactive, probe)
    result = dict(schema=1, status="PASS" if mcp else "PARTIAL", tree=package["tree"], sources=count,
                  version=base["version"], build=base["build"], probe=base["probe"], mcp=mcp,
                  declarations=base["declarations"], examples=base["examples"], supplementary=coverage["counts"],
                  readiness=readiness["plans"], controls=dict(modes=conflicts["modes"], sharing=conflicts["sharing"]),
                  reports=sorted(REPORTS), workflow_count=len(EXECUTORS),
                  explicit_routes=sorted(k for k in EXECUTORS if rows[k]["declared"]),
                  legacy_routes=sorted(k for k in EXECUTORS if not rows[k]["declared"]),
                  processes=hosts, restored=True, package=package["package"], matrix_digest=audit.digest(rows))
    if details:
        result["tools"] = rows
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("full", "ready", "guards", "delivery"):
        p.add_argument(name)
    for name in ("reference", "catalog", "interactive"):
        p.add_argument("--"+name)
    p.add_argument("--staged", action="store_true")
    p.add_argument("--details", action="store_true")
    try:
        result = review(**vars(p.parse_args()))
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, AttributeError, TypeError, AssertionError,
            SyntaxError, ArithmeticError, BadZipFile, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="FAIL", error=type(exc).__name__,
                              reason=str(exc)[:200] if type(exc) in (ValueError, RuntimeError) else "inspect evidence")))
        return 1
    print(json.dumps(result, allow_nan=False))
    return 0 if result["status"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
