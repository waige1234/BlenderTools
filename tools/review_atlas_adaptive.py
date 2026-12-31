"""独立核对固定斜边、凹 L 三角形、原始覆盖和 RGB8 图集。"""

from math import ceil, dist, isfinite

if __package__:
    from .review_atlas_samples import _measure, _read, _require, _tools
else:
    from review_atlas_samples import _measure, _read, _require, _tools


CASES = (("strict", 0, 11, .85**2), ("medium", 8, 9, .85), ("tight", 32, 7, 1.))
_SIZE = 128
_RGB = (bytes(3), b"\xff\0\0", b"\0\xff\0")
_FIXED = [(14, 14), (53, 14), (53, 112), (14, 74)]
_MOVABLE = [(0, 0), (29, 0), (52, 0), (0, 38), (29, 38), (52, 38), (0, 96), (29, 96)]
_FACES = [(0, 1, 4, 3), (1, 2, 5, 4), (3, 4, 7, 6)]


def _check_group(group, vertices, faces):
    _require(len(group) == 2*len(faces), "面角三角形数量不符")
    loops, seen = [], {}
    for tri in group:
        _require(len(tri) == 3, "三角形面角数不符")
        indices = []
        for point in tri:
            _require(len(point) == 2 and all(type(n) in (int, float) and isfinite(n) for n in point),
                     "面角坐标无效")
            i = min(range(len(vertices)), key=lambda j: dist(vertices[j], point))
            _require(dist(vertices[i], point) < .001 and seen.setdefault(i, point) == point,
                     "顶点位置或共享边连续性不符")
            indices.append(i)
        (x, y), (a, b), (c, d) = tri
        _require((a-x)*(d-y) > (b-y)*(c-x), "三角形退化或翻转")
        loops.append(indices)
    for face in faces:
        parts = [set(ids) for ids in loops if set(ids) <= set(face)]
        _require(len(parts) == 2 and parts[0] & parts[1] in (set(face[::2]), set(face[1::2])),
                 "四边面实际剖分不完整")
    return loops


def _triangles(before, after, p, scale):
    _require(len(before) == len(after) == 2 and before[0] == after[0], "固定岛位置变化")
    _check_group(before[0], _FIXED, [(0, 1, 2, 3)])
    initial = [(17+x, 16+y) for x, y in _MOVABLE]
    moved = [(53+2*p+x*scale, p+y*scale) for x, y in _MOVABLE]
    _require(_check_group(before[1], initial, _FACES) == _check_group(after[1], moved, _FACES),
             "排布改变了实际面角剖分")


def _mask(p, scale, padding=0):
    """由两条独立轮廓推导各扫描行。用行段的八邻域扩张复核供体覆盖。"""
    result = bytearray(_SIZE*_SIZE)

    def fill(tag, row, left, right):
        for y in range(row-padding, row+padding+1):
            a = y*_SIZE+left-padding
            b = y*_SIZE+right+padding
            _require(result.count(0, a, b)+result.count(tag, a, b) == b-a, "预期外扩重叠")
            result[a:b] = bytes([tag])*(b-a)

    # 梯形斜边从 (14,74) 到 (53,112)，像素中心不会恰落在斜边上。
    for y in range(14, 112):
        start = max(14, ceil(14+(y+.5-74)*39/38-.5))
        fill(1, y, start, 53)
    left = 53+2*p
    for y in range(round(96*scale)):
        width = 52 if y+.5 < 38*scale else 29
        fill(2, y+p, left, left+round(width*scale))
    return result


def _refinement(folder, row, p, scale, profile):
    name = row["name"]
    proof = row["refinement"]
    opts = dict(filters=["TRILINEAR"], sample_domain="CONTINUOUS", triangles=row["triangles_after"])
    reply = _tools().atlas_spacing(image_size=[_SIZE, _SIZE], profile=profile, levels=[2.5],
                                   max_error=row["max_error"], timeout=180, **opts)
    _require(reply["ok"] and proof["fixed"] == reply["data"]["fixed"] and
             isfinite(proof["seconds"]) and proof["seconds"] > 0, "固定排布的扩边复查不符")
    fixed = proof["fixed"]
    minimum = {"strict": 11, "medium": 8, "tight": 6}[name]
    radii = list(dict.fromkeys((p, minimum, minimum-1)))
    _require(fixed["status"] == "COVERED" and fixed["minimum_margin_px"] == minimum and
             [r["margin_px"] for r in proof["trials"]] == radii, "缺少边界对照")
    from BlenderTools._atlas_edges import _pixels, _unpack
    peaks = []
    for trial, pad in zip(proof["trials"], radii, strict=True):
        stem = name if pad == p else f"{name}_{pad}"
        path = folder/(stem+".png")
        source = _read(folder/(stem+".profile.json"))
        labels, w, h, margin = _unpack(source)
        pixels, digest = _pixels(path, _SIZE, _SIZE)
        _require(trial["png"] == path.name and trial["restored"] is True and (w, h, margin) == (_SIZE, _SIZE, pad)
                 and isfinite(trial["seconds"]) and trial["seconds"] > 0 and source["png_sha256"] == digest
                 and source["core_sha256"] == profile["core_sha256"] and labels == _mask(p, scale)
                 and pixels == b"".join(_RGB[i] for i in _mask(p, scale, pad)), "局部复烤像素或恢复不符")
        report = _measure(path, source, [2.5], tolerance=row["max_error"], **opts)
        data, = report["results"]
        bound = "current" if pad == p else "selected" if pad == minimum else "previous"
        _require(report == trial["report"] and report["domain"] == "TRIANGLES" and data["exact_color_peak"]
                 and data["error_ceiling"] == data["error_bound"] == fixed[bound]["error_bound"]
                 and data["status"] == report["status"] == ("FAIL" if pad < minimum else "PASS"),
                 "实际三角形连续误差和预算不符")
        peaks.append(data["max_error"])
    return dict(minimum=minimum, radii=radii, peaks=peaks)


