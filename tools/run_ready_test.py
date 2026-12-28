"""对兼容性基线中能返回报告但未就绪的预检，分别验证就绪和阻止路径。"""

import argparse
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import run_coverage, run_bake_test
from tools.run_material_test import require

CASES = {"repair": ("plan_single_user", "plan_weld"), "weight_edit": ("plan_weight_edit",),
         "pose_edit": ("plan_pose_edit",), "bake": ("plan_bake",)}


def compare(rows, key):
    calls = [r for r in rows if r["tool"] == key and r["ok"] is True]
    ready = sum(r.get("ready") is True and not r.get("blocked") for r in calls)
    blocked = sum(r.get("ready") is False for r in calls)
    require(ready and blocked, "missing readiness control "+key)
    return dict(ready=ready, blocked=blocked)


def review(output):
    root = Path(output).resolve(strict=True)
    results, pids, builds = {}, [], set()
    for name, keys in CASES.items():
        path = root/name
        host = run_bake_test.review(path) if name == "bake" else run_coverage._legacy(path, name)
        lines = (path/"calls.jsonl").read_text(encoding="utf8").splitlines()
        meta, *rows = map(json.loads, lines)
        require(host["restored"] and meta["background"] and meta["pid"] == host["pid"]
                and meta["build"] == host["build"], "host identity "+name)
        pids.append(host["pid"])
        builds.add(host["build"])
        for key in keys:
            results[key] = dict(case=name, **compare(rows, key))
    require(len(builds) == 1 and len(set(pids)) == len(CASES), "mixed build or duplicate process")
    return dict(pids=pids, build=builds.pop(), restored=True, plans=results)


def run(blender, output):
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    for name in CASES:
        run_coverage.launch(exe, root/name, name)
    return review(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
