"""第七轮复测。固定测试路径并比较实际交付、独立参考计算和公开 API。"""

from hashlib import sha256
import json
from time import perf_counter, process_time

if __package__:
    from .review_atlas_samples import _require, _tools
else:
    from review_atlas_samples import _require, _tools


def _profile(folder, name):
    return json.loads((folder/name).read_text(encoding="utf8"))


def _read(image, profile, **options):
    result = _tools().atlas_mipmaps(path=str(image.resolve()), profile=profile, timeout=900, **options)
    _require(result["ok"], "未能完成贴图采样复核")
    data = result["data"]
    _require(data["complete"] and not data["file_changed"] and not data["core_changed"]
             and not data["edge_errors"], "原始 PNG、核心或供体有变化")
    return data


def islands(folder, receipt):
    _tools()
    from BlenderTools._atlas_edges import _unpack, _pixels
    from BlenderTools._atlas_islands import decode_islands

    results = {}
    mapping = [[1, 0], [1, 2], [2, 0]]
    boxes = ((4, 22), (24, 42), (48, 60))
    palette = (bytes(3), b"\xff\0\0", b"\0\xff\0", b"\0\0\xff")
    for key, stem, margin in (("regular", "islands", 1), ("zero", "zero", 0)):
        recorded = receipt[key]
        file = folder/(stem+".png")
        profile = _profile(folder, stem+".profile.json")
        basic = {k: v for k, v in profile.items() if k != "islands"}
        owners, w, h, p = _unpack(basic, allow_zero=True)
        labels, members = decode_islands(profile, owners)
        _require((w, h, p) == (64, 32, margin) and members == recorded["mapping"] == mapping
                 and recorded["core_pixels"] == [378, 378, 252] and recorded["checked_rgb"] == w*h,
                 "岛编号、覆盖面积或边距不符")
        raw, digest = _pixels(file, w, h)
        _require(digest == recorded["sha256"] == profile["png_sha256"], "成品与回执不符")
        for i, label in enumerate(labels):
            y, x = divmod(i, w)

            def region(pad):
                if 6-pad <= y < 27+pad:
                    for j, (lo, hi) in enumerate(boxes, 1):
                        if lo-pad <= x < hi+pad:
                            return j
                return 0

            _require(label == region(0) and raw[3*i:3*i+3] == palette[region(p)], "分区像素或基础归属不符")
        args = dict(filters=["TRILINEAR"], levels=[1.5, 2.5, 3.5], points=[[21, 16], [24, 16]])
        report = _read(file, profile, **args)
        old = _read(file, basic, **args)
        for row, coarse in zip(report["results"], old["results"], strict=True):
            pairs = {(q["member"], q["island"], q["other_island"]) for q in row["island_pairs"]}
            expected = {(0, 2, 0)} if p == 0 and row["level"] == 1.5 else {(0, 0, 2), (0, 2, 0)}
            _require(row["same_object_pixels"] > 0 and pairs == expected
                     and row["foreign_pixels"] == coarse["foreign_pixels"]
                     and [v["actual"] for v in row["samples"]] == [v["actual"] for v in coarse["samples"]],
                     "同件内串色方向错误或归属改变采样结果")
        _require(report["results"][-1]["foreign_pixels"] > 0, "缺少跨对象对照")
        results[key] = report
    limited = receipt["limited"]
    _require(limited["reason"] == "ROW_BUDGET" and limited["sha256"] == receipt["regular"]["sha256"]
             and sha256((folder/"limited.png").read_bytes()).hexdigest() == limited["sha256"],
             "归属预算不足时的成品有变化")
    return results


def trilinear(folder, receipt):
    _tools()
    if __package__:
        from .review_trilinear import review
    else:
        from review_trilinear import review

    report = review(folder, receipt)
    comparisons = {}
    errors = {"source": 0, "integer": 0, "fractional": 0}
    for case in receipt["cases"]:
        name = case["name"]
        points = [xy[:2] for xy in case["samples"]]
        profile = _profile(folder, name+".json")
        for mode in ("RAW", "SRGB"):
            data = _read(folder/(name+".png"), profile, levels=receipt["levels"], filters=["TRILINEAR"],
                         points=points, color_space=mode, compare_color_spaces=True, limit=1)
            expected = [r for r in receipt["rows"] if r["case"] == name and r["color_space"] == mode]
            for row, reference in zip(data["results"], expected, strict=True):
                _require(row["level"] == reference["level"], "LOD 不匹配")
                for measured, rgb in zip(row["samples"], reference["rgb"], strict=True):
                    lod = row["level"]
                    key = "source" if not lod else "integer" if int(lod) == lod else "fractional"
                    delta = max(abs(a-b) for a, b in zip(measured["actual"], rgb, strict=True))
                    errors[key] = max(errors[key], delta)
            comparisons[name+"_"+mode] = data["results"]
    # 原生缩小边缘可能混入很小的线性值，sRGB 暗部编码会放大该差异。端点与层间单列。
    _require(errors["source"] <= 1 and errors["integer"] <= 2 and errors["fractional"] <= 1,
             f"离线与 Cycles 的源图、双线性或三线性对照超过样例实测范围 {errors}")
    return dict(report, tool_errors=errors, comparisons=comparisons)


def projection(folder, receipt):
    if __package__:
        from .review_projection_large import review
    else:
        from review_projection_large import review

    means = review(folder, receipt)
    results = {}
    for row in receipt["results"]:
        n = row["size"]
        normal = row["bake_type"] == "NORMAL"
        profile = _profile(folder, row["profile"])
        start, cpu = perf_counter(), process_time()
        read = _read(folder/row["file"], profile, levels=[2, 4.5], filters=["TRILINEAR"],
                     points=[[n//2-10, n//2], [n//2+9, n//2]], color_space="NORMAL" if normal else "RAW",
                     limit=2)
        safe, mixed = read["results"]
        _require(safe["status"] == "PASS" and mixed["foreign_pixels"] > 0
                 and mixed["background_pixels"] > 0, "高分辨率过滤区间缺少干净或串色对照")
        if normal:
            _require(mixed["max_angle_degrees"] > 1 and mixed["invalid_normals"] == 0,
                     "未观察到可测法线方向偏差")
        results[row["file"]] = dict(regions=means[row["file"]], report=read,
                                    seconds=perf_counter()-start, cpu_seconds=process_time()-cpu)
    return results
