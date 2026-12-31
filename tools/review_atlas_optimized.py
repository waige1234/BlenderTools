"""按投射时的真实三角形独立复读两低模图集。此处只核对证据，不选择间距。"""

from hashlib import sha256
import json
from math import ceil, dist, isclose, isfinite
from pathlib import Path

if __package__:
    from .review_atlas_conventions import _verify_calls
    from .review_atlas_samples import _tools
    from .run_render_test import decode, require
else:
    from review_atlas_conventions import _verify_calls
    from review_atlas_samples import _tools
    from run_render_test import decode, require


_SIZE = 128
_MARGINS = (4, 6, 8, 9, 11)


def _geometry(receipt):
    original, frozen = receipt["original"], receipt["evaluated"]
    require(len(original) == len(frozen) == 3, "投射对象数量不符")
    profiles = [[(0, 0), (.5, 0)], [(.5, 0), (1, 0)], [(0, .35), (.25, .35), (.5, .1), (.75, .35), (1, .35)]]
    for idx, (profile, base, actual) in enumerate(zip(profiles, original, frozen, strict=True)):
        expected = [(x, y, z) for x, z in profile for y in (0, 1)]
        require(len(base["vertices"]) == len(expected)
                and all(dist(a, b) < 1e-6 for a, b in zip(expected, base["vertices"]))
                and base["faces"] == [[i, i+2, i+3, i+1] for i in range(0, len(expected)-2, 2)],
                "低模或凹槽原始几何不符")
        if idx < 2:
            require(actual["vertices"] == base["vertices"] and actual["triangles"] == 2
                    and len(actual["faces"]) == 2 and all(len(f) == 3 for f in actual["faces"]),
                    "低模未按三角化结果投射")
        else:
            require(len(actual["vertices"]) > len(expected) and actual["triangles"] > base["triangles"]
                    and any(.1 < z < .34 for _, _, z in actual["vertices"]), "高模缺少求值倒角")


def _bounds(groups, margin, scale):
    """两件低模各一矩形。检查实际剖分、角点、位置和等比缩放。"""
    require(len(groups) == 2, "低模数量不符")
    boxes = []
    start = margin
    for width, triangles in zip((69, 59), groups, strict=True):
        require(len(triangles) == 2 and all(len(t) == 3 for t in triangles), "投射三角形不完整")
        xs, ys = zip(*(point for tri in triangles for point in tri))
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        expected = (start, margin, start+width*scale, margin+_SIZE*scale)
        require(dist((x0, y0, x1, y1), expected) < .001, "低模位置或缩放不符")
        parts = []
        for (x, y), (a, b), (c, d) in triangles:
            require((a-x)*(d-y) > (b-y)*(c-x), "退化或翻转三角形")
            parts.append({(x, y), (a, b), (c, d)})
        require(parts[0] | parts[1] == {(x0, y0), (x1, y0), (x1, y1), (x0, y1)}
                and parts[0] & parts[1] in ({(x0, y0), (x1, y1)}, {(x0, y1), (x1, y0)}), "对角线不符")
        boxes.append((x0, y0, x1, y1))
        start = start+width*scale+2*margin if margin else 0
    return boxes


def _read_pixels(raw, owners, boxes, p, kind, profile):
    """逐像素验证矩形核心、八邻域的最早同距供体和未覆盖背景。"""
    def pixel(x, y):
        i = 3*((_SIZE-1-y)*_SIZE+x)
        return raw[i:i+3]

    spans = [tuple(ceil(v-.5) for v in rect) for rect in boxes]
    blank = bytes([128, 128, 255]) if kind == "NORMAL" else bytes(3)
    core = sha256()
    padded = 0
    for y in range(_SIZE):
        for x in range(_SIZE):
            tag = 0
            value = pixel(x, y)
            for i, (a, b, c, d) in enumerate(spans, 1):
                r = max(0, a-x, x-c+1, b-y, y-d+1)
                if r > p:
                    continue
                if not r:
                    tag = i
                    core.update(value)
                    if kind == "AO":
                        require(value[0] == value[1] == value[2], "AO 核心不是灰度")
                else:
                    require(value == pixel(max(a, x-r), max(b, y-r)), "边距供体不符")
                    padded += 1
                break
            else:
                require(value == blank, "未覆盖区域被修改")
            require(owners[y*_SIZE+x] == tag, "掩码与实际低模三角形不符")
    require(core.hexdigest() == profile["core_sha256"], "投射核心摘要不符")
    return padded