def _review_case(folder, row, spec):
    from BlenderTools._atlas_edges import _pixels, _unpack

    name, limit, p, scale = spec
    _require(row["name"] == name and row["max_error"] == limit and row["margin_px"] == p
             and 2*p <= row["gap"] < 2*p+.001 and row["scale"] == scale and all(row[k] is True for k in
             ("restored", "bake_restored", "preview_restored", "fixed_unchanged")), "容限、排布或恢复不符")
    _triangles(row["triangles_before"], row["triangles_after"], p, scale)
    _require(row["profile"] == name+".profile.json" and row["png"] == name+".png", "文件名不符")
    path = folder/(name+".png")
    profile = _read(folder/(name+".profile.json"))
    owners, w, h, pad = _unpack(profile)
    _require((w, h, pad) == (_SIZE, _SIZE, p), "尺寸或外扩不符")
    pixels, digest = _pixels(path, w, h)
    _require(row["sha256"] == profile["png_sha256"] == digest, "图集文件已变")
    _require(owners == _mask(p, scale), "原始核心与轮廓不符")
    members = [owners.count(i) for i in (1, 2)]
    core = sum(members)
    _require(members == row["member_pixels"] and core == row["core_pixels"]
             and row["coverage"] == core/(w*h), "覆盖率不符")
    padded = _mask(p, scale, p)
    _require(pixels == b"".join(_RGB[i] for i in padded)
             and owners.count(0)-padded.count(0) == row["edge_checked"] > 0, "外扩或实际 RGB 不符")
    report = _measure(path, profile, [2.5], filters=["TRILINEAR"], points=[[52, 24]])
    measured, = report["results"]
    _require(row["measured"] == {k: v for k, v in measured.items() if k != "samples"}
             and measured["checked_pixels"] == core and measured["max_error"] <= limit,
             "缩小复读不符或超过容限")
    # 指定中心的 8×8 右邻权重是 1/16，层间权重 1/2，右邻每列贡献 1/256。
    # 从绿色首列（53+p）至第 63 列恰有 11-p 列绿色。细层仍是全红。
    sample, = measured["samples"]
    _require(sample["actual"] == [255-(11-p), 11-p, 0] and sample["owner_only"] == [255, 0, 0],
             "斜边右侧核心取样颜色不符")
    costs = {k: row[k] for k in ("seconds", "cpu_seconds", "bake_seconds", "bake_cpu_seconds")}
    _require(all(type(v) in (float, int) and isfinite(v) and v >= 0 for v in costs.values())
             and costs["seconds"] >= costs["bake_seconds"] > 0
             and costs["cpu_seconds"] >= costs["bake_cpu_seconds"], "计时不完整")
    return dict(margin_px=p, tolerance=limit, scale=scale, member_pixels=members, core_pixels=core,
                coverage=row["coverage"], rgb=sample["actual"], edge_checked=row["edge_checked"],
                max_error=measured["max_error"], foreign_pixels=measured["foreign_pixels"],
                background_pixels=measured["background_pixels"], changed_pixels=measured["contaminated_pixels"],
                refinement=_refinement(folder, row, p, scale, profile), **costs)


def review(folder, receipt):
    bt = _tools()
    _require(receipt["size"] == [_SIZE, _SIZE] and receipt["level"] == 2.5 and receipt["restored"] is True
             and len(receipt["cases"]) == len(CASES), "排布实测回执不完整")
    out = {}
    for row, spec in zip(receipt["cases"], CASES, strict=True):
        name, limit, p, _ = spec
        advice = bt.atlas_spacing(image_size=[_SIZE, _SIZE], levels=[2.5], filters=["TRILINEAR"],
                                  sample_domain="CONTINUOUS", max_error=limit, timeout=120)
        _require(advice["ok"] and advice["data"] == row["advice"] and row["advice"]["feasible"]
                 and row["advice"]["margin_px"] == p, "重新计算的建议与实机参数不符")
        out[name] = _review_case(folder, row, spec)
    _require(out["strict"]["core_pixels"] < out["medium"]["core_pixels"] < out["tight"]["core_pixels"]
             and not out["strict"]["changed_pixels"] and out["tight"]["foreign_pixels"] > 0,
             "未复现覆盖率和串色对照")
    return out
