"""由指定 MipMap 的非零采样范围反推图集留白与扩边。"""

from math import ceil

from ._atlas_limits import MAX_PIXELS
from ._atlas_mipmaps import _coverage, _levels, _validate_size
from ._core import QueryError, check_time
from ._queries import _invalid


def _bound(size, level, mode):
    # 对齐的 BOX 逐级嵌套，小数层级的粗层覆盖细层全部非零贡献。
    scale = [min(n, 1 << ceil(level)) for n in size]
    # 一个粗纹素内，最左半块的最后一个中心仍取左邻块，最右半块对称。
    reach = [s-1 + (s//2 if mode != "NEAREST" and s < n else 0)
             for s, n in zip(scale, size)]
    p = max(reach)
    return dict(level=level, filter=mode, box_px=scale, reach_px=reach, margin_px=p, gap_px=2*p)


def _targets(labels, w, h, sx, sy, blend):
    """反向查每个 BOX 会被哪些核心中心采到。同一块不能同时归属于两座岛。"""
    dx, dy = (sx//2, sy//2) if blend else (0, 0)
    needed = bytearray(w*h)
    for y in range(0, h, sy):
        for x in range(0, w, sx):
            if not x % 1024:
                check_time()
            left, right = max(0, x-dx), min(w, x+sx+dx)
            tag = 0
            for j in range(max(0, y-dy), min(h, y+sy+dy)):
                if not j % 2048:
                    check_time()
                row = labels[j*w+left:j*w+right]
                if not tag:
                    tag = max(row)
                if tag and row.count(0)+row.count(tag) != len(row):
                    other = next(t for t in row if t and t != tag)
                    return None, dict(box_origin=[x, y], tags=[tag, other])
            if tag:
                strip = bytes([tag])*sx
                for j in range(y, y+sy):
                    if not j % 2048:
                        check_time()
                    i = j*w+x
                    needed[i:i+sx] = strip
    return needed, None


def _fixed(profile, size, coarsest, blend, radius):
    from ._atlas_margin import donors

    owners, w, h, current, labels, mapping = _coverage(profile)
    if [w, h] != size:
        _invalid("image_size", "尺寸与实际覆盖回执不符")
    if not 2 <= max(owners) <= 16 or set(owners)-{0} != set(range(1, max(owners)+1)):
        _invalid("profile", "需要完整的多对象覆盖")
    scope = "ISLAND" if mapping else "OBJECT"

    def identity(tag):
        if not mapping:
            return dict(member=tag-1)
        member, island = mapping[tag-1]
        return dict(member=member-1, island=island)

    result = dict(ownership=scope, current_margin_px=current, minimum_margin_px=None)
    if radius == 0:
        return dict(result, status="COVERED", minimum_margin_px=0)
    needed, conflict = _targets(labels, w, h, min(coarsest, w), min(coarsest, h), blend)
    if conflict:
        return dict(result, status="REPACK", reason="SHARED_FOOTPRINT",
                    box_origin=conflict["box_origin"], owners=list(map(identity, conflict["tags"])))

    # 在不触碰图边、不共享扩边像素的条件下找最大可用半径。大多数只需尝试一次。
    lo, hi = 0, min(radius, 64)
    bound = hi
    while True:
        try:
            seeds = donors(labels, w, h, bound, island_labels=bool(mapping))
        except QueryError as exc:
            if exc.code not in ("ATLAS_MARGIN_COLLISION", "ATLAS_MARGIN_BORDER"):
                raise
            hi = bound-1
        else:
            lo = bound
            if lo == hi:
                break
            del seeds
        bound = (lo+hi+1)//2

    # 供体采用与烘焙相同的八邻域顺序。最远的必需供体决定最小可行扩边。
    minimum = 0
    for i, tag in enumerate(needed):
        if not i % 8192:
            check_time()
        if not tag or labels[i] == tag:
            continue
        seed = seeds[i]
        if seed < 0 or labels[seed] != tag:
            return dict(result, status="REPACK", reason="UNREACHABLE", tested_margin_px=bound,
                        pixel=[i % w, i//w], owner=identity(tag))
        minimum = max(minimum, abs(seed % w-i % w), abs(seed//w-i//w))
    return dict(result, status="COVERED" if current >= minimum else "EXPAND", minimum_margin_px=minimum)


def atlas_spacing(*, image_size, levels, filters=("TRILINEAR",), profile=None, max_error=None,
                  sample_domain="CENTER", triangles=None, candidates=None, local_depth=3, min_coverage=0.,
                  normal_maps=None, continuous_lod=False):
    """无需宿主或贴图，按目标层级反推单块图集的保守像素间距。

    image_size=[宽, 高]。levels 为非负层级，小数层级用 TRILINEAR，默认零串色按较粗一级规划。
    在原始核心像素中心，按 BOX、边界钳制和八邻域扩边计算最坏相位。margin_px 是每侧扩边和
    块边留白，gap_px 是两座岛之间应有的空白像素数。feasible 仅核对预算及两颗核心的最小空间。
    可行时把 pack_args、bake_args 分别传给 plan_uv_pack、plan_bake_execution，还须做实际预检。
    可选 profile 为可信烘焙覆盖回执。fixed 按不移动的原覆盖计算所需扩边，COVERED 已足够，
    EXPAND 要加宽，REDUCE 表示当前扩边冲突但可缩小，REPACK 需重排或降低层级。基础回执仅区分对象，逐岛请传 island_profile。
    可选 max_error 为 RAW RGB8 单通道允许的绝对偏差上限（整数 0 至 255）。规划按最坏颜色差
    255 乘外来权重向上取整。sample_domain 默认为 CENTER，CONTINUOUS 保护整个核心像素格。
    两种模式均按所有目标层级中最严格的间距规划，超出 64 时不提供执行参数。
    传入 profile 可在固定布局上另求下限。CONTINUOUS 可补充 triangles（按归属分组的三角形，
    左下原点像素坐标），只用于固定布局复核。此时只用双线性或三线性。跨块与非 RAW 另查。
    可选 candidates 传 1 至 16 个实际复烤候选，每项含 maps 和可选 triangles。maps 为贴图名到
    {path, profile} 的字典，按同一来源、成员、顺序和约定制作。仅 CONTINUOUS 并指定 max_error。
    此模式只读所列 PNG。local_depth 控制非恒色细分。selection 仅从所有图都通过且核心占比
    不低于 min_coverage 的候选中选面积最大项，按从 0 开始的 index 取用原计划。无解返回 NO_MATCH。
    normal_maps 按 maps 名称单独设角度，如 {"NORMAL": 5} 或
    {"NORMAL": {"tolerance_degrees": 5, "normal_y": "POS_Y", "receiver_y": "POS_Y"}}。
    未指定的图按 RAW max_error 检查。顶层间距估计仍仅按 RAW；法线角度需要看 selection。
    同面积优先最大容限占用比例更低的候选。未通过或未能证明达标的图都阻止入选。
    continuous_lod=True 需要 CONTINUOUS 和 TRILINEAR，按 levels 范围覆盖所有中间层级。
    最坏相位与固定覆盖的权重按分段端点求界。成图选择在全部连续区间检查颜色和法线。
    像素归属无法代替 UV 轮廓核验或 PNG 复读。大图请增加 timeout。
    """
    if (type(image_size) not in (list, tuple) or len(image_size) != 2
            or any(type(n) is not int or not 1 <= n <= MAX_PIXELS for n in image_size)
            or image_size[0]*image_size[1] > MAX_PIXELS):
        _invalid("image_size", f"需要正整数 [宽, 高]，总像素不超过 {MAX_PIXELS}")
    _levels(levels, filters)
    _validate_size(*image_size, levels)
    if type(sample_domain) is not str or sample_domain not in ("CENTER", "CONTINUOUS"):
        _invalid("sample_domain", "需要 CENTER 或 CONTINUOUS")
    if max_error is not None and (type(max_error) is not int or not 0 <= max_error <= 255):
        _invalid("max_error", "需要 0 至 255 的整数")
    continuous = sample_domain == "CONTINUOUS"
    if triangles is not None and (profile is None or not continuous or "NEAREST" in filters):
        _invalid("triangles", "需要固定覆盖回执与连续双线性或三线性检查")
    if type(local_depth) is not int or not 0 <= local_depth <= 6:
        _invalid("local_depth", "候选复核的局部深度应为 0 至 6")
    if type(min_coverage) not in (int, float) or not 0 <= min_coverage <= 1:
        _invalid("min_coverage", "最小核心占比应在 0 至 1 之间")
    if candidates is not None:
        if (not continuous or max_error is None or profile is not None or triangles is not None
                or type(candidates) not in (list, tuple) or not 1 <= len(candidates) <= 16):
            _invalid("candidates", "请用 CONTINUOUS 和 max_error，按候选分别传入贴图和三角形")
    elif normal_maps is not None:
        _invalid("normal_maps", "法线角度选优需要提供实际烘焙候选 candidates")
    elif min_coverage or local_depth != 3:
        _invalid("candidates", "仅候选复核接受面积门槛与细分设置")
    adaptive = continuous or max_error is not None
    budget = max_error or 0
    from ._atlas_lod import boundaries
    requested = sorted(levels)
    selected = boundaries(requested, filters, sample_domain, continuous_lod)
    size, modes = list(image_size), tuple(filters)

    def read():
        rows = [_bound(size, level, mode) for level in selected for mode in modes]
        if adaptive:
            from ._atlas_envelope import bound
            for row in rows:
                row["center_strict_px"] = row["margin_px"]
                row["center_reach_px"] = row.pop("reach_px")
                row.update(bound(size, row["level"], row["filter"], budget, continuous))
                p = row["margin_px"]
                row.update(gap_px=None if p is None else 2*p)
        p = None if any(r["margin_px"] is None for r in rows) else max(r["margin_px"] for r in rows)
        blockers = []
        if p is None or p > 64:
            blockers.append("MARGIN_LIMIT")
        if p is not None and (min(size) < 2*p+1 or max(size) < 4*p+2):
            blockers.append("INSUFFICIENT_SPACE")
        data = dict(image_size=size, margin_px=p, gap_px=None if p is None else 2*p,
                    margin_uv=None if p is None else [p/n for n in size],
                    gap_uv=None if p is None else [2*p/n for n in size],
                    feasible=not blockers, blockers=blockers, results=rows,
                    pack_args=None if blockers else dict(image_size=size.copy(), margin_px=p),
                    bake_args=None if blockers else dict(margin_px=p))
        if adaptive:
            data.update(max_error=budget, sample_domain=sample_domain, color_space="RAW")
            if continuous_lod:
                data.update(continuous_lod=True, breakpoints=selected)
            if candidates is not None:
                from ._atlas_selection import select
                data["selection"] = select(candidates, size, requested, modes, local_depth, budget, min_coverage,
                                           normal_maps, continuous_lod)
            if profile is not None:
                from ._atlas_continuous import fixed
                data["fixed"] = fixed(_coverage(profile), size, rows, continuous, budget, triangles)
        elif profile is not None:
            data["fixed"] = _fixed(profile, size, 1 << ceil(max(selected)), modes != ("NEAREST",), p)
        return data

    return read
