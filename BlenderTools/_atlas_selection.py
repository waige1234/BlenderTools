"""只读复查实际候选图集。按所有成员贴图的误差和核心面积排序。"""

from ._atlas_mipmaps import _coverage, atlas_mipmaps
from ._core import checked
from ._queries import _invalid


def _choice(item, size, levels, modes, depth, tolerance, index, minimum):
    if (type(item) is not dict or set(item)-{"maps", "triangles"} or
            type(item.get("maps")) is not dict or not 1 <= len(item["maps"]) <= 8):
        _invalid("candidates", "每个候选需要 maps，按名称提供 1 至 8 张同布局的成图")
    triangles = item.get("triangles")
    evidence = {}
    baseline = None
    blockers = []
    for name, source in checked(item["maps"].items()):
        if (type(name) is not str or not name.strip() or len(name) > 64 or
                type(source) is not dict or set(source) != {"path", "profile"}):
            _invalid("candidates", "贴图名称为非空短字符串，值须包含 path 和 profile")
        profile = source["profile"]
        owners, w, h, margin_px, labels, mapping = _coverage(profile)
        if [w, h] != size:
            _invalid("candidates", "图集尺寸不一致")
        if baseline is None:
            baseline = labels, mapping, margin_px
            core = len(labels)-labels.count(0)
            counts = [owners.count(i) for i in range(1, max(owners)+1)]
            identity = (len(counts), mapping, sorted(item["maps"], key=str), triangles is not None)
        elif baseline != (labels, mapping, margin_px):
            _invalid("candidates", "同一方案中贴图的核心归属、岛映射或扩边不同")
        report = atlas_mipmaps(**source, levels=levels, filters=modes, sample_domain="CONTINUOUS",
                               triangles=triangles, local_depth=depth, tolerance=tolerance, limit=1)()
        # 必须证明接收的文件就是该次方案产物，即使重编码只更改元数据也不能沿用旧回执。
        if report["file_changed"]:
            blockers.append(dict(map=name, reason="FILE_CHANGED"))
        if report["status"] != "PASS":
            blockers.append(dict(map=name, reason=report["status"]))
        rows = []
        for r in report["results"]:
            if r["missing_reference"]:
                low, high, point = None, None, r["weight_worst"]
            elif r["exact_color_peak"]:
                low = high = r["max_error"]
                point = r["worst"]
            else:
                local = r["local"]
                low, high, point = local["lower"], local["upper"], local["worst"]
            rows.append(dict(level=r["level"], filter=r["filter"], lower=low, upper=high, worst=point))
        peak = max(rows, key=lambda x: 256 if x["upper"] is None else x["upper"])
        evidence[name] = dict(status=report["status"], png_sha256=report["png_sha256"],
                              file_changed=report["file_changed"], limiting=peak)
    area = core/(w*h)
    if area < minimum:
        blockers.append(dict(reason="MIN_COVERAGE"))
    return identity, dict(index=index, core_pixels=core, member_pixels=counts, coverage=area,
                          margin_px=margin_px, eligible=not blockers, blockers=blockers, maps=evidence)


def select(candidates, size, levels, modes, depth, tolerance, minimum):
    rows = []
    baseline = None
    for index, item in enumerate(checked(candidates)):
        identity, row = _choice(item, size, levels, modes, depth, tolerance, index, minimum)
        if baseline is not None and identity != baseline:
            _invalid("candidates", "候选之间的贴图名称、成员数量、岛映射或采样域不一致")
        baseline = identity
        rows.append(row)

    def score(row):
        peak = max(entry["limiting"]["upper"] for entry in row["maps"].values())
        return -row["core_pixels"], peak, row["index"]

    best = min((r for r in rows if r["eligible"]), key=score, default=None)
    return dict(status="SELECTED" if best else "NO_MATCH",
                domain="TRIANGLES" if baseline[3] else "CORE_CELLS",
                min_coverage=minimum, local_depth=depth, candidates=rows,
                eligible_count=sum(r["eligible"] for r in rows),
                index=best["index"] if best else None, coverage=best["coverage"] if best else None,
                bake_args=dict(margin_px=best["margin_px"]) if best else None)
