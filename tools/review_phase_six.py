"""第六阶段八批独立目录离线复核。按批次顺序传入八个原始验收目录。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import read, require, review as materials, review_edit as links
    from .run_texture_test import review as texture
    from .run_udim_test import review as udim
    from .run_geometry_nodes_test import review as geometry
    from .run_geometry_input_test import review as inputs
    from .run_compositor_test import review as compositor
    from .run_compositor_edit_test import review as edit
else:
    from run_material_test import read, require, review as materials, review_edit as links
    from run_texture_test import review as texture
    from run_udim_test import review as udim
    from run_geometry_nodes_test import review as geometry
    from run_geometry_input_test import review as inputs
    from run_compositor_test import review as compositor
    from run_compositor_edit_test import review as edit


def review(folders):
    checks = (materials, links, texture, udim, geometry, inputs, compositor, edit)
    paths = [Path(p).resolve(strict=True) for p in folders]
    require(len(paths) == len(set(paths)) == len(checks), "eight distinct runs required")
    batches = []
    for i, (verify, folder) in enumerate(zip(checks, paths), 1):
        summary = verify(folder)
        receipt = read(folder/"result"/"receipt.json")
        require(summary["restored"], "incomplete restoration")
        states = receipt["frames" if i <= 4 else "cases"]
        images = len(states) if i <= 4 else 0
        if i >= 7:
            images = sum(len(r["files"]) for r in states.values())
        batches.append(dict(batch=i, pid=summary["pid"], build=receipt["build"], states=len(states),
                            images=images, events=len(receipt.get("events", {}))))
    require(len({b["build"] for b in batches}) == 1, "different host builds")
    require([b["states"] for b in batches] == [10, 10, 16, 14, 13, 11, 11, 7], "state coverage")
    require([b["images"] for b in batches] == [10, 10, 16, 14, 0, 0, 28, 20], "render coverage")
    return dict(batches=batches, images=sum(b["images"] for b in batches), restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs=8)
    print(json.dumps(review(parser.parse_args().folders), allow_nan=False))
