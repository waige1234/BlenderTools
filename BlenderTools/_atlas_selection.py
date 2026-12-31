"""只读复查实际候选图集。按所有成员贴图的误差和核心面积排序。"""

from ._atlas_mipmaps import _coverage, atlas_mipmaps
from ._core import checked
from ._queries import _invalid


def _rules(named):
    if named is None:
        return {}
    if type(named) is not dict or not 1 <= len(named) <= 8:
        _invalid("normal_maps", "按贴图名称提供角度上限，可选同时注明贴图与接收端 Y 约定")
    rules = {}
    for name, item in named.items():
        if type(item) in (int, float):
            item = dict(tolerance_degrees=item)
        if (type(name) is not str or not name.strip() or len(name) > 64 or type(item) is not dict
                or set(item) not in ({"tolerance_degrees"}, {"tolerance_degrees", "normal_y", "receiver_y"})
                or type(item["tolerance_degrees"]) not in (int, float)
                or not 0 <= item["tolerance_degrees"] <= 180
                or "normal_y" in item and any(type(item[k]) is not str or item[k] not in ("POS_Y", "NEG_Y")
                                               for k in ("normal_y", "receiver_y"))):
            _invalid("normal_maps", "角度须在 0 至 180 度，约定须成对指定 POS_Y 或 NEG_Y")
        rules[name] = dict(color_space="NORMAL", normal_tolerance_degrees=item["tolerance_degrees"],
                           normal_y=item.get("normal_y"), receiver_y=item.get("receiver_y"))
    return rules


def _level(r):
    if "level_range" in r:
        return dict(level_range=r["level_range"])
    return dict(level=r["level"])


def _angles(r):
    for kind in ("angle", "convention", "received"):
        if kind in r:
            peak = r[kind]
            yield dict(**_level(r), filter=r["filter"], kind=kind, lower=peak["lower_degrees"],
                       upper=peak["upper_degrees"], worst=peak["worst"], invalid=peak["invalid"],
                       status=peak["status"], length_certified=peak["length_certified"])


def _choice(item, size, levels, modes, depth, tolerance, index, minimum, rules, continuous_lod):
    if (type(item) is not dict or set(item)-{"maps", "triangles"} or
            type(item.get("maps")) is not dict or not 1 <= len(item["maps"]) <= 8):
        _invalid("candidates", "每个候选需要 maps，按名称提供 1 至 8 张同布局的成图")
    if rules.keys()-item["maps"].keys():
        _invalid("normal_maps", "所有候选都须包含指定的法线贴图")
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
        options = rules.get(name, dict(tolerance=tolerance))
        report = atlas_mipmaps(**source, levels=levels, filters=modes, sample_domain="CONTINUOUS",
                               triangles=triangles, local_depth=depth, limit=1, continuous_lod=continuous_lod, **options)()
        # 必须证明接收的文件就是该次方案产物，即使重编码只更改元数据也不能沿用旧回执。
        if report["file_changed"]:
            blockers.append(dict(map=name, reason="FILE_CHANGED"))
        if report["status"] != "PASS":
            blockers.append(dict(map=name, reason=report["status"]))
        rows = []
        for r in report["results"]:
            if name in rules:
                rows.extend(_angles(r))
                continue
            if r["missing_reference"]:
                low, high, point = None, None, r["weight_worst"]
            elif r.get("exact_color_peak"):
                low = high = r["max_error"]
                point = r["worst"]
            else:
                local = r["local"]
                low, high, point = local["lower"], local["upper"], local["worst"]
            rows.append(dict(**_level(r), filter=r["filter"], lower=low, upper=high, worst=point))
        peak = max(rows, key=lambda x: 256 if x["upper"] is None else x["upper"])
        evidence[name] = dict(status=report["status"], png_sha256=report["png_sha256"],
                              file_changed=report["file_changed"], limiting=peak)
        if continuous_lod:
            evidence[name]["intervals"] = rows
        if rules:
            evidence[name].update(unit="DEGREES" if name in rules else "RGB8",
                                  tolerance=options.get("normal_tolerance_degrees", tolerance))
            if name in rules:
                evidence[name].update(normal_y=options["normal_y"], receiver_y=options["receiver_y"],
                                      peaks={k: max((v for v in rows if v["kind"] == k), key=lambda v: v["upper"])
                                             for k in dict.fromkeys(v["kind"] for v in rows)})
    area = core/(w*h)
    if area < minimum:
        blockers.append(dict(reason="MIN_COVERAGE"))
    return identity, dict(index=index, core_pixels=core, member_pixels=counts, coverage=area,
                          margin_px=margin_px, eligible=not blockers, blockers=blockers, maps=evidence)


def select(candidates, size, levels, modes, depth, tolerance, minimum, normal_maps=None, continuous_lod=False):
    from ._atlas_lod import boundaries
    points = boundaries(levels, modes, "CONTINUOUS", continuous_lod)
    rules = _rules(normal_maps)
    rows = []
    baseline = None
    for index, item in enumerate(checked(candidates)):
        identity, row = _choice(item, size, levels, modes, depth, tolerance, index, minimum, rules,
                                continuous_lod)
        if baseline is not None and identity != baseline:
            _invalid("candidates", "候选之间的贴图名称、成员数量、岛映射或采样域不一致")
        baseline = identity
        rows.append(row)

    def score(row):
        # 合格的零预算贴图误差必为零。不同单位只比较相对于各自上限的比例。
        def cost(entry):
            upper = entry["limiting"]["upper"]
            return upper / entry["tolerance"] if rules and entry["tolerance"] else upper
        peak = max(cost(entry) for entry in row["maps"].values())
        return -row["core_pixels"], peak, row["index"]

    best = min((r for r in rows if r["eligible"]), key=score, default=None)
    return dict(status="SELECTED" if best else "NO_MATCH",
                **(dict(continuous_lod=True, breakpoints=points) if continuous_lod else {}),
                domain="TRIANGLES" if baseline[3] else "CORE_CELLS",
                min_coverage=minimum, local_depth=depth, candidates=rows,
                eligible_count=sum(r["eligible"] for r in rows),
                index=best["index"] if best else None, coverage=best["coverage"] if best else None,
                bake_args=dict(margin_px=best["margin_px"]) if best else None)
