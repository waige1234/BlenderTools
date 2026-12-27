"""按阶段顺序复核六批证据。每批提供含两轮独立结果的目录。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import require
    from .run_render_test import review as render
    from .run_still_test import review as still
    from .run_still_interrupt import review as stop
    from .run_sequence_test import review as sequence
    from .run_sequence_interrupt import review as interrupt
    from .run_viewport_test import review as viewport
    from .run_bake_test import review as targets
    from .run_bake_execution_test import review as execute
else:
    from run_material_test import require
    from run_render_test import review as render
    from run_still_test import review as still
    from run_still_interrupt import review as stop
    from run_sequence_test import review as sequence
    from run_sequence_interrupt import review as interrupt
    from run_viewport_test import review as viewport
    from run_bake_test import review as targets
    from run_bake_execution_test import review as execute


def review(folders):
    roots = [Path(p).resolve(strict=True) for p in folders]
    require(len(set(roots)) == len(roots) == 6, "six distinct batches required")
    groups = ((("final", render),), (("complete", still), ("cancel", stop)),
              (("seq", sequence), ("interrupt", interrupt)), (("gui", viewport),),
              (("full", targets),), (("full", execute), ("window", lambda p: execute(p, True))))
    results = []
    seen = set()
    for i, (root, group) in enumerate(zip(roots, groups), 1):
        for prefix, verify in group:
            for n in (1, 2):
                folder = (root/(prefix+str(n))).resolve(strict=True)
                require(folder.parent == root and folder not in seen, "duplicate or redirected run")
                seen.add(folder)
                result = verify(folder)
                require(result["restored"], "incomplete restoration")
                results.append(dict(batch=i, run=folder.name, **result))
    require(len({row["build"] for row in results}) == 1, "mixed builds")
    require(len({row["atlas"] for row in results if row["batch"] == 6}) == 1, "bake mismatch")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs=6)
    print(json.dumps(review(parser.parse_args().folders), allow_nan=False))
