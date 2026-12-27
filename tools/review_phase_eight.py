"""按阶段顺序复核六批证据。每批提供含两轮独立结果的目录。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import require
    from .run_physics_test import review as physics
    from .run_cache_test import review as cache
    from .run_cache_package_test import review as cache_package
    from .run_cache_slots_test import review as cache_slots
    from .run_cache_ranges_test import review as cache_ranges
    from .run_cache_gaps_test import review as cache_gaps

else:
    from run_material_test import require
    from run_physics_test import review as physics
    from run_cache_test import review as cache
    from run_cache_package_test import review as cache_package
    from run_cache_slots_test import review as cache_slots
    from run_cache_ranges_test import review as cache_ranges
    from run_cache_gaps_test import review as cache_gaps


def review(folders):
    roots = [Path(p).resolve(strict=True) for p in folders]
    require(len(set(roots)) == len(roots) == 6, "six distinct batches required")
    groups = (("final", physics), ("full", cache), ("full", cache_package), ("full", cache_slots),
              ("full", cache_ranges), ("full", cache_gaps))
    results = []
    for i, (root, (prefix, verify)) in enumerate(zip(roots, groups), 1):
        for n in (1, 2):
            folder = (root/(prefix+str(n))).resolve(strict=True)
            require(folder.parent == root and folder.name == prefix+str(n), "redirected run")
            result = verify(folder)
            require(result["restored"], "incomplete restoration")
            results.append(dict(batch=i, run=folder.name, **result))
    require(len({row["build"] for row in results}) == 1, "mixed builds")
    for a, b in zip(results[::2], results[1::2]):
        require(a.get("pids", [a.get("pid")]) != b.get("pids", [b.get("pid")]), "duplicate process")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs=6)
    print(json.dumps(review(parser.parse_args().folders), allow_nan=False))
