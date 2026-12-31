"""对照真实渲染板、局部误差和由多张贴图共同决定的排布。"""

from math import isclose, isfinite

if __package__:
    from . import review_atlas_textures, review_atlas_optimized
    from .review_atlas_samples import _tools, _read, _require
else:
    import review_atlas_textures, review_atlas_optimized
    from review_atlas_samples import _tools, _read, _require


def _textures(folder, receipt):
    reference = review_atlas_textures.review(folder, receipt)
    bt = _tools()
    for row in receipt["cases"]:
        name = row["name"]
        truth = reference["cases"][name]
        opts = dict(path=str(folder/row["source"]), profile=_read(folder/row["profile"]), levels=[2.5],
                    filters=["TRILINEAR"], sample_domain="CONTINUOUS", tolerance=32, probes=row["points"])
        reply = bt.atlas_mipmaps(**opts, local_depth=3, timeout=180)
        _require(reply["ok"] and not reply["data"]["file_changed"], "非恒色图集无法复核")
        result, = reply["data"]["results"]
        expected = "PASS" if name == "checker" else "FAIL"
        local = result["local"]
        _require(not result["exact_color_peak"] and local["region_count"] == 2 and
                 result["status"] == local["status"] == reply["data"]["status"] == expected
                 and local["lower"] <= local["upper"] < result["error_bound"]
                 and local["lower"] >= max(truth["errors"])-1e-9, "局部峰值或归属不符")
        for i, sample in enumerate(result["samples"]):
            for field, key in (("actual", "theoretical_rgb"), ("owner_only", "theoretical_reference_rgb")):
                _require(all(isclose(a, b, abs_tol=1e-9) for a, b in
                             zip(sample[field], truth[key][i], strict=True)), "完整或隔离颜色不符")
            _require(isclose(sample["error"], truth["errors"][i], abs_tol=1e-9), "指定位置误差不符")
        truth["local"] = local
    return reference


def _vertices(groups):
    return [sorted({tuple(uv) for tri in group for uv in tri}) for group in groups]


def _optimized(folder, receipt):
    report = review_atlas_optimized.review(folder, receipt)
    bt = _tools()
    rows = receipt["rows"]
    candidates = []
    for row in rows:
        if row["kind"] == "AO":
            candidates.append(dict(maps={}, triangles=row["triangles"]))
        candidates[-1]["maps"][row["kind"]] = dict(
            path=str(folder/row["source"]), profile=_read(folder/row["profile"]))
    choices = []
    for case, limit in zip(receipt["decisions"], (0, 8, 16), strict=True):
        result = bt.atlas_spacing(image_size=[128, 128], levels=[2.5], candidates=candidates,
                                  sample_domain="CONTINUOUS", max_error=limit, timeout=600)
        _require(result["ok"] and case["max_error"] == limit and case["restored"] is True
                 and isfinite(case["elapsed_s"]) and case["elapsed_s"] > 0
                 and isfinite(case["cpu_s"]) and case["cpu_s"] >= 0, "复核、计时或恢复错误")
        selection = result["data"]["selection"]
        _require(selection == case["selection"] and selection["domain"] == "TRIANGLES"
                 and selection["status"] == "SELECTED", "自动选择已改变")
        areas = []
        for trial, source in zip(selection["candidates"], rows[::2], strict=True):
            upper = max(m["limiting"]["upper"] for m in trial["maps"].values())
            _require(trial["core_pixels"] == source["core_pixels"] and source["margin_px"] == trial["margin_px"]
                     and trial["eligible"] == (upper <= limit), "候选面积或误差判断不符")
            if trial["eligible"]:
                areas.append(source["core_pixels"])
        i = selection["index"]
        winner = rows[2*i]
        _require(max(areas) == winner["core_pixels"] and selection["bake_args"]["margin_px"] == winner["margin_px"]
                 and _vertices(case["applied"]) == _vertices(winner["triangles"]), "未重放最大合格面积的方案")
        choices.append(winner["core_pixels"])
    _require(choices == sorted(choices) and choices[0] < choices[-1], "没有观察到容限和面积对照")
    return dict(report, chosen_pixels=choices)


def review(folder, receipt, case):
    if case == "atlas_textures":
        return _textures(folder, receipt)
    if case == "atlas_optimized":
        return _optimized(folder, receipt)
    raise ValueError("未知样例")
