"""从实际交付像素和烘焙归属测量 MipMap 串色。纯 Python，不触发宿主求值。"""

from functools import lru_cache
from pathlib import Path

from ._atlas_edges import _scan, _unpack
from ._core import check_time
from ._queries import _invalid


_MIXED = 255  # 0 为空白，1 至 16 为烘焙成员
_FILTERS = ("NEAREST", "BILINEAR")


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


def _tile_reader(pixels, members, width, sx, sy):
    """仅对可能跨归属的邻域求 RGB 和，缓存大小不随图集面积增长。"""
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
                    colors[member] = [0, 0, 0, 0]
                values = colors[member]
                j = pos*3
                values[0] += 1
                values[1] += pixels[j]
                values[2] += pixels[j+1]
                values[3] += pixels[j+2]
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


def _probe(row, taps, owner, x, y, tolerance, items, limit):
    """将实际采样与剔除其他归属后重新归一化的同一采样比较，保留自身纹理变化。"""
    counts = own = blank = 0
    rgb, own_rgb = [0, 0, 0], [0, 0, 0]
    foreign = set()
    for colors, weight in taps:
        for member, values in colors.items():
            size = weight*values[0]
            counts += size
            if member == owner:
                own += size
            elif not member:
                blank += size
            else:
                foreign.add(member-1)
            for j in range(3):
                v = weight*values[j+1]
                rgb[j] += v
                if member == owner:
                    own_rgb[j] += v
    if counts == own:
        return

    # 最近块始终包含当前基础像素，own 严格为正。只在最终取值时四舍五入。
    actual = [(v+counts//2)//counts for v in rgb]
    expected = [(v+own//2)//own for v in own_rgb]
    error = max(abs(a-b) for a, b in zip(actual, expected))
    cross = counts-own-blank
    row["risk_pixels"] += 1
    row["foreign_pixels"] += int(cross > 0)
    row["background_pixels"] += int(blank > 0)
    row["contaminated_pixels"] += int(error > tolerance)
    row["max_foreign_weight"] = max(row["max_foreign_weight"], cross/counts)
    row["max_background_weight"] = max(row["max_background_weight"], blank/counts)
    worst = row["worst"] is None or error > row["max_error"]
    if worst or len(items) < limit:
        sample = dict(level=row["level"], filter=row["filter"], pixel=[x, y], member=owner-1,
                      foreign_members=sorted(foreign), foreign_weight=cross/counts,
                      background_weight=blank/counts, actual=actual, owner_only=expected, max_error=error)
        if worst:
            row.update(worst=sample, max_error=error)
        if len(items) < limit:
            items.append(sample)


def _measure(tags, w, h, level, sx, sy, owners, buffers, core, filters, tolerance, items, limit):
    rows = {mode: dict(level=level, filter=mode, size=[w, h], checked_pixels=core,
                       risk_pixels=0, foreign_pixels=0, background_pixels=0,
                       contaminated_pixels=0, max_foreign_weight=0.0, max_background_weight=0.0,
                       max_error=0, worst=None) for mode in filters}
    if level:
        width = w*sx
        tile = _tile_reader(buffers["pixels"], buffers["members"], width, sx, sy)
        linear, nearest = rows.get("BILINEAR"), rows.get("NEAREST")
        for ty in range(h):
            for tx in range(w):
                if not tx % 1024:
                    check_time()
                k = ty*w+tx
                tag = tags[k]
                if not tag:
                    continue
                # 纯归属块的最近采样必然安全，双线性还需要检查周围八块。
                if tag != _MIXED:
                    if linear is None:
                        continue
                    lo, hi = max(0, tx-1), min(w, tx+2)
                    if all(tags.count(tag, j*w+lo, j*w+hi) == hi-lo
                           for j in range(max(0, ty-1), min(h, ty+2))):
                        continue
                for y in range(ty*sy, (ty+1)*sy):
                    ys = _axis(y, sy, h)
                    check_time()
                    for x in range(tx*sx, (tx+1)*sx):
                        if not x % 2048:
                            check_time()
                        owner = owners[y*width+x]
                        if not owner:
                            continue
                        if nearest and tag == _MIXED:
                            _probe(nearest, ((tile(tx, ty), 1),), owner, x, y, tolerance, items, limit)
                        if linear:
                            xs = _axis(x, sx, w)
                            if tag == _MIXED or any(tags[j*w+i] != owner for j, _ in ys for i, _ in xs):
                                taps = ((tile(i, j), a*b) for j, b in ys for i, a in xs)
                                _probe(linear, taps, owner, x, y, tolerance, items, limit)
    for row in rows.values():
        row["status"] = "FAIL" if row["contaminated_pixels"] else "RISK" if row["risk_pixels"] else "PASS"
    return list(rows.values())


def atlas_mipmaps(*, path, profile, levels=(1, 2, 3), filters=_FILTERS, tolerance=0, limit=10):
    """离线测量已烘焙 RGB8 图集缩小时的跨对象串色与空白渗入。仅读取指定 PNG。

    profile 取自同次 bake 的 data.atlas.edge_check.profile，零边距用 data.atlas.profile。
    levels 从 0 开始，每级沿宽高分别减半，降至 1 后保持。中途遇到大于 1 的奇数轴则拒绝再减半。
    按原始核心像素中心核对 BOX 缩小后钳制边界的 NEAREST 或 BILINEAR 采样，使用 RGB8 码值。
    超过逐通道整数 tolerance 或原图检查失败为 FAIL，仅有跨归属权重为 RISK。limit 限制风险样本，
    各级另列最差样本。大图请显式增加 timeout。不能代替引擎的颜色管理、压缩或连续 UV 过滤验证。
    """
    if type(path) is not str or not path or "\x00" in path or not Path(path).is_absolute():
        _invalid("path", "请指定 RGB8 PNG 的绝对路径")
    if type(tolerance) is not int or not 0 <= tolerance <= 255:
        _invalid("tolerance", "需要 0 至 255 的整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")
    if (type(filters) not in (list, tuple) or not 1 <= len(filters) <= 2
            or any(type(k) is not str or k not in _FILTERS for k in filters) or len(set(filters)) != len(filters)):
        _invalid("filters", "传入不重复的 NEAREST、BILINEAR 名称列表")
    if (type(levels) not in (list, tuple) or not 1 <= len(levels) <= 23
            or any(type(k) is not int or not 0 <= k <= 22 for k in levels) or len(set(levels)) != len(levels)):
        _invalid("levels", "需要从 0 起的不重复整数层级列表")
    owners, width, height, margin = _unpack(profile, allow_zero=True)
    w, h = width, height
    for _ in range(max(levels)):
        if w == h == 1 or (w > 1 and w % 2) or (h > 1 and h % 2):
            _invalid("levels", "层级超出图像可精确减半范围")
        w, h = max(1, w//2), max(1, h//2)
    selected, modes = sorted(levels), tuple(filters)
    file_id, core_id = profile["png_sha256"], profile["core_sha256"]

    def read():
        buffers = {}
        base = _scan(Path(path), owners, width, height, margin, 0, 1, buffers=buffers)
        changed = core_id != base["core_sha256"]
        failed = changed or base["status"] == "FAIL"
        tags, w, h = buffers["members"], width, height
        core = len(owners)-owners.count(0)
        rows, items = [], []
        for level in range(selected[-1]+1):
            if level:
                tags, w, h = _reduce(tags, w, h)
            if level in selected:
                rows.extend(_measure(tags, w, h, level, width//w, height//h, owners, buffers,
                                     core, modes, tolerance, items, limit))
        risks = sum(row["risk_pixels"] for row in rows)
        bad = sum(row["contaminated_pixels"] for row in rows)
        return dict(status="FAIL" if failed or bad else "RISK" if risks else "PASS", complete=True,
                    size=[width, height], margin_px=margin, tolerance=tolerance, core_pixels=core,
                    checked_pixels=core*len(rows), risk_pixels=risks, contaminated_pixels=bad,
                    file_changed=file_id != base["png_sha256"], core_changed=changed,
                    edge_errors=base["contaminated_pixels"], png_sha256=base["png_sha256"],
                    results=rows, items=items, truncated=risks > len(items))
    return read
