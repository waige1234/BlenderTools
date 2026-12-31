"""在独立工厂进程复测交付流程。--extended 追加带修改器的实测与图集串联验证。"""

import argparse
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch
    from .run_render_test import decode
else:
    from run_material_test import _launch
    from run_render_test import decode


_CASES = ("edge_bevel", "uv_overlap", "projection", "delivery_check")

_EXTENDED = ("edge_bevel_stack", "uv_overlap_cross", "projection_modifiers", "delivery_pipeline")


def _verify_pipeline(result, receipt):
    """独立解码宿主写出的贴图，按第一份、阵列复制份和相邻物体保留区分别计数。"""
    before, after, restored = (decode((result/name).read_bytes(), 32, 32)
                               for name in ("before.png", "beveled.png", "restored.png"))
    changed = [0, 0, 0]
    for i in range(0, len(before), 3):
        if before[i:i+3] != after[i:i+3]:
            changed[(i//3 % 32)//12] += 1
    if (before != restored or changed != receipt["changed_pixels"] or not min(changed[:2]) or changed[2]
            or receipt["restored_pixels"] != [0, 0, 0] or receipt["cross_pairs"] != [0, 1, 0, 1]
            or receipt["stale"] is not True):
        raise RuntimeError("图集分区差异、过期计划或恢复读数不符")


def _verify_projection(result, receipt):
    """直接读文件。分别关闭高模、低模的修改器，独立核对两种输出的变化量。"""
    for kind in ("NORMAL", "AO"):
        stats = receipt["results"][kind]

        def pixels(case):
            raw = (result/(kind.lower()+"_"+case+".png")).read_bytes()
            return decode(raw, 32, 32)

        current = pixels("both")
        for key, variant in (("high_delta", "without_bevel"), ("low_delta", "without_array")):
            control = pixels(variant)
            count = sum(current[i:i+3] != control[i:i+3] for i in range(0, len(current), 3))
            if not count or count != stats[key]:
                raise RuntimeError(f"{kind} 的 {variant} 像素对照不符")


def _check(folder, case):
    result = folder/"result"
    receipt = json.loads((result/"receipt.json").read_text(encoding="utf8"))
    host = json.loads((folder/"exit.json").read_text(encoding="utf8"))
    if (host["code"] != 0 or receipt["pid"] != host["pid"] or not receipt["build"]
            or receipt["restored"] is not True):
        raise RuntimeError(f"{case} 进程、版本或恢复回执不一致")
    if case == "delivery_pipeline":
        _verify_pipeline(result, receipt)
    if case == "projection_modifiers":
        _verify_projection(result, receipt)
    return {key: receipt[key] for key in ("pid", "build", "restored")}


def review(output):
    """复查已有摘要和回执。只接受启动器生成的四项或八项清单。"""
    root = Path(output).resolve(strict=True)
    recorded = json.loads((root/"summary.json").read_text(encoding="utf8"))
    if not isinstance(recorded, dict) or set(recorded) not in (set(_CASES), set(_CASES+_EXTENDED)):
        raise RuntimeError("流程列表不完整")
    actual = {case: _check(root/case, case) for case in recorded}
    if recorded != actual or len({row["build"] for row in actual.values()}) != 1:
        raise RuntimeError("摘要与进程回执不一致")
    return actual


def run(blender, output, *, extended=False):
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    summary = {}
    builds = set()
    cases = _CASES + _EXTENDED if extended else _CASES
    for case in cases:
        folder = _launch(exe, root/case, f"blender_{case}.py")
        summary[case] = _check(folder, case)
        builds.add(summary[case]["build"])
    if len(builds) != 1:
        raise RuntimeError("样例使用的 Blender 构建不同")
    with (root/"summary.json").open("x", encoding="utf8") as stream:
        json.dump(summary, stream, indent=2)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--blender", help="可信 Blender 可执行文件")
    mode.add_argument("--review", action="store_true", help="只读复核现有目录和贴图，无需 Blender")
    parser.add_argument("--extended", action="store_true", help="追加第三轮的四组实机测试")
    parser.add_argument("output", help="新建的私有目录路径或现有复测目录")
    args = parser.parse_args()
    if args.review and args.extended:
        parser.error("复核时按现有摘要确认范围，省略 --extended")
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output, extended=args.extended)))
