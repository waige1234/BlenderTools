"""屏幕像素内先消去自遮挡，再联合裁剪两张独立遮罩。"""

from fractions import Fraction
from math import ceil, floor, fsum

from . import _atlas_area as area
from ._atlas_cutouts import _sample
from ._atlas_layers import _triangle, _separate, bounds
from ._atlas_perspective import Projection
from ._atlas_surface_coverage import Surface, _inside, _PIXEL, _quad, _split


def _depth(target):
    a, gx, gy = target
    return gx[2], gy[2], a[2]-a[0]*gx[2]-a[1]*gy[2]


def prepare(faces, polygons, image_size, anisotropy):
    if len(faces) > 20:
        return
    triangles, points, groups = [], [], {}
    for i, ((index, _, target, cut), poly) in enumerate(zip(faces, polygons)):
        if index < 0:
            if index == -1 or not cut:
                return
            groups.setdefault(cut, []).append(i)
            continue
        if cut or len(poly) != 3 or isinstance(target[0][0], Fraction):
            return
        edges = _triangle(poly)
        if not edges:
            return
        points.extend(poly)
        triangles.append((edges, bounds(poly), target, _depth(target), poly))
    if not 1 <= len(triangles) <= 16 or len(groups) > 2:
        return
    masks = []
    for cut, indices in groups.items():
        if (not cut.trace or cut.filter != "BASE" or not cut.linear or cut.mode != "REPEAT"
                or (not cut.blend and cut.opacity <= cut.threshold)):
            return
        panel = _quad(indices, polygons, faces, 9)
        if not panel or panel[3] >= min(p[2] for p in points):
            return
        masks.append((panel[1], Projection([], cut, *faces[indices[0]][1])))
    for _, projection in masks:
        projection.bands = _bands(projection.cut)
        projection.knots = _knots(projection.cut)
    masks.sort(key=lambda p: (p[1].cut.blend, p[1].cut.w*p[1].cut.h))
    # 每个遮挡体是三条边与一个更近深度半平面的交集。共面重合时归属不明确。
    occluders = []
    for edges, box, target, plane, poly in triangles:
        cuts = []
        for other, rect, _, depth, shape in triangles:
            if other is edges or _separate(other, poly) or _separate(edges, shape):
                continue
            diff = tuple(a-b for a, b in zip(plane, depth))
            if max(map(abs, diff)) < 1e-12:
                return
            cuts.append((rect, [*other, diff]))
        occluders.append(cuts)
    obj = ([p[:2] for p in points], None)
    result = Stack(obj, triangles[0][2], [], masks[0][1] if masks else None, image_size, anisotropy)
    result.triangles, result.occluders, result.masks = triangles, occluders, masks
    result.stats.update(strip_regions=0, triangles=len(triangles), textures=len(masks), self_pixels=0, joint_pixels=0,
                        hidden_area=0., blend_textures=sum(p.cut.blend for _, p in masks))
    return result