def _regions(raw, boxes, kind):
    rows = []
    for x0, y0, x1, y1 in boxes:
        x = int((x0+x1)/2)
        for fraction in (.25, .75):
            y = int(y0+fraction*(y1-y0))
            sums = [sum(raw[3*((_SIZE-1-j)*_SIZE+i)+k] for i in range(x-4, x+4) for j in range(y-4, y+4))
                    for k in range(3)]
            rows.append(dict(center=[x, y], sums=sums))
    means = [[v/64 for v in row["sums"]] for row in rows]
    if kind == "NORMAL":
        targets = [(128, 128, 255), (128, 218, 218), (128, 37, 218), (128, 128, 255)]
        require(all(abs(v-ref) <= 1 for m, t in zip(means, targets) for v, ref in zip(m, t)),
                "平面或倾斜切线法线不符")
    else:
        require(all(means[i][0] > 245 and means[i][0]-means[j][0] > 20 for i, j in ((0, 1), (3, 2))),
                "未观察到两侧平面与凹槽遮蔽差异")
    return rows


def _optimization(row, p, continuous_lod=False):
    # 仅本例为两矩形等高、并排放置。扣除两个外边距和中央间隔即为可用宽度。
    limit = 1-4*p/_SIZE
    expected = 1-2*p/_SIZE
    while expected > limit:
        expected *= .85
    base, scale = row["baseline_scale"], row["scale"]
    info = row["optimization"]
    args = dict(levels=[2.5], max_error=8) if p == 9 else dict(margin_px=p)
    if p == 9 and continuous_lod:
        args.update(levels=[1.75, 2.5], continuous_lod=True)
    require(row["pack_args"] == dict(args, optimize=True) and isclose(base, expected, abs_tol=2e-6)
            and base == info["baseline_scale"] < scale <= limit and limit-scale < .0001
            and 0 < info["steps"] <= 12 and isclose(info["movable_area_ratio"], (scale/base)**2),
            "排布输入、基线、搜索步数或面积比不符")


def review(folder, receipt, *, continuous_lod=False):
    _tools()
    from BlenderTools._atlas_edges import _unpack

    folder = Path(folder)
    require(receipt["pid"] > 0 and receipt["build"] and receipt["device"] == "CPU" and receipt["size"] == _SIZE
            and receipt["restored"] is True, "实机投射环境不符")
    _geometry(receipt)
    _bounds(receipt["source_uv"], 0, 1)
    results = {}
    peak = 0
    pairs = [(p, kind) for p in _MARGINS for kind in ("AO", "NORMAL")]
    for (p, kind), row in zip(pairs, receipt["rows"], strict=True):
        stem = f"{kind.lower()}_{p}"
        file, record = folder/(stem+".png"), folder/(stem+".profile.json")
        normal, samples = ("POS_Y", None) if kind == "NORMAL" else (None, 16)
        require(row["source"] == file.name and row["profile"] == record.name and row["kind"] == kind
                and row["margin_px"] == p and row["size"] == _SIZE and row["normal_y"] == normal
                and row["ao_samples"] == samples and all(row[k] is True for k in
                ("restored", "bake_restored", "preview_restored")), "投射清单或恢复状态错误")
        _verify_calls(row["calls"], normal, samples)
        require(all(c["cage_extrusion"] == .5 and c["max_ray_distance"] == 1 for c in row["calls"]),
                "投射距离不符")
        base, scale = row["baseline_scale"], row["scale"]
        _optimization(row, p, continuous_lod)
        require(2*p <= row["gap_px"] < 2*p+.001, "间距不符")
        boxes = _bounds(row["triangles"], p, scale)
        profile = json.loads(record.read_bytes())
        owners, w, h, radius = _unpack(profile)
        require((w, h, radius) == (_SIZE, _SIZE, p), "覆盖回执尺寸错误")
        data = file.read_bytes()
        require(sha256(data).hexdigest() == profile["png_sha256"] == row["sha256"], "交付图集已变")
        raw = decode(data, w, h)
        require(_read_pixels(raw, owners, boxes, p, kind, profile) == row["padded_pixels"], "边距数量不符")
        regions = _regions(raw, boxes, kind)
        counts = [owners.count(i) for i in (1, 2)]
        require(regions == row["regions"] and counts == row["member_pixels"]
                and sum(counts) == row["core_pixels"] and row["coverage"] == sum(counts)/(w*h),
                "区域颜色或实际核心面积不符")
        require(all(isfinite(row[k]) and row[k] >= 0 for k in ("elapsed_s", "plan_s", "cpu_s", "pack_s",
                "pack_cpu_s")) and row["elapsed_s"] > 0 and 0 < row["peak_bytes"] >= peak, "开销记录不符")
        peak = row["peak_bytes"]
        if kind == "AO":
            pair = row
        else:
            require(all(pair[k] == row[k] for k in ("triangles", "scale", "baseline_scale", "member_pixels",
                    "pack_s", "pack_cpu_s", "optimization", "pack_args")), "同一间距下 AO 与法线布局不一致")
        results[file.name] = dict(scale=scale, baseline_scale=base, core_pixels=sum(counts),
                                  coverage=row["coverage"], elapsed_s=row["elapsed_s"], cpu_s=row["cpu_s"],
                                  regions=[[v/64 for v in r["sums"]] for r in regions])
    require(receipt["peak_bytes"] >= peak, "峰值内存记录不符")
    return dict(files=results, peak_bytes=receipt["peak_bytes"], restored=True)
