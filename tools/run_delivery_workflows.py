"""在四个独立工厂进程复测局部建模、UV、投射烘焙及导出复读。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch
else:
    from run_material_test import _launch


_CASES = ("edge_bevel", "uv_overlap", "projection", "delivery_check")


def run(blender, output):
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    summary = {}
    builds = set()
    for case in _CASES:
        folder = _launch(exe, root/case, f"blender_{case}.py")
        receipt = json.loads((folder/"result"/"receipt.json").read_text(encoding="utf8"))
        host = json.loads((folder/"exit.json").read_text(encoding="utf8"))
        if (host["code"] != 0 or receipt["pid"] != host["pid"] or not receipt["build"]
                or receipt["restored"] is not True):
            raise RuntimeError(f"{case} 进程、版本或恢复回执不一致")
        builds.add(receipt["build"])
        summary[case] = {key: receipt[key] for key in ("pid", "build", "restored")}
    if len(builds) != 1:
        raise RuntimeError("样例使用的 Blender 构建不同")
    with (root/"summary.json").open("x", encoding="utf8") as stream:
        json.dump(summary, stream, indent=2)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", required=True, help="可信 Blender 可执行文件")
    parser.add_argument("output", help="父目录已存在的全新私有目录")
    args = parser.parse_args()
    print(json.dumps(run(args.blender, args.output)))
