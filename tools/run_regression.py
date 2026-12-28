"""独立 Blender 自动回归。--review 离线重算各项证据，绝不启动宿主或覆盖报告。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

if __package__:
    from .run_material_test import _background, read, require
    from .run_viewport_test import launch
    from .run_assets_test import _assets
    from .run_rig_check_test import _rig
    from .run_animation_check_test import _animation
    from .run_tasks_test import _host
    from .review_regression import combined
else:
    from run_material_test import _background, read, require
    from run_viewport_test import launch
    from run_assets_test import _assets
    from run_rig_check_test import _rig
    from run_animation_check_test import _animation
    from run_tasks_test import _host
    from review_regression import combined


SCRIPTS = {"assets": "blender_assets.py", "rig": "blender_rig_check.py",
           "animation": "blender_animation_check.py", "combined": "blender_regression.py",
           "background": "blender_tasks.py", "window": None}
REVIEWS = {"assets": _assets, "rig": _rig, "animation": _animation, "combined": combined}
REPORT = "regression.json"
SCHEMA = 1


def _tasks(path, mode):
    info = _host(path, mode)
    cases = read(path/"result"/"receipt.json")["cases"]
    require({"quality", "rig_quality", "anim_quality", "regression"} <= cases.keys(), "missing quality tasks")
    info["lifecycle"] = {k: dict(state=cases[k]["task"]["state"], completed=cases[k]["total"])
                         for k in ("regression", "reg_cancel", "reg_timeout", "reg_failure")}
    return info


def _files(name):
    files = ["exit.json", "result/receipt.json"]
    if name != "window":
        files.append("result/original.blend")
    if name == "combined":
        files.append("result/character.blend")
    return files


def _stage(root, name):
    path = root/name
    try:
        exit_info = read(path/"exit.json")
        require(type(exit_info["pid"]) is int and exit_info["pid"] > 0
                and type(exit_info["code"]) is int, "invalid exit record")
        if exit_info["code"] != 0:
            return dict(status="ERROR", reason="HOST_EXIT", exit=exit_info)
        # 固定清单来自程序，不接受报告传入的路径。
        hashes = {f: sha256((path/f).read_bytes()).hexdigest() for f in _files(name)}
        if name in REVIEWS:
            result = REVIEWS[name](path)
        else:
            result = _tasks(path, "TIMER" if name == "window" else "MANUAL")
        receipt = read(path/"result"/"receipt.json")
        require(result["restored"] is True and result["pid"] == exit_info["pid"]
                and type(result["pid"]) is int and isinstance(result["build"], str) and result["build"]
                and isinstance(receipt["version"], str) and receipt["version"], "host identity")
        return dict(status="PASS", version=receipt["version"], hashes=hashes, **result)
    except FileNotFoundError:
        return dict(status="INCOMPLETE", reason="MISSING_EVIDENCE")
    except RuntimeError as exc:
        return dict(status="FAIL", reason=str(exc))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        return dict(status="ERROR", reason=type(exc).__name__)


def _summary(stages, background_only):
    hosts = [s for s in stages.values() if s["status"] == "PASS"]
    errors = []
    if len({s["pid"] for s in hosts}) != len(hosts):
        errors.append("DUPLICATE_PID")
    if len({(s["version"], s["build"]) for s in hosts}) > 1:
        errors.append("MIXED_BUILD")
    expected = len(SCRIPTS)-int(background_only)
    status = "FAIL" if errors or len(hosts) != expected else "PARTIAL" if background_only else "PASS"
    return dict(schema=SCHEMA, status=status, background_only=background_only, verified=len(hosts),
                errors=errors, stages=stages)


def run(blender, output, *, background_only=False):
    """按固定顺序分别构造样例。每类质量样例各运行一次，共用一对任务宿主。"""
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    stages = {}
    for name, script in SCRIPTS.items():
        if name == "window" and background_only:
            stages[name] = dict(status="NOT_RUN", reason="BACKGROUND_ONLY")
            continue
        try:
            if name == "window":
                launch(exe, root/name, tasks=True)
            else:
                _background(exe, root/name, script)
        except subprocess.TimeoutExpired:
            stages[name] = dict(status="ERROR", reason="HOST_TIMEOUT_CHECK_PROCESS")
            continue
        except (OSError, RuntimeError) as exc:
            if not (root/name/"exit.json").is_file():
                stages[name] = dict(status="ERROR", reason=type(exc).__name__)
                continue
        stages[name] = _stage(root, name)
    result = _summary(stages, background_only)
    with (root/REPORT).open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, allow_nan=False, indent=2)
    return result


def review(output):
    """保留原报告。即使其中一项损坏，也返回其他项目的复核结论。"""
    root = Path(output).resolve()
    try:
        recorded = read(root/REPORT)
        background_only = recorded["background_only"]
        if (recorded["schema"] != SCHEMA or type(background_only) is not bool
                or type(recorded["stages"]) is not dict or recorded["stages"].keys() != SCRIPTS.keys()):
            raise ValueError("schema")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return dict(schema=SCHEMA, status="FAIL", verified=0, errors=["MISSING_OR_INVALID_REPORT"], stages={})
    stages = {}
    for name in SCRIPTS:
        if name == "window" and background_only:
            entry = dict(status="NOT_RUN", reason="BACKGROUND_ONLY")
        else:
            entry = _stage(root, name)
        if entry != recorded["stages"][name] and entry["status"] in ("PASS", "NOT_RUN"):
            entry = dict(status="FAIL", reason="EVIDENCE_CHANGED")
        stages[name] = entry
    result = _summary(stages, background_only)
    if result != recorded:
        result["errors"].append("REPORT_MISMATCH")
        result["status"] = "FAIL"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("--background-only", action="store_true", help="跳过窗口，标记 PARTIAL 并退出 2")
    parser.add_argument("output")
    args = parser.parse_args()
    if args.review and args.background_only:
        parser.error("复核沿用原报告中的范围")
    try:
        if args.review:
            result = review(args.output)
        else:
            result = run(args.blender, args.output, background_only=args.background_only)
    except OSError as exc:
        result = dict(status="FAIL", errors=[type(exc).__name__])
    print(json.dumps(result, allow_nan=False))
    return {"PASS": 0, "FAIL": 1, "PARTIAL": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
