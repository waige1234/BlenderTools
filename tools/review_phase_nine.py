"""按顺序提供第九阶段五个批次目录，离线重验两轮正式记录。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import require
    from . import run_tasks_test, run_assets_test, run_rig_check_test, run_animation_check_test, run_regression
else:
    from run_material_test import require
    import run_tasks_test, run_assets_test, run_rig_check_test, run_animation_check_test, run_regression


BATCHES = (run_tasks_test, run_assets_test, run_rig_check_test, run_animation_check_test, run_regression)


def review(folders, *, assets_start=2):
    """资产批次默认使用正式留存的 full2、full3。新建证据可指定从 full1 开始。"""
    roots = [Path(p).resolve(strict=True) for p in folders]
    require(len(set(roots)) == len(roots) == len(BATCHES), "five distinct batches required")
    require(assets_start in (1, 2), "assets_start")
    results, builds = [], set()
    for i, (root, module) in enumerate(zip(roots, BATCHES), 1):
        start = assets_start if i == 2 else 1
        seen = set()
        for n in (start, start+1):
            path = (root/f"full{n}").resolve(strict=True)
            require(path.parent == root and path.name == f"full{n}", "redirected run")
            result = module.review(path)
            if module is run_regression:
                require(result["status"] == "PASS" and result["verified"] == 6, "full regression required")
                hosts = result["stages"]
            else:
                require(result["restored"], "failed restoration")
                hosts = {k: v for k, v in result.items() if k != "restored"}
            require(all(v["restored"] for v in hosts.values()), "host restoration")
            pids = [v["pid"] for v in hosts.values()]
            require(len(set(pids)) == len(pids) and seen.isdisjoint(pids), "duplicate process")
            seen.update(pids)
            builds.update(v["build"] for v in hosts.values())
            results.append(dict(batch=i, run=path.name, hosts=hosts))
    require(len(builds) == 1, "mixed builds")
    return dict(build=builds.pop(), runs=results, hosts=sum(len(r["hosts"]) for r in results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs=5)
    parser.add_argument("--assets-start", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    print(json.dumps(review(args.folders, assets_start=args.assets_start), allow_nan=False))