def _bands(cut):
    # 同一行或列的所有纹素都相等时，透射边界在屏幕中仍是直线。
    if cut.blend or cut.w*cut.h > 65536:
        return
    data, w, h = cut.alpha, cut.w, cut.h
    if all(value == data[i//w*w] for i, value in enumerate(data)):
        return 1, data[::w]
    if all(value == data[i % w] for i, value in enumerate(data)):
        return 0, data[:w]


def _strips(proj, fp, overlap, x, y, stats):
    axis, values = proj.bands
    limit = proj.cut.threshold/proj.cut.opacity
    coords = [p[axis] for p in fp[0]]
    lo, hi = floor(min(coords)), ceil(max(coords))
    stats["cells"] += hi-lo
    stats["strip_regions"] += 1
    # 求纹素空间内连续的透光区间，合并接缝相邻的区间，避免两次三角化。
    spans = []
    for i in range(lo, hi):
        a, b = values[i % len(values)], values[(i+1) % len(values)]
        if min(a, b) > limit:
            continue
        left = i if a <= limit else i+(limit-a)/(b-a)
        right = i+1 if b <= limit else i+(limit-a)/(b-a)
        if spans and spans[-1][1] == left:
            spans[-1][1] = right
        else:
            spans.append([left, right])
    ax, ay, offset = (proj.vx, proj.vy, proj.cut.h*proj.a[10]) if axis else (
        proj.ux, proj.uy, proj.cut.w*proj.a[9])
    dx, dy = x-proj.a[0], y-proj.a[1]
    origin = offset+ax*dx+ay*dy
    q = proj.a[3]+proj.qx*dx+proj.qy*dy
    for start, stop in spans:
        poly = overlap
        if start > lo:
            p = start+.5
            poly = area._clip(poly, p*proj.qx-ax, p*proj.qy-ay, p*q-origin)
        if stop < hi:
            p = stop+.5
            poly = area._clip(poly, ax-p*proj.qx, ay-p*proj.qy, origin-p*q)
        if len(poly) >= 3:
            yield poly


def _touch(box, x, y):
    a, b, c, d = box
    return x < b and y < d and x+1 > a and y+1 > c


def _partition(poly, edges, x, y, outside):
    # 输出互斥的外部多边形。整片在某边外时，无需切割其他边。
    for a, b, c in edges:
        d = a*x+b*y+c
        if d+max(a, 0)+max(b, 0) <= 0:
            outside.append(poly)
            return []
    for a, b, c in edges:
        d = a*x+b*y+c
        if d+min(a, 0)+min(b, 0) >= 0:
            continue
        part = area._clip(poly, a, b, d)
        if len(part) >= 3:
            outside.append(part)
        poly = area._clip(poly, -a, -b, -d)
        if len(poly) < 3:
            return []
    return poly


def _through(proj, x, y):
    a, cut = proj.a, proj.cut
    s, t = x-a[0], y-a[1]
    q = a[3]+s*proj.qx+t*proj.qy
    u = (a[9]+(s*proj.ux+t*proj.uy)/cut.w)/q
    v = (a[10]+(s*proj.vx+t*proj.vy)/cut.h)/q
    alpha = _sample(cut.alpha, cut.w, cut.h, u, v, "REPEAT", True)*cut.opacity
    return 1.-alpha if cut.blend else float(alpha <= cut.threshold)


def _size(polys):
    return fsum(w for p in polys for w, _ in area._triangles(p))


class Stack(Surface):
    multiple = True

    def _inside(self, x, y):
        nearest = float("inf")
        for edges, (l, r, b, t), target, (a, h, c), _ in self.triangles:
            if l <= x <= r and b <= y <= t and _inside(edges, x, y):
                z = a*x+h*y+c
                if z < nearest:
                    nearest, self.target = z, target
        return nearest < float("inf")

    def _visible(self, x, y):
        weight = 1.
        for edges, proj in self.masks:
            if _inside(edges, x, y):
                weight *= _through(proj, x, y)
        return weight

    def varies(self, x, y):
        # 粗网格恰好四次采到相同的透明度，也可能横跨细孔。
        for edges, proj in self.masks:
            cut = proj.cut
            if not cut.blend or not cut.opacity:
                continue
            if any(a*x+b*y+c+max(0., a)+max(0., b) <= 0 for a, b, c in edges):
                continue
            fp = proj.footprint(x, y)
            if not fp:
                return True
            xs, ys = zip(*fp[0])
            left, bottom = floor(min(xs)), floor(min(ys))
            base = cut.alpha[bottom % cut.h*cut.w+left % cut.w]
            for j in range(bottom, ceil(max(ys))+1):
                row = j % cut.h*cut.w
                for i in range(left, ceil(max(xs))+1):
                    if cut.alpha[row+i % cut.w] != base:
                        return True
        return False

    def _parts(self, x, y):
        pieces, original = [], []
        for (edges, box, target, _, _), occluders in zip(self.triangles, self.occluders):
            if not _touch(box, x, y):
                continue
            poly = _split(_PIXEL, edges, x, y)
            if not poly:
                continue
            original.append(poly)
            visible = [poly]
            for other, planes in occluders:
                if visible and _touch(other, x, y):
                    remaining = []
                    for region in visible:
                        _partition(region, planes, x, y, remaining)
                    visible = remaining
                    if len(visible) > 64:
                        return
            pieces.extend((region, target) for region in visible)
        geometry = min(1., _size(poly for poly, _ in pieces))
        if not geometry or len(pieces) > 64:
            return
        hidden = max(0., _size(original)-geometry)
        stats = dict(cells=0, mixed_cells=0, strip_regions=0)
        touched = partial = 0
        for edges, proj in self.masks:
            if not pieces or proj.cut.blend:
                break
            result = []
            inside = outside = False
            for region, target in pieces:
                other = []
                overlap = _partition(region, edges, x, y, other)
                result.extend((poly, target) for poly in other)
                outside |= bool(other)
                if not overlap:
                    continue
                inside = True
                fp = proj.footprint(x, y, overlap)
                if not fp:
                    return
                if proj.bands:
                    result.extend((p, target) for p in _strips(proj, fp, overlap, x, y, stats))
                    if len(result) > 256 or stats["cells"] > 2048:
                        return
                    continue
                corners, u, v, inverse = fp
                for _, (s, t, a, b, c, d) in area._footprint(proj.cut, corners, stats, u, v, inverse):
                    result.append(([(s, t), (s+a, t+b), (s+c, t+d)], target))
                    if len(result) > 256:
                        return
                if stats["cells"] > 2048:
                    return
            pieces = result
            touched += inside
            partial |= inside and outside
        # 连续透明层保留分区，三点求积乘积，不将各遮罩的平均值相乘。
        regions = [(p, (), target) for p, target in pieces]
        for edges, proj in self.masks:
            if not proj.cut.blend:
                continue
            next_regions = []
            inside = outside = False
            for poly, layers, target in regions:
                other = []
                overlap = _partition(poly, edges, x, y, other)
                next_regions.extend((p, layers, target) for p in other)
                outside |= bool(other)
                if overlap:
                    inside = True
                    fp = proj.footprint(x, y, overlap)
                    if not fp:
                        return
                    for part in _cells(fp, stats, proj.knots):
                        next_regions.append((part, (*layers, proj), target))
                        if len(next_regions) > 256:
                            return
            if len(next_regions) > 256 or stats["cells"] > 2048:
                return
            regions = next_regions
            touched += inside
            partial |= inside and outside
        tris, owners = [], []
        for poly, layers, target in regions:
            for weight, tri in area._triangles(poly):
                if layers:
                    weight *= _mean(x, y, tri, layers)
                if weight > 1e-15:
                    tris.append((weight, tri))
                    owners.append(target)
        stats.update(self_pixels=int(hidden > 1e-9), hidden_area=hidden,
                     joint_pixels=int(touched == 2), mask_edges=int(partial))
        return geometry, tris, (stats, owners)

    def _integrate(self, tris, footprint, stats):
        values, self.owners = footprint
        for key, value in values.items():
            stats[key] += value


def _knots(cut):
    """只省略两个相邻区间在整行或整列都恒定的分割线。"""
    if not cut.blend or cut.w*cut.h > 65536:
        return None
    w, h, a = cut.w, cut.h, cut.alpha
    cols, rows = [False]*w, [False]*h
    for y in range(h):
        for x in range(w):
            i = y*w+x
            if a[i] != a[y*w+(x+1) % w]:
                cols[x] = cols[(x+1) % w] = True
            if a[i] != a[(i+w) % (w*h)]:
                rows[y] = rows[(y+1) % h] = True
    return cols, rows


def _intervals(lo, hi, knots):
    start = floor(lo)
    stop = ceil(hi)
    for i in range(start+1, stop):
        if knots is None or knots[i % len(knots)]:
            yield start, i
            start = i
    if stop > start:
        yield start, stop


def _cells(fp, stats, knots):
    corners, u, v, inverse = fp
    xs, ys = zip(*corners)
    kx, ky = knots or (None, None)
    left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    rows = list(_intervals(bottom, top, ky))
    for i, end in _intervals(left, right, kx):
        stripe = area._clip(corners, -1, 0, i) if i > left else corners
        if end < right:
            stripe = area._clip(stripe, 1, 0, -end)
        for j, stop in rows:
            stats["cells"] += 1
            poly = area._clip(stripe, 0, -1, j) if j > bottom else stripe
            if stop < top:
                poly = area._clip(poly, 0, 1, -stop)
            if len(poly) >= 3:
                yield [inverse(x-u, y-v) for x, y in poly]


def _mean(x, y, tri, layers):
    s, t, a, b, c, d = tri
    result = 0.
    for u, v in ((1/6, 1/6), (2/3, 1/6), (1/6, 2/3)):
        w = 1.
        for proj in layers:
            w *= _through(proj, x+s+a*u+c*v, y+t+b*u+d*v)
        result += w
    return result/3
