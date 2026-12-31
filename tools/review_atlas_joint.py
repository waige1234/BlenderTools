"""从实测板和原始候选重新检查夹角、AO、合格集合、获选计划及其恢复。"""

from math import isclose, isfinite

if __package__:
    from . import review_atlas_normal_board, review_atlas_optimized
    from .review_atlas_samples import _tools, _read, _require
    from .review_atlas_selection import _vertices
else:
    import review_atlas_normal_board, review_atlas_optimized
    from review_atlas_samples import _tools, _read, _require
    from review_atlas_selection import _vertices


def _board(folder, receipt):
    report = review_atlas_normal_board.review(folder, receipt)
    bt = _tools()
    for case in receipt["cases"]:
        ref = report["cases"][case["name"]]
        params = dict(path=str(folder/case["source"]), profile=_read(folder/case["profile"]), levels=[2.5],
                      filters=["TRILINEAR"], color_space="NORMAL", sample_domain="CONTINUOUS",
                      normal_tolerance_degrees=5, probes=case["points"], normal_y="POS_Y", timeout=300)
        for convention in ("POS_Y", "NEG_Y"):
            reply = bt.atlas_mipmaps(**params, receiver_y=convention)
            _require(reply["ok"] and not reply["data"]["file_changed"], "法线板复核失败")
            row, = reply["data"]["results"]
            status = "PASS" if case["name"] == "safe" else "FAIL"
            same = convention == "POS_Y"
            _require(row["angle"]["status"] == status and
                     row["status"] == reply["data"]["status"] == (status if same else "FAIL"),
                     "法线角度或通道判定错误")
            for name, key in (("angle", "degrees"), ("convention", "convention_degrees"),
                              ("received", "flipped_degrees")):
                if same and name != "angle":
                    continue
                peak = row[name]
                _require(peak["length_certified"] and max(ref[key])-1e-9 <= peak["lower_degrees"]
                         <= peak["upper_degrees"] <= 180, "角度区间不符")
                for i, sample in enumerate(row["samples"]):
                    _require(isclose(sample[name+"_degrees"], ref[key][i], abs_tol=1e-9), "实际探针角度不符")
            for i, sample in enumerate(row["samples"]):
                for field, key in (("actual", "theoretical_rgb"), ("owner_only", "theoretical_reference_rgb")):
                    _require(all(isclose(a, b, abs_tol=1e-9) for a, b in
                                 zip(sample[field], ref[key][i], strict=True)), "法线板实际颜色或隔离参考不符")
            ref[convention] = {k: row[k] for k in ("angle", "convention", "received") if k in row}
    return report


def _joint(folder, receipt, intervals=None):
    report = review_atlas_optimized.review(folder, receipt, continuous_lod=intervals is not None)
    bt = _tools()
    rows = receipt["rows"]
    candidates = []
    for row in rows:
        if row["kind"] == "AO":
            candidates.append(dict(maps={}, triangles=row["triangles"]))
        candidates[-1]["maps"][row["kind"]] = dict(
            path=str(folder/row["source"]), profile=_read(folder/row["profile"]))
    choices = []
    budgets = intervals or ((10, 7), (20, 5), (12, 5), (5, .30), (1, .30), (0, 0))
    for case, (limit, angle, *span) in zip(receipt["decisions"], budgets, strict=True):
        levels = span[0] if span else [2.5]
        result = bt.atlas_spacing(image_size=[128, 128], levels=levels, candidates=candidates,
                                  continuous_lod=bool(span),
                                  sample_domain="CONTINUOUS", max_error=limit, timeout=600,
                                  normal_maps={"NORMAL": dict(tolerance_degrees=angle,
                                                               normal_y="POS_Y", receiver_y="POS_Y")})
        _require(result["ok"] and case["max_error"] == limit and case["angle"] == angle
                 and isfinite(case["elapsed_s"]) and case["elapsed_s"] > 0
                 and isfinite(case["cpu_s"]) and case["cpu_s"] >= 0, "联合复核、计时或恢复错误")
        selection = result["data"]["selection"]
        _require(selection == case["selection"] and selection["domain"] == "TRIANGLES"
                 and (not span or case["levels"] == levels and selection["continuous_lod"]), "联合选择已改变")
        areas = []
        for trial, source in zip(selection["candidates"], rows[::2], strict=True):
            ao, normal = (trial["maps"][k] for k in ("AO", "NORMAL"))
            _require(ao["unit"] == "RGB8" and normal["unit"] == "DEGREES"
                     and normal["limiting"]["length_certified"] and not any(
                         entry["file_changed"] for entry in (ao, normal)), "单位、方向或文件异常")
            passed = ao["limiting"]["upper"] <= limit and normal["limiting"]["upper"] <= angle
            _require(trial["core_pixels"] == source["core_pixels"] and source["margin_px"] == trial["margin_px"]
                     and trial["eligible"] == passed, "候选面积或联合误差判断不符")
            if span:
                edges = selection["breakpoints"]
                expected = [list(v) for v in zip(edges, edges[1:])]
                for entry in (ao, normal):
                    _require([v["level_range"] for v in entry["intervals"]] == expected
                             and all(a <= v["worst"]["level"] <= b for (a, b), v in
                                     zip(expected, entry["intervals"], strict=True)), "层级分段或归属错误")
            if passed:
                areas.append(source["core_pixels"])
        if not areas:
            _require(span and selection["status"] == "NO_MATCH" and selection["index"] is None
                     and selection["bake_args"] is None and case["applied"] is None
                     and case["unchanged"] is True, "无解时不能执行")
            choices.append(None)
            continue
        _require(selection["status"] == "SELECTED" and case["restored"] is True, "执行或恢复失败")
        winner = rows[2*selection["index"]]
        _require(max(areas) == winner["core_pixels"] and selection["bake_args"]["margin_px"] == winner["margin_px"]
                 and _vertices(case["applied"]) == _vertices(winner["triangles"]), "获选 UV 重放不符")
        choices.append(winner["core_pixels"])
    if not intervals:
        _require(len(set(choices)) >= 3 and choices[0] > choices[-1], "未观察到面积差异")
    return dict(report, chosen_pixels=choices)


def review(folder, receipt, case):
    if case == "atlas_normal_board":
        return _board(folder, receipt)
    if case == "atlas_joint":
        return _joint(folder, receipt)
    raise ValueError("未知样例")
