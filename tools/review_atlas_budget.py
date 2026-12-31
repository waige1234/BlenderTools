"""在独立投射对照复核后，核对真实交付物的串色、解码约定和固定布局。"""

import json
from time import perf_counter, process_time

if __package__:
    from .review_atlas_samples import _measure, _require, _tools
else:
    from review_atlas_samples import _measure, _require, _tools


def review(folder, receipt):
    """由统一启动器先核实文件名、像素和样本设置。这里只读已核实的成品。"""
    bt = _tools()
    profiles = []
    summary = {}
    layout = {}
    for row in receipt["rows"]:
        name = row["source"]
        profile = json.loads((folder/row["profile"]).read_text(encoding="utf8"))
        normal = name.startswith("normal_")
        profiles.append(profile["coverage_sha256"])
        if not layout:
            for level in (2, 3.5, 4.5):
                r = bt.atlas_spacing(image_size=profile["size"], levels=[level], profile=profile, timeout=120)
                _require(r["ok"], "固定图集间距分析失败")
                layout[str(level)] = r["data"]
        start, cpu = perf_counter(), process_time()
        options = dict(filters=["TRILINEAR"], limit=2, color_space="NORMAL" if normal else "RAW")
        if normal:
            polarity = row["normal_y"]
            opposite = "NEG_Y" if polarity == "POS_Y" else "POS_Y"
            options.update(normal_y=polarity, receiver_y=opposite)
            matched = _measure(folder/name, profile, [0], **dict(options, receiver_y=polarity))
            _require(matched["status"] == "PASS" and not matched["convention_error_pixels"],
                     "法线按原约定读取的方向不符")
        result = _measure(folder/name, profile, [0, 2, 3.5, 4.5], **options)
        original, fine, middle, coarse = result["results"]
        _require(not original["risk_pixels"] and not fine["risk_pixels"] and not fine["contaminated_pixels"]
                 and middle["background_pixels"] > 0 and coarse["foreign_pixels"] > 0
                 and coarse["contaminated_pixels"] > 0, "缩小过滤边界对照不符")
        if normal:
            _require(original["convention_error_pixels"] > 0 and original["max_convention_degrees"] > 80
                     and not original["contaminated_pixels"] and coarse["max_angle_degrees"] > 1,
                     "绿通道错误解码和跨界偏差未分离")
        summary[name] = dict(seconds=perf_counter()-start, cpu=process_time()-cpu, rows=result["results"])
    _require(len(profiles) == 6 and len(set(profiles)) == 1 and len(summary) == 6, "投射样本实际布局不同")
    _require(layout["2"]["fixed"]["status"] == "COVERED"
             and layout["4.5"]["fixed"]["status"] == "REPACK", "实际布局与过滤范围不符")
    return dict(layout=layout, results=summary)


def guarded(folder, receipt):
    """按 4.5 级建议重新布置双低模。独立复原核心、扩边及固定区域的期望值。"""
    from hashlib import sha256
    from math import isfinite

    if __package__:
        from .review_atlas_conventions import _regions, _verify_calls
        from .run_render_test import decode
    else:
        from review_atlas_conventions import _regions, _verify_calls
        from run_render_test import decode

    bt = _tools()
    from BlenderTools._atlas_edges import _unpack

    advice = bt.atlas_spacing(image_size=[512, 512], levels=[4.5])["data"]
    _require(advice["margin_px"] == 47 and advice["gap_px"] == 94 and advice["feasible"]
             and receipt["device"] == "CPU" and receipt["conflicts"] == {"normal_g": True}
             and receipt["restored"] is True, "重排设置或恢复不符")
    line = bytes(47)+bytes([1])*162+bytes(94)+bytes([2])*162+bytes(47)
    mask = bytes(47*512)+line*418+bytes(47*512)
    expected = (("normal_pos", "POS_Y", None), ("normal_neg", "NEG_Y", None), ("ao_64", None, 64))
    results = {}
    for row, (name, sign, count) in zip(receipt["rows"], expected, strict=True):
        path = folder/(name+".png")
        record = folder/(name+".json")
        _require(row["source"] == path.name and row["profile"] == record.name and row["restored"] is True
                 and row["kind"] == ("NORMAL" if sign else "AO") and row["normal_y"] == sign
                 and row["ao_samples"] == count and row["size"] == 512 and row["margin_px"] == 47
                 and row["core_pixels"] == 324*418 and row["padded_pixels"] == 512**2-324*418
                 and row["remaining"] == 0 and 0 < row["peak_bytes"] <= receipt["peak_bytes"]
                 and all(isfinite(row[k]) and row[k] > 0 for k in ("plan_s", "elapsed_s", "cpu_s")),
                 "重排投射回执不符")
        _verify_calls(row["calls"], sign, count)
        profile = json.loads(record.read_text(encoding="utf8"))
        data = path.read_bytes()
        _require(_unpack(profile) == (mask, 512, 512, 47)
                 and sha256(data).hexdigest() == row["sha256"] == profile["png_sha256"], "重排覆盖或 PNG 改变")
        pixels = decode(data, 512, 512)
        regions = _regions(pixels)
        _require(regions == row["regions"], "重排样本复读不符")
        means = [[v/1024 for v in r["sums"]] for r in regions]
        if sign:
            a, b = (218, 37) if sign == "POS_Y" else (37, 218)
            reference = ((128, 128, 255), (128, a, 218), (128, b, 218), (128, 128, 255))
            _require(all(abs(v-ref) <= 1 for rgb, target in zip(means, reference)
                         for v, ref in zip(rgb, target)), "重排后的方向异常")
        else:
            _require(all(r == g == b for r, g, b in means)
                     and min(means[0][0], means[3][0]) > 245 and max(means[1][0], means[2][0]) < 225,
                     "重排后的遮蔽异常")
        measured = _measure(path, profile, [2, 3.5, 4.5], filters=["TRILINEAR"],
                            color_space="NORMAL" if sign else "RAW")
        _require(measured["status"] == "PASS" and not measured["risk_pixels"]
                 and not measured["contaminated_pixels"], "推荐间距下仍有污染")
        results[name] = dict(means=means, rows=measured["results"])
    fixed = bt.atlas_spacing(image_size=[512, 512], levels=[4.5], profile=profile, timeout=120)["data"]["fixed"]
    _require(fixed["status"] == "COVERED" and fixed["minimum_margin_px"] <= 47, "重排覆盖不足")
    return dict(fixed=fixed, results=results)
