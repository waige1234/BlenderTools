"""从实际交付像素和烘焙归属测量 MipMap 串色。纯 Python，不触发宿主求值。"""

from functools import lru_cache
from math import ceil, floor
from pathlib import Path

from ._atlas_measure import Measure, _LINEAR

from ._atlas_edges import _scan, _unpack
from ._core import check_time
from ._queries import _invalid


_MIXED = 255  # 0 为空白，1 至 254 为烘焙成员或岛
_DEFAULT = ("NEAREST", "BILINEAR")
_FILTERS = (*_DEFAULT, "TRILINEAR")


def _reduce(tags, width, height):
    """只缩减归属。纯色块的判断依据是归属相同，绝不依赖 RGB 恰好相同。"""
    w, h = max(1, width//2), max(1, height//2)
    next_tags = bytearray(w*h)
    dx, dy = int(width > 1), width if height > 1 else 0
    for y in range(h):
        line = 2*y*width
        for x in range(w):
            if not x % 8192:
                check_time()
            i = line+2*x
            tag = tags[i]
            next_tags[y*w+x] = tag if tag == tags[i+dx] == tags[i+dy] == tags[i+dx+dy] else _MIXED
    return next_tags, w, h


def _tile_reader(pixels, members, width, sx, sy, linear):
    """按需计算每块的 RGB 和及线性空间和，限制缓存块数。"""
    @lru_cache(maxsize=1024)
    def tile(tx, ty):
        colors = {}
        for y in range(ty*sy, (ty+1)*sy):
            check_time()
            start = y*width+tx*sx
            for pos in range(start, start+sx):
                if not pos % 16384:
                    check_time()
                member = members[pos]
                if member not in colors:
                    colors[member] = [0]*(7 if linear else 4)
                values = colors[member]
                j = pos*3
                values[0] += 1
                values[1] += pixels[j]
                values[2] += pixels[j+1]
                values[3] += pixels[j+2]
                if linear:
                    values[4] += _LINEAR[pixels[j]]
                    values[5] += _LINEAR[pixels[j+1]]
                    values[6] += _LINEAR[pixels[j+2]]
        return colors
    return tile


def _axis(coord, scale, count):
    # 使用整数分子，分母为 2*scale，坐标落在基础纹素中心，边界钳制。
    center, phase = divmod(coord, scale)
    offset = 2*phase+1-scale
    other = center + (1 if offset > 0 else -1)
    if not offset or not 0 <= other < count:
        return ((center, 2*scale),)
    return ((center, 2*scale-abs(offset)), (other, abs(offset)))


def _stencil(level, mode, width, height, buffers, linear):
    """各层的轴权重和为 4*sx*sy，每个 BOX 又含 sx*sy 个纹素，混合前统一分母。"""
    blend = level-floor(level)
    layers = []
    for lod in sorted({floor(level), ceil(level)}):
        sx, sy = min(2**lod, width), min(2**lod, height)
        tile = _tile_reader(buffers["pixels"], buffers["members"], width, sx, sy, linear)
        layers.append((tile, sx, sy))
    area = layers[-1][1]*layers[-1][2]

    def taps(x, y):
        for index, (tile, sx, sy) in enumerate(layers):
            if mode == "NEAREST":
                yield tile(x//sx, y//sy), 1
                return
            weight = (blend if index else 1-blend)*(area//(sx*sy))**2
            xs = _axis(x, sx, width//sx)
            for j, b in _axis(y, sy, height//sy):
                for i, a in xs:
                    yield tile(i, j), a*b*weight
    return taps


def _measure(tags, w, h, level, width, height, owners, buffers, core, filters, check):
    sx, sy = width//w, height//h
    rows, samplers = {}, {}
    for mode in filters:
        size = [max(1, n >> floor(level)) for n in (width, height)]
        row = rows[mode] = check.row(level, mode, *size, core)
        if mode == "TRILINEAR":
            row.update(upper_size=[w, h], blend=level-floor(level))
        taps = samplers[mode] = _stencil(level, mode, width, height, buffers, check.linear)
        for x, y in check.options["points"]:
            row["samples"].append(check.probe(row, taps(x, y), owners[y*width+x], x, y, sample_only=True))

    if level or check.interior:
        for ty in range(h):
            for tx in range(w):
                if not tx % 1024:
                    check_time()
                tag = tags[ty*w+tx]
                if not tag:
                    continue
                # 双线性与三线性的覆盖都在较粗层本块及周围八块内。
                if not check.interior and tag != _MIXED:
                    if filters == ("NEAREST",):
                        continue
                    lo, hi = max(0, tx-1), min(w, tx+2)
                    if all(tags.count(tag, j*w+lo, j*w+hi) == hi-lo
                           for j in range(max(0, ty-1), min(h, ty+2))):
                        continue
                for y in range(ty*sy, (ty+1)*sy):
                    check_time()
                    for x in range(tx*sx, (tx+1)*sx):
                        if not x % 2048:
                            check_time()
                        owner = owners[y*width+x]
                        if not owner:
                            continue
                        for mode, taps in samplers.items():
                            if mode == "NEAREST" and tag != _MIXED and not check.interior:
                                continue
                            check.probe(rows[mode], taps(x, y), owner, x, y)
    for row in rows.values():
        check.finish(row)
    return list(rows.values())


def _levels(levels, filters):
    if (type(filters) not in (list, tuple) or not 1 <= len(filters) <= len(_FILTERS)
            or any(type(k) is not str or k not in _FILTERS for k in filters) or len(set(filters)) != len(filters)):
        _invalid("filters", "传入不重复的 NEAREST、BILINEAR、TRILINEAR 名称列表")
    if (type(levels) not in (list, tuple) or not 1 <= len(levels) <= 23
            or any(type(k) not in (int, float) or not 0 <= k <= 22 for k in levels)
            or len(set(levels)) != len(levels)):
        _invalid("levels", "需要从 0 起的不重复层级列表，最多 23 项")
    if any(k != int(k) for k in levels) and tuple(filters) != ("TRILINEAR",):
        _invalid("levels", "小数层级需单独选择 TRILINEAR")


def _coverage(profile):
    profile = dict(profile) if type(profile) is dict else profile
    islands = type(profile) is dict and "islands" in profile
    base_profile = {k: v for k, v in profile.items() if k != "islands"} if islands else profile
    owners, width, height, margin = _unpack(base_profile, allow_zero=True)
    mapping = None
    if islands:
        from ._atlas_islands import decode_islands
        labels, mapping = decode_islands(profile, owners)
    else:
        labels = owners
    return owners, width, height, margin, labels, mapping


def _validate_size(width, height, levels):
    w, h = width, height
    for _ in range(ceil(max(levels))):
        if w == h == 1 or (w > 1 and w % 2) or (h > 1 and h % 2):
            _invalid("levels", "层级超出图像可精确减半范围")
        w, h = max(1, w//2), max(1, h//2)


def _options(levels, filters, color_space, compare_color_spaces, normal_reference,
             normal_tolerance_degrees, tolerance, limit):
    if type(tolerance) is not int or not 0 <= tolerance <= 255:
        _invalid("tolerance", "需要 0 至 255 的整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")
    _levels(levels, filters)
    if type(color_space) is not str or color_space not in ("RAW", "SRGB", "NORMAL"):
        _invalid("color_space", "需要 RAW、SRGB 或 NORMAL")
    if type(compare_color_spaces) is not bool or (compare_color_spaces and color_space == "NORMAL"):
        _invalid("compare_color_spaces", "仅 RAW 和 SRGB 支持比较两种过滤空间")
    if (type(normal_tolerance_degrees) not in (int, float) or not 0 <= normal_tolerance_degrees <= 180
            or color_space != "NORMAL" and normal_tolerance_degrees != 1.0):
        _invalid("normal_tolerance_degrees", "限 NORMAL，角度为 0 至 180 度")
    if (type(normal_reference) is not str or normal_reference not in ("ISOLATED", "SOURCE")
            or normal_reference == "SOURCE" and color_space != "NORMAL"):
        _invalid("normal_reference", "NORMAL 支持 ISOLATED 同归属过滤参考或 SOURCE 原始方向")
    return dict(color_space=color_space, compare_color_spaces=compare_color_spaces,
                normal_reference=normal_reference, normal_tolerance_degrees=normal_tolerance_degrees,
                tolerance=tolerance, limit=limit)


def atlas_mipmaps(*, path, profile, levels=(1, 2, 3), filters=_DEFAULT, tolerance=0, limit=10,
                  color_space="RAW", compare_color_spaces=False, normal_reference="ISOLATED",
                  normal_tolerance_degrees=1.0, points=(), normal_y=None, receiver_y=None,
                  sample_domain="CENTER", triangles=None, probes=(), local_depth=None,
                  continuous_lod=False):
    """离线复读 RGB8 图集，检查跨岛、跨对象和空白贡献。只读取指定 PNG。

    逐岛检查使用同一次烘焙的 data.atlas.island_profile。旧 edge_check.profile 或零边距
    atlas.profile 只区分对象。层级从 0 逐级减半，非单像素轴必须整除。小数层级如 2.5 只用
    filters=["TRILINEAR"]。按原始核心像素中心采样，边界钳制，BOX 平均后双线性并按小数混合。
    RAW 直接按码值过滤，SRGB 解码到线性空间过滤，compare_color_spaces=True 时比较两者。
    NORMAL 按 RGB 解包 XYZ，用度数判断方向。ISOLATED 检查串色，SOURCE 对照原始中心方向。
    NORMAL 可同时传入贴图 normal_y 与接收端 receiver_y（POS_Y 或 NEG_Y），逐点检查绿通道
    约定导致的方向差。与过滤角度分别统计，共用角度容限。不会推断约定或改写图像。
    CONTINUOUS 支持 RAW 和 NORMAL。按完整核心像素格检查连续位置，可另传按归属分组的像素空间
    triangles 检查实际三角形（仅双线性或三线性）。probes 是左下角起算的位置，像素中心为
    (i+0.5,j+0.5)。每个归属颜色恒定时给出连续最大误差，否则报告保守上界与点位实测。
    连续 NORMAL 只支持 ISOLATED，用 normal_tolerance_degrees 设限，默认细分深度 3。
    angle 是过滤夹角，Y 约定相反时另报 convention（仅翻 Y）与 received（翻 Y 后对隔离参考）。
    每项都有上下界与实测点。零向量或 RGB8 量化范围内方向不定为 FAIL，无法排除时为 RISK。
    非恒色连续检查可传 local_depth=0 至 6，按归属给出局部实测下界、可靠上界与最坏点。
    上界未达标且未观测到超限返回 RISK。limit 限制显示的归属数，不改变检查范围。
    continuous_lod=True 配 CONTINUOUS 和 TRILINEAR，按 levels 最小值至最大值的闭区间复核，
    在指定层级和中间整数层分段。probes 改用 [x,y,lod]，区间内默认细分 3 级。results 按
    level_range 列出，RAW 看 local，NORMAL 看 angle。最坏点含 level，界跨过预算为 RISK。
    此时传 triangles 可探测核心格中心以外的真实边界位置，探针必须命中唯一归属。
    CENTER 模式的 points 为左下原点的核心整数坐标列表。limit 限制风险样本和各级岛对。大图请增加 timeout。
    """
    if type(path) is not str or not path or "\x00" in path or not Path(path).is_absolute():
        _invalid("path", "请指定 RGB8 PNG 的绝对路径")
    options = _options(levels, filters, color_space, compare_color_spaces, normal_reference,
                       normal_tolerance_degrees, tolerance, limit)
    if normal_y is not None or receiver_y is not None:
        if color_space != "NORMAL" or any(type(v) is not str or v not in ("POS_Y", "NEG_Y")
                                          for v in (normal_y, receiver_y)):
            _invalid("normal_y", "仅 NORMAL 可同时传入 normal_y 与 receiver_y，均为 POS_Y 或 NEG_Y")
        options.update(normal_y=normal_y, receiver_y=receiver_y)
    owners, width, height, margin, labels, mapping = _coverage(profile)
    islands = mapping is not None
    _validate_size(width, height, levels)
    if type(sample_domain) is not str or sample_domain not in ("CENTER", "CONTINUOUS"):
        _invalid("sample_domain", "需要 CENTER 或 CONTINUOUS")
    from ._atlas_lod import boundaries
    selected = boundaries(levels, filters, sample_domain, continuous_lod)
    if local_depth is not None and (type(local_depth) is not int or not 0 <= local_depth <= 6
                                    or sample_domain != "CONTINUOUS"):
        _invalid("local_depth", "仅限连续模式的 0 至 6 级细分")
    if sample_domain == "CONTINUOUS":
        if color_space not in ("RAW", "NORMAL") or compare_color_spaces or type(points) not in (list, tuple) or points:
            _invalid("sample_domain", "连续复核仅接受 RAW 或 NORMAL 与 probes")
        normal = None
        if color_space == "NORMAL":
            if normal_reference != "ISOLATED" or tolerance:
                _invalid("normal_reference", "连续法线仅支持 ISOLATED，请用 normal_tolerance_degrees 设置角度")
            normal = (3 if local_depth is None else local_depth, normal_tolerance_degrees, limit,
                      normal_y, receiver_y)
        if triangles is not None and "NEAREST" in filters:
            _invalid("triangles", "三角形复核仅支持双线性和三线性")
        from ._atlas_continuous import prepare
        return prepare(path, owners, width, height, margin, labels, mapping, profile,
                       selected, tuple(filters), probes, triangles, tolerance, local_depth, limit, normal,
                       continuous_lod)
    if triangles is not None or type(probes) not in (list, tuple) or probes:
        _invalid("probes", "请先指定 CONTINUOUS")
    if (type(points) not in (list, tuple) or len(points) > 64 or len(points)*len(levels)*len(filters) > 256
            or any(type(p) not in (tuple, list) or len(p) != 2 or not all(type(v) is int for v in p)
                   or not (0 <= p[0] < width and 0 <= p[1] < height) or not owners[p[1]*width+p[0]]
                   for p in points)):
        _invalid("points", "最多 64 个核心像素坐标 [x,y]，按层级和过滤方式展开后不超过 256 项")
    options["points"] = tuple(map(tuple, points))
    selected, modes = sorted(levels), tuple(filters)
    file_id, core_id = profile["png_sha256"], profile["core_sha256"]

    def read():
        buffers = dict(labels=labels)
        base = _scan(Path(path), owners, width, height, margin, 0, 1, buffers=buffers)
        changed = core_id != base["core_sha256"]
        failed = changed or base["status"] == "FAIL"
        tags, w, h = buffers["members"], width, height
        core = len(owners)-owners.count(0)
        rows, items = [], []
        check = Measure(options, items, mapping, buffers["pixels"], width)
        reduced = 0
        for level in selected:
            while reduced < ceil(level):
                tags, w, h = _reduce(tags, w, h)
                reduced += 1
            rows.extend(_measure(tags, w, h, level, width, height, labels, buffers, core, modes, check))
        risks = sum(row["risk_pixels"] for row in rows)
        bad = sum(row["contaminated_pixels"] for row in rows)
        warning = risks or any(r["status"] == "RISK" for r in rows)
        failed = failed or any(r["status"] == "FAIL" for r in rows)
        report = dict(status="FAIL" if failed or bad else "RISK" if warning else "PASS", complete=True,
                      size=[width, height], margin_px=margin, tolerance=tolerance, core_pixels=core,
                      checked_pixels=core*len(rows), risk_pixels=risks, contaminated_pixels=bad,
                      file_changed=file_id != base["png_sha256"], core_changed=changed,
                      edge_errors=base["contaminated_pixels"], png_sha256=base["png_sha256"],
                      results=rows, items=items, truncated=check.num_items > len(items))
        if islands or color_space != "RAW" or compare_color_spaces or "TRILINEAR" in modes or options["points"]:
            report.update(color_space=color_space, ownership="ISLAND" if islands else "OBJECT")
        if color_space == "NORMAL":
            report.update(normal_reference=normal_reference, normal_tolerance_degrees=normal_tolerance_degrees)
        if normal_y is not None:
            report.update(normal_y=normal_y, receiver_y=receiver_y,
                          convention_error_pixels=sum(r["convention_error_pixels"] for r in rows))
        if compare_color_spaces:
            report["compare_color_spaces"] = True
        return report

    return read
