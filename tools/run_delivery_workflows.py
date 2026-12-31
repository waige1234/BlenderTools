"""在独立工厂进程复测交付流程。用 --extended 追加第三轮，用 --atlas 单独运行第四轮。"""

import argparse
from hashlib import sha256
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


_ATLAS = ("bevel_position", "uv_pack", "atlas_bake", "render_evaluation", "atlas_pipeline")


def _verify_render(result, receipt):
    expected = {"matched": (48, []), "levels": (192, ["SUBDIVISION_LEVEL_MISMATCH"]),
                "visibility": (12, ["MODIFIER_VISIBILITY_MISMATCH"]), "restored": (48, [])}
    for label, (count, warnings) in expected.items():
        row = receipt["rows"][label]
        image = (result/label/"main.png").read_bytes()
        if (row["view"] != 48 or row["render"] != count or row["warnings"] != warnings
                or sha256(image).hexdigest() != row["file"]):
            raise RuntimeError("渲染文件、依赖图或预警不符")
    a, b, restored = receipt["changed_pixels"]
    if min(a, b) <= 0 or restored:
        raise RuntimeError("渲染像素或恢复读数不符")


def _verify_pack(result, receipt):
    if (not all(receipt[key] is True for key in ("conflicts", "partial_reverted", "preview_restored", "reopened"))
            or receipt["preview_retry_restored"] is not True or receipt["external_copy_preserved"] is not True
            or receipt["interrupted_writes_cleaned"] != 2 or receipt["allowed"] != 2 or receipt["pinned_islands"] != 2 or receipt["protected"] != 4
            or receipt["changed_loops"] != 8 or receipt["after"][0] != receipt["allowed"]
            or not all(a > b for a, b in zip(receipt["before"], receipt["after"], strict=True))
            or sha256((result/"baseline.blend").read_bytes()).hexdigest() != receipt["baseline"]):
        raise RuntimeError("排布保护、冲突、恢复或重开证据不符")


def _verify_bakes(result, receipt):
    for key in ("emit", "normal", "ao"):
        image = decode((result/(key+".png")).read_bytes(), 32, 32)
        data = receipt[key]
        if [m["pixels"] for m in data["members"]] != [448, 448] or data["uncovered"] != 128:
            raise RuntimeError("图集覆盖计数不符")
        if key == "emit":
            if image != (bytes([255, 0, 0])*14 + bytes(12) + bytes([0, 255, 0])*14)*32:
                raise RuntimeError("发光图分区不符")
        else:
            offset = 15*32*3
            row = [list(image[i:i+3]) for i in range(offset, offset+32*3, 3)]
            if row != receipt[key+"_row"]:
                raise RuntimeError("图集中心行与回执不符")
    if not all(receipt[k] is True for k in ("stale", "occupied", "conflict")):
        raise RuntimeError("缺少图集冲突证据")


def _verify_position(receipt):
    rows = receipt["positions"]
    if (not receipt["shared"] or not receipt["topology_clean"]
            or [r["position"] for r in rows] != [1, 2]
            or not all(r["prefix"]["verified"] and r["prefix"]["weighted_edges"] == 2 for r in rows)
            or rows[0]["geometry"]["geometry_id"] == rows[1]["geometry"]["geometry_id"]
            or receipt["pixels"]["restored"] or min(receipt["pixels"]["halves"]) <= 0
            or not receipt["pixels"]["before_middle"] or not receipt["pixels"]["before_tail"]):
        raise RuntimeError("指定栈位置的选边、共享网格或像素对照不符")


def _verify_atlas(result, receipt):
    """Blender 的像素坐标从左下算起，PNG 解码行从上往下。"""
    raw = (result/"atlas.png").read_bytes()
    if sha256(raw).hexdigest() != receipt["sha256"]:
        raise RuntimeError("共用图集文件已改变")
    pixels = decode(raw, 32, 32)
    before, clear, after = receipt["cross"]
    if (before != after or before != ["FAIL", "FAIL"] or clear != ["PASS", "PASS"]
            or len(receipt["samples"]) != 2):
        raise RuntimeError("图集排布或恢复记录不符")
    for n, sample in enumerate(receipt["samples"]):
        x, y = sample["x"], sample["y"]
        if not 0 <= x < 32 or not 0 <= y < 32:
            raise RuntimeError("取样超出图集")
        offset = ((31-y)*32+x)*3
        rgb = list(pixels[offset:offset+3])
        if (rgb != sample["rgb"] or rgb[2] <= 220
                or not (rgb[0] < 110 if n == 0 else rgb[0] > 145)):
            raise RuntimeError("图集分区与预期切线法线不符")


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
    if case == "bevel_position":
        _verify_position(receipt)
    if case == "uv_pack":
        _verify_pack(result, receipt)
    if case == "atlas_bake":
        _verify_bakes(result, receipt)
    if case == "render_evaluation":
        _verify_render(result, receipt)
    if case == "atlas_pipeline":
        _verify_atlas(result, receipt)
    if case == "delivery_pipeline":
        _verify_pipeline(result, receipt)
    if case == "projection_modifiers":
        _verify_projection(result, receipt)
    return {key: receipt[key] for key in ("pid", "build", "restored")}


def review(output):
    """复查已有摘要和回执。只接受启动器生成的完整清单。"""
    root = Path(output).resolve(strict=True)
    recorded = json.loads((root/"summary.json").read_text(encoding="utf8"))
    if not isinstance(recorded, dict) or set(recorded) not in (set(_CASES), set(_CASES+_EXTENDED), set(_ATLAS)):
        raise RuntimeError("流程列表不完整")
    actual = {case: _check(root/case, case) for case in recorded}
    if recorded != actual or len({row["build"] for row in actual.values()}) != 1:
        raise RuntimeError("摘要与进程回执不一致")
    return actual


def run(blender, output, *, extended=False, atlas=False):
    if extended and atlas:
        raise ValueError("每次只运行一组")
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    summary = {}
    builds = set()
    cases = _ATLAS if atlas else _CASES + _EXTENDED if extended else _CASES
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
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--atlas", action="store_true", help="单独运行第四轮指定栈位置、排布与共用图集测试")
    group.add_argument("--extended", action="store_true", help="追加第三轮的四组实机测试")
    parser.add_argument("output", help="新建的私有目录路径或现有复测目录")
    args = parser.parse_args()
    if args.review and (args.extended or args.atlas):
        parser.error("复核时按现有摘要确认范围，省略 --extended 和 --atlas")
    print(json.dumps(review(args.output) if args.review else run(
        args.blender, args.output, extended=args.extended, atlas=args.atlas)))
