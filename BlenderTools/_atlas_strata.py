"""周期细缝的分层取样。投影和着色共用子点，复核分支不参与选点。"""

from bisect import bisect_left
from heapq import merge
from itertools import groupby
from math import floor, fsum

from ._atlas_joint_coverage import JointCoverage, _Risk, _VISITS
from ._atlas_projection import spans
from ._core import QueryError, checked


# 每组覆盖 4×4 分区，在每条轴上各占 16 个不同的等宽分区。四组合起来
# 各占满 64 个轴向分区。比较多个方向的投影均匀性后固定排列，便于重放。
_X = (9, 21, 45, 61, 1, 29, 37, 49, 13, 17, 33, 57, 5, 25, 41, 53,
      7, 23, 47, 51, 15, 27, 43, 59, 3, 31, 39, 55, 11, 19, 35, 63,
      12, 28, 32, 52, 4, 20, 40, 60, 8, 16, 44, 56, 0, 24, 36, 48,
      6, 26, 42, 62, 14, 22, 38, 58, 2, 30, 34, 54, 10, 18, 46, 50)
_Y = (13, 5, 1, 9, 25, 17, 21, 29, 33, 45, 41, 37, 57, 53, 61, 49,
      11, 3, 7, 15, 19, 31, 27, 23, 35, 43, 39, 47, 51, 59, 55, 63,
      0, 4, 12, 8, 20, 24, 28, 16, 40, 44, 36, 32, 48, 52, 56, 60,
      6, 10, 14, 2, 18, 30, 22, 26, 42, 38, 34, 46, 62, 50, 58, 54)


def _points(phase, count):
    # 预算只够部分批次时，按该前缀的轴向秩重新居中，减小反射后的相位偏差。
    xs, ys = sorted(_X[:count]), sorted(_Y[:count])
    for u, v in zip(_X[:count], _Y[:count]):
        i, j = xs.index(u), ys.index(v)
        if phase & 1:
            i, j = j, i
        if phase & 2:
            i = count-1-i
        if phase & 4:
            j = count-1-j
        yield i, j, (i+.5)/count, (j+.5)/count


_PATTERNS = {n: tuple(tuple(_points(k, n)) for k in range(8)) for n in (16, 32, 48, 64)}


def _pattern(x, y, count):
    key = (x*73856093 ^ y*19349663)*2654435761
    return _PATTERNS[count][(key >> 21) & 7]


def allocate(priority, budget):
    """先逐像素给 16 点，余量按相同优先级逐轮增加。"""
    count = min(len(priority)*4, budget//16)
    if not count:
        return {}
    rounds, extra = divmod(count, len(priority))
    return {p: 16*(rounds+(i < extra)) for i, p in enumerate(priority) if rounds or i < extra}


def crosses(cut, planes, x, y):
    """用整个屏幕像素的 UV 外包框检查基础层裁切阈值两侧是否均有纹素。"""
    if cut.filter != "BASE" or cut.mode != "REPEAT" or not cut.linear or cut.opacity <= cut.threshold:
        return False
    a, gx, gy = planes
    us, vs = [], []
    for dx in (0, 1):
        for dy in (0, 1):
            s, t = x+dx-a[0], y+dy-a[1]
            q = a[3]+s*gx[3]+t*gy[3]
            if q <= 0:
                return True
            us.append(float((a[9]+s*gx[9]+t*gy[9])/q)*cut.w-.5)
            vs.append(float((a[10]+s*gx[10]+t*gy[10])/q)*cut.h-.5)
    x0, x1 = floor(min(us)), floor(max(us))+1
    y0, y1 = floor(min(vs)), floor(max(vs))+1
    if (x1-x0+1)*(y1-y0+1) > 64:
        return True
    low = high = False
    for j in range(y0, y1+1):
        row = j % cut.h*cut.w
        for i in range(x0, x1+1):
            if cut.alpha[row+i % cut.w]*cut.opacity > cut.threshold:
                high = True
            else:
                low = True
            if low and high:
                return True
    return False


def _sweep(poly, order, size, columns, n):
    # 只保存当前像素行内的半开区间。分区点均在 n×n 格心上。
    scaled = [(x*n, y*n) for x, y, *_ in poly]
    for y, strips in groupby(checked(spans(scaled, size)), lambda t: t[0]//n):
        if y not in columns:
            continue
        sections = {j % n: (a, b) for j, a, b in strips}
        yield y, order, sections


def _groups(entries, cols, n, faces, y):
    full, boundary = {}, {}
    stored = 0
    for _, order, parts in checked(entries):
        left, right = zip(*parts.values())
        begin, end = min(left)//n, (max(right)-1)//n+1
        inner, outer = (max(left)+n-1)//n, min(right)//n
        for i in checked(range(bisect_left(cols, begin), bisect_left(cols, end))):
            x = cols[i]
            if len(parts) == n and inner <= x < outer:
                stored += 1
                active = full.setdefault(x, {})
                active[order] = faces[order]
            else:
                pattern = _pattern(x, y, n)
                for k in range(n):
                    u, v = pattern[k][:2]
                    a, b = parts.get(v, (0, 0))
                    if a <= x*n+u < b:
                        stored += 1
                        active = boundary.setdefault(x, {}).setdefault(k, {})
                        active[order] = faces[order]
            if stored > 1048576:
                raise QueryError("LIMIT_EXCEEDED", "分层补采当前扫描行过大")
    return full, boundary


def sample(base, polygons, size, plans, image_size, anisotropy, composite, area=None):
    rows = {}
    scan = JointCoverage(size, 8)
    risk = _Risk(composite, None) if composite else None
    last = max(image_size).bit_length()-1
    if area:
        level = None if hasattr(area, "edges") else scan._level(area.target, image_size, anisotropy, last)
        for (x, y), count in checked(plans.items()):
            if area.contains(x, y):
                rows[x, y] = area.measure(x, y, count, risk, level)
        plans = {p: n for p, n in plans.items() if p not in rows}
        if not plans:
            return rows, dict(tap_count=0, raster_visits=0)
    groups = {}
    for (x, y), n in sorted(plans.items()):
        groups.setdefault(n, {}).setdefault(y, []).append(x)
    scan.shared_mask = base.shared_mask
    for count, columns in groups.items():
        field = tuple(v*count for v in size)
        streams = [_sweep(poly, i, field, columns, count) for i, poly in checked(enumerate(polygons))]
        for y, entries in groupby(merge(*streams), key=lambda row: row[0]):
            cols = columns[y]
            full, boundary = _groups(entries, cols, count, base.faces, y)
            for x in checked(cols):
                inside = full.get(x, {})
                clipped = boundary.get(x, {})
                scan.sample_count = count
                readings = [] if risk else None
                weights = []
                for k, (_, _, dx, dy) in enumerate(_pattern(x, y, count)):
                    active = inside | clipped[k] if k in clipped else inside
                    scan.visits += len(active)
                    if scan.visits > _VISITS:
                        raise QueryError("LIMIT_EXCEEDED", "分层补采超过片元访问预算")
                    weight = scan._shade(active, x+dx, y+dy, readings, image_size, anisotropy, last)
                    if weight is not None:
                        weights.append(weight)
                if weights:
                    value = fsum(weights)/count
                    data = risk.measure(x, y, readings) if risk and value else None
                    rows[x, y] = (len(weights)/count, value, data)
    return rows, dict(tap_count=scan.taps, raster_visits=scan.visits)
