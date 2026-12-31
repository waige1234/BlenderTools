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


def atlas_spacing(*, image_size, levels, filters=("TRILINEAR",), profile=None):
    """无需宿主或贴图，按目标层级反推单块图集的保守像素间距。

    image_size=[宽, 高]。levels 为非负层级，允许小数的 TRILINEAR 取较粗一级。
    在原始核心像素中心，按 BOX、边界钳制和八邻域扩边计算最坏相位。margin_px 是每侧扩边和
    块边留白，gap_px 是两座岛之间应有的空白像素数。feasible 仅核对预算及两颗核心的最小空间。
    可行时把 pack_args、bake_args 分别传给 plan_uv_pack、plan_bake_execution，还须做实际预检。
    可选 profile 为可信烘焙覆盖回执。fixed 按不移动的原覆盖计算所需扩边，COVERED 已足够，
    EXPAND 要加宽，REPACK 需重排或降低层级。基础回执仅区分对象，逐岛请传 island_profile。
    像素归属无法代替 UV 轮廓核验或 PNG 复读。大图请增加 timeout。
    """
    if (type(image_size) not in (list, tuple) or len(image_size) != 2
            or any(type(n) is not int or not 1 <= n <= MAX_PIXELS for n in image_size)
            or image_size[0]*image_size[1] > MAX_PIXELS):
        _invalid("image_size", f"需要正整数 [宽, 高]，总像素不超过 {MAX_PIXELS}")
    _levels(levels, filters)
    _validate_size(*image_size, levels)
    size, selected, modes = list(image_size), sorted(levels), tuple(filters)

    def read():
        rows = [_bound(size, level, mode) for level in selected for mode in modes]
        p = max(row["margin_px"] for row in rows)
        blockers = []
        if p > 64:
            blockers.append("MARGIN_LIMIT")
        if min(size) < 2*p+1 or max(size) < 4*p+2:
            blockers.append("INSUFFICIENT_SPACE")
        data = dict(image_size=size, margin_px=p, gap_px=2*p,
                    margin_uv=[p/n for n in size], gap_uv=[2*p/n for n in size],
                    feasible=not blockers, blockers=blockers, results=rows,
                    pack_args=None if blockers else dict(image_size=size.copy(), margin_px=p),
                    bake_args=None if blockers else dict(margin_px=p))
        if profile is not None:
            data["fixed"] = _fixed(profile, size, 1 << ceil(max(selected)), modes != ("NEAREST",), p)
        return data

    return read
