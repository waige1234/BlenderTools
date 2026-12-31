"""复核连续 LOD 的实际渲染板、区间峰值和跨层选择。"""

from math import isclose

if __package__:
    from . import review_atlas_lod_board
    from .review_atlas_joint import _joint
    from .review_atlas_samples import _tools, _read, _require
else:
    import review_atlas_lod_board
    from review_atlas_joint import _joint
    from review_atlas_samples import _tools, _read, _require


def _board(folder, receipt):
    report = review_atlas_lod_board.review(folder, receipt)
    bt = _tools()
    for case in receipt["cases"]:
        ref = report["cases"][case["name"]]
        normal = case["color_space"] == "NORMAL"
        probes = [[*p, z] for p in case["points"] for z in case["levels"]]
        result = bt.atlas_mipmaps(path=str(folder/case["source"]), profile=_read(folder/case["profile"]),
                                  levels=[0, 1], filters=["TRILINEAR"], continuous_lod=True, probes=probes,
                                  sample_domain="CONTINUOUS", color_space=case["color_space"], timeout=180)
        _require(result["ok"] and not result["data"]["file_changed"], "采样板来源已改变")
        row, = result["data"]["results"]
        samples = row["samples"]
        key = "angle_degrees" if normal else "error"
        n = len(case["levels"])
        _require(row["level_range"] == [0, 1] and row["status"] == "FAIL" and len(samples) == 2*n,
                 "区间或探针数量异常")
        for i, val in enumerate(samples):
            _require([*val["position"], val["level"]] == probes[i] and
                     isclose(val[key], ref["errors"][i] if i < n else 0, abs_tol=1e-9), "层间误差不符")
        for i, sample in enumerate(samples[:n]):
            for k, expected in (("actual", "theoretical_rgb"), ("owner_only", "theoretical_reference_rgb")):
                _require(all(isclose(v, u, abs_tol=1e-9) for v, u in
                             zip(sample[k], ref[expected][i], strict=True)), "未归一化颜色或权重不符")
        ref["domain"] = row["angle" if normal else "local"]
    return report


def _edge_samples(folder, rows):
    """在同一个实际位置检查区间两端和内部。这里的容限只用于该点。"""
    bt = _tools()
    probes = (("AO", [64, 110.5], [2.5, 3, 3.25], 8),
              ("NORMAL", [72.5, 20], [3, 3.5, 4], 9.38))
    values = {}
    for row, (kind, point, levels, budget) in zip(rows[:2], probes, strict=True):
        opts = (dict(tolerance=budget) if kind == "AO" else
                dict(color_space="NORMAL", normal_tolerance_degrees=budget))
        _require(row["kind"] == kind and row["margin_px"] == 4, "近边探针来源不符")
        result = bt.atlas_mipmaps(path=str(folder/row["source"]), profile=_read(folder/row["profile"]),
                                  levels=[levels[0], levels[-1]], filters=["TRILINEAR"], continuous_lod=True,
                                  sample_domain="CONTINUOUS", triangles=row["triangles"], timeout=180,
                                  probes=[[*point, z] for z in levels], **opts)
        _require(result["ok"] and not result["data"]["file_changed"], "真实探针或文件不符")
        points = [p for seg in result["data"]["results"] for p in seg["samples"]]
        _require([p["level"] for p in points] == levels and all(p["position"] == point for p in points),
                 "探针层级、位置或分段不符")
        errors = [p["angle_degrees"] if kind == "NORMAL" else p["error"] for p in points]
        _require(max(errors[0], errors[2]) < budget < errors[1], "未复现两端漏检的局部峰")
        values[kind] = errors
    return values


def review(folder, receipt, case):
    if case == "atlas_lod_board":
        return _board(folder, receipt)
    if case == "atlas_lod":
        budgets = ((40, 10, [1.75, 2.5]), (40, 10, [2, 3]), (40, 10, [2.5, 3.25]),
                   (16, 2.1, [2.5, 3.25]), (12, 1.5, [2.5, 3.25]), (5, 2.1, [2.5, 3.25]))
        report = _joint(folder, receipt, budgets)
        _require(report["chosen_pixels"] == [12544, 10816, 9216, 8464, 7056, None],
                 "跨层级的阻断或获选档位变化")
        report["edge_samples"] = _edge_samples(folder, receipt["rows"])
        return report
    raise ValueError("未知样例")
