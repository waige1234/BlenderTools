"""在独立工厂进程复测交付流程。用 --extended 追加第三轮，--atlas、--margins、--sampling、--quality、--budget、--adaptive、--optimize、--joint、--lod、--projection、--visibility、--cutouts、--blend、--coverage、--joint-coverage 分别运行第四至十八轮。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch
    from .run_render_test import decode
    from . import review_atlas_samples as samples, review_atlas_quality as quality_checks
else:
    from run_material_test import _launch
    from run_render_test import decode
    import review_atlas_samples as samples
    import review_atlas_quality as quality_checks


_CASES = ("edge_bevel", "uv_overlap", "projection", "delivery_check")

_EXTENDED = ("edge_bevel_stack", "uv_overlap_cross", "projection_modifiers", "delivery_pipeline")


_ATLAS = ("bevel_position", "uv_pack", "atlas_bake", "render_evaluation", "atlas_pipeline")


_MARGINS = ("uv_self_overlap", "uv_pixel_pack", "atlas_padding", "atlas_edge_check")


_SAMPLING = ("uv_sloped", "atlas_filter", "atlas_large")


_VISIBILITY = ("atlas_visibility",)
_CUTOUTS = ("atlas_cutouts",)
_BLEND = ("atlas_blend",)
_COVERAGE = ("atlas_coverage",)
_JOINT_COVERAGE = ("atlas_joint_coverage",)


_PROJECTION = ("atlas_camera",)


_LOD = ("atlas_lod_board", "atlas_lod")


_JOINT = ("atlas_normal_board", "atlas_joint")


_OPTIMIZE = ("atlas_textures", "atlas_optimized")


_ADAPTIVE = ("atlas_adaptive", "atlas_continuous")


_BUDGET = ("atlas_spacing", "atlas_conventions", "atlas_guarded")


_QUALITY = ("atlas_islands", "atlas_trilinear", "atlas_projection_large")


def _verify_self(receipt):
    def one(key, kind, faces):
        rows = receipt[key]
        return len(rows) == 1 and rows[0]["kind"] == kind and rows[0]["faces"] == faces

    if (receipt["original"] != "PASS" or receipt["degenerate"] != "INCOMPLETE"
            or receipt["missing"] != "NO_UV" or not receipt["readonly_verified"]
            or receipt["between_islands"] != 0 or receipt["evaluated_folded"] != 3
            or not one("folded", "FOLDED_FACE", [0, 0]) or not one("edit", "FOLDED_FACE", [0, 0])
            or not one("evaluated", "FACE_PAIR", [0, 1])):
        raise RuntimeError("岛内折叠、同岛面重叠或完整性证据不符")


def _verify_pixel_pack(result, receipt):
    expected = {(64, 32, 2), (64, 128, 2), (128, 64, 3), (128, 32, 4)}
    cases = receipt["cases"]
    flags = ("protected_gap_blocked", "protected_border_blocked", "self_blocked",
             "incomplete_blocked", "preview_restored", "reopened")
    if (not all(receipt[k] is True for k in flags) or len(cases) != len(expected)
            or sha256((result/"baseline.blend").read_bytes()).hexdigest() != receipt["baseline"]
            or {(*s["image_size"], s["margin_px"]) for s in cases} != expected
            or any(not (s["min_border_px"] >= s["margin_px"] and s["min_gap_px"] >= 2*s["margin_px"]
                        and 0 < s["scale"] <= 1) for s in cases)):
        raise RuntimeError("像素间距、受保护区域或重开基线不符")


def _verify_padding(result, receipt):
    """将独立解码的像素与矩形样例的预期范围比较。"""
    rows = receipt["results"]
    if [(r["size"], r["margin_px"]) for r in rows] != [(32, 1), (64, 3)]:
        raise RuntimeError("图集分辨率与边距样例不完整")
    if not all(rows[0]["protection"][k] is True for k in ("external", "replacement", "contamination", "restored")):
        raise RuntimeError("缺少暂存冲突或污染保护证据")
    for row in rows:
        size, pad = row["size"], row["margin_px"]
        x0, x1 = size//8, size*7//16
        y0, y1 = size//8, size*7//8
        core = (x1-x0)*(y1-y0)*2
        padded = (x1-x0+2*pad)*(y1-y0+2*pad)*2-core
        if (row["inside"] != core or row["padded"] != padded or not row["folded_blocked"]
                or row["remaining"] != size*size-core-padded or row["gap_blocked"] is not (size == 32)):
            raise RuntimeError("图集覆盖、空白像素或预检不符")
        for kind in ("EMIT", "NORMAL", "AO"):
            stem = kind.lower()+str(size)
            raw, grown = [decode((result/(stem+suffix)).read_bytes(), size, size)
                          for suffix in ("_plain.png", ".png")]
            count = 0
            for i in range(size*size):
                y, x = divmod(i, size)
                u = min(x, size-1-x)
                body = x0 <= u < x1 and y0 <= y < y1
                outer = x0-pad <= u < x1+pad and y0-pad <= y < y1+pad
                changed = raw[3*i:3*i+3] != grown[3*i:3*i+3]
                if changed and (body or not outer):
                    raise RuntimeError("核心或保护留白被更改")
                if kind == "EMIT":
                    rgb = bytes([255, 0, 0] if x < size//2 else [0, 255, 0]) if outer else bytes(3)
                    if grown[3*i:3*i+3] != rgb:
                        raise RuntimeError("跨对象发光串色")
                count += changed
            stats = row["channels"][kind]
            positions = [(size//2-1)*size+x for x in (x0, x1-1, x1, size-x1-1, size-x1, size-x0-1)]
            if (not count or count != stats["changed"] or stats["checked"] != padded
                    or [list(grown[3*i:3*i+3]) for i in positions] != stats["center"]):
                raise RuntimeError("贴图差异计数或中心行与回执不符")


def _verify_edges(result, receipt):
    if not __package__:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from BlenderTools import atlas_edges
    finally:
        if not __package__:
            sys.path.pop(0)
    for name, expected in (("clean", 0), ("witness", 1)):
        image = result/(name+".png")
        report = atlas_edges(path=str(image), profile=receipt["profile"], timeout=60)
        if not report["ok"] or report["data"] != receipt[name]:
            raise RuntimeError("贴图或覆盖回执已改变")
        data = report["data"]
        if (data["contaminated_pixels"] != expected or data["core_changed"]
                or data["checked_pixels"] != 128 or data["status"] != ("FAIL" if expected else "PASS")):
            raise RuntimeError("污染样本或供体不符")
        raw = decode(image.read_bytes(), 32, 16)
        offset = ((15-4)*32+7)*3
        if list(raw[offset:offset+3]) != ([0, 255, 0] if expected else [255, 0, 0]):
            raise RuntimeError("独立解码的边距样点颜色不符")
    if not receipt["rejected"] or (result/"blocked.png").exists():
        raise RuntimeError("污染图集被交付")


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
    if case in _JOINT_COVERAGE:
        if __package__:
            from . import review_atlas_joint_coverage
        else:
            import review_atlas_joint_coverage
        review_atlas_joint_coverage.review(result, receipt)
    if case in _COVERAGE:
        if __package__:
            from . import review_atlas_coverage
        else:
            import review_atlas_coverage
        review_atlas_coverage.review(result, receipt)
    if case in _BLEND:
        if __package__:
            from . import review_atlas_blend
        else:
            import review_atlas_blend
        review_atlas_blend.review(result, receipt)
    if case in _CUTOUTS:
        if __package__:
            from . import review_atlas_cutouts
        else:
            import review_atlas_cutouts
        review_atlas_cutouts.review(result, receipt)
    if case in _VISIBILITY:
        if __package__:
            from . import review_atlas_visibility
        else:
            import review_atlas_visibility
        review_atlas_visibility.review(result, receipt)
    if case in _PROJECTION:
        if __package__:
            from . import review_atlas_camera
        else:
            import review_atlas_camera
        review_atlas_camera.review(result, receipt)
    if case in _LOD:
        if __package__:
            from . import review_atlas_lod
        else:
            import review_atlas_lod
        review_atlas_lod.review(result, receipt, case)
    if case in _JOINT:
        if __package__:
            from . import review_atlas_joint
        else:
            import review_atlas_joint
        review_atlas_joint.review(result, receipt, case)
    if case in _OPTIMIZE:
        if __package__:
            from . import review_atlas_selection
        else:
            import review_atlas_selection
        review_atlas_selection.review(result, receipt, case)
    if case in _ADAPTIVE:
        if __package__:
            from . import review_atlas_adaptive, review_atlas_continuous
        else:
            import review_atlas_adaptive, review_atlas_continuous
        audit = review_atlas_adaptive if case == "atlas_adaptive" else review_atlas_continuous
        audit.review(result, receipt)
    if case in _BUDGET:
        if __package__:
            from . import review_atlas_spacing, review_atlas_conventions, review_atlas_budget
        else:
            import review_atlas_spacing, review_atlas_conventions, review_atlas_budget
        if case == "atlas_spacing":
            review_atlas_spacing.review(result, receipt)
        elif case == "atlas_guarded":
            review_atlas_budget.guarded(result, receipt)
        else:
            review_atlas_conventions.review(result, receipt)
            review_atlas_budget.review(result, receipt)
    if case == "atlas_islands":
        quality_checks.islands(result, receipt)
    if case == "atlas_trilinear":
        quality_checks.trilinear(result, receipt)
    if case == "atlas_projection_large":
        quality_checks.projection(result, receipt)
    if case == "uv_sloped":
        samples.sloped(result, receipt)
    if case == "atlas_filter":
        samples.native(result, receipt)
    if case == "atlas_large":
        samples.large(result, receipt)
    if case == "uv_self_overlap":
        _verify_self(receipt)
    if case == "uv_pixel_pack":
        _verify_pixel_pack(result, receipt)
    if case == "atlas_padding":
        _verify_padding(result, receipt)
    if case == "atlas_edge_check":
        _verify_edges(result, receipt)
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
    groups = (_CASES, _CASES+_EXTENDED, _ATLAS, _MARGINS, _SAMPLING, _QUALITY, _BUDGET, _ADAPTIVE, _OPTIMIZE, _JOINT, _LOD, _PROJECTION, _VISIBILITY, _CUTOUTS, _BLEND, _COVERAGE, _JOINT_COVERAGE)
    if not isinstance(recorded, dict) or set(recorded) not in [set(group) for group in groups]:
        raise RuntimeError("流程列表不完整")
    actual = {case: _check(root/case, case) for case in recorded}
    if recorded != actual or len({row["build"] for row in actual.values()}) != 1:
        raise RuntimeError("摘要与进程回执不一致")
    return actual


def run(blender, output, *, extended=False, atlas=False, margins=False, sampling=False, quality=False, budget=False,
        adaptive=False, optimize=False, joint=False, lod=False, projection=False, visibility=False, cutouts=False, blend=False, coverage=False, joint_coverage=False):
    if sum((extended, atlas, margins, sampling, quality, budget, adaptive, optimize, joint, lod, projection, visibility, cutouts, blend, coverage, joint_coverage)) > 1:
        raise ValueError("每次只运行一组")
    exe = Path(blender).resolve(strict=True)
    root = Path(output).resolve()
    root.mkdir()
    summary = {}
    builds = set()
    cases = _CASES + _EXTENDED if extended else _CASES
    if atlas or margins:
        cases = _ATLAS if atlas else _MARGINS
    if sampling:
        cases = _SAMPLING
    if quality:
        cases = _QUALITY
    if budget:
        cases = _BUDGET
    if adaptive:
        cases = _ADAPTIVE
    if optimize:
        cases = _OPTIMIZE
    if joint:
        cases = _JOINT
    if lod:
        cases = _LOD
    if projection:
        cases = _PROJECTION
    if visibility:
        cases = _VISIBILITY
    if cutouts:
        cases = _CUTOUTS
    if blend:
        cases = _BLEND
    if coverage:
        cases = _COVERAGE
    if joint_coverage:
        cases = _JOINT_COVERAGE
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
    group.add_argument("--joint-coverage", action="store_true", help="第十八轮联合遮罩和几何轮廓")
    group.add_argument("--coverage", action="store_true", help="第十七轮透明裁切边缘覆盖率")
    group.add_argument("--blend", action="store_true", help="第十六轮透明混合、裁切和遮罩缩小过滤")
    group.add_argument("--cutouts", action="store_true", help="第十五轮裁切、实例遮挡与动画坐标")
    group.add_argument("--visibility", action="store_true", help="第十四轮多对象遮挡、材质变换和纹理寻址")
    group.add_argument("--projection", action="store_true", help="第十三轮相机投影、屏幕覆盖及纹理 LOD")
    group.add_argument("--lod", action="store_true", help="第十二轮连续 LOD 误差与跨层 UV 联合排布")
    group.add_argument("--joint", action="store_true", help="第十一轮连续法线方向与 AO 联合选优")
    group.add_argument("--optimize", action="store_true", help="第十轮非恒色局部分析与多贴图 UV 排布选优")
    group.add_argument("--adaptive", action="store_true", help="第九轮有限串色排布与连续位置采样")
    group.add_argument("--budget", action="store_true", help="第八轮目标层级间距、法线绿通道和 AO 采样预算")
    group.add_argument("--quality", action="store_true", help="第七轮多岛、三线性与高分辨率法线及 AO 投射")
    group.add_argument("--sampling", action="store_true", help="第六轮斜边、缩小采样与高分辨率图集复测")
    group.add_argument("--margins", action="store_true", help="第五轮岛内折叠、像素边距和边缘污染复测")
    group.add_argument("--atlas", action="store_true", help="单独运行第四轮指定栈位置、排布与共用图集测试")
    group.add_argument("--extended", action="store_true", help="追加第三轮的四组实机测试")
    parser.add_argument("output", help="新建的私有目录路径或现有复测目录")
    args = parser.parse_args()
    if args.review and (args.extended or args.atlas or args.margins or args.sampling or args.quality or args.budget
                        or args.adaptive or args.optimize or args.joint or args.lod or args.projection or args.visibility or args.cutouts or args.blend or args.coverage or args.joint_coverage):
        parser.error("复核时按现有摘要确认范围，省略样例组选项")
    print(json.dumps(review(args.output) if args.review else run(
        args.blender, args.output, extended=args.extended, atlas=args.atlas, margins=args.margins,
        sampling=args.sampling, quality=args.quality, budget=args.budget, adaptive=args.adaptive,
        optimize=args.optimize, joint=args.joint, lod=args.lod, projection=args.projection, visibility=args.visibility,
        cutouts=args.cutouts, blend=args.blend, coverage=args.coverage, joint_coverage=args.joint_coverage)))
