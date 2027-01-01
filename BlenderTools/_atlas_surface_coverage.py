"""目标与前景分别投影。在屏幕中裁轮廓，仅对相交部分积分遮罩。"""

from fractions import Fraction
from math import ceil, floor, fsum, isfinite, sqrt

from . import _atlas_area as area
from ._atlas_cutouts import _sample
from ._atlas_joint_coverage import _Risk
from ._atlas_perspective import _edges, Projection
from ._atlas_projection import _axes, _lod, interpolate
from ._core import QueryError, checked


_PIXEL = [(0., 0.), (1., 0.), (1., 1.), (0., 1.)]


def _quad(indices, polygons, faces, uv):
    if len(indices) != 2 or any(len(polygons[i]) != 3 for i in indices):
        return
    first, second = ({tuple(p[:2]) for p in polygons[i]} for i in indices)
    points = first | second
    if len(points) != 4 or len(first & second) != 2:
        return
    shape = _edges(points)
    if not shape:
        return
    ring, equations = shape
    if first & second not in ({ring[0], ring[2]}, {ring[1], ring[3]}):
        return
    left, right = indices
    _, (a, gx, gy), _, cut = faces[left]
    _, (b, hx, hy), _, other = faces[right]
    if cut is not other or isinstance(a[0], Fraction) or isinstance(b[0], Fraction):
        return
    depths = []
    for x, y in ring:
        for k in (2, 3, uv, uv+1):
            p = a[k]+gx[k]*(x-a[0])+gy[k]*(y-a[1])
            r = b[k]+hx[k]*(x-b[0])+hy[k]*(y-b[1])
            if not isfinite(p+r) or abs(p-r) > 1e-6*max(abs(a[3]), abs(b[3])):
                return
            if k == 3 and min(p, r) <= 0:
                return
            if k == 2:
                depths.extend((p, r))
    edges = [(u, v, w-min(0., u)-min(0., v)) for u, v, w in equations]
    return ring, edges, min(depths), max(depths)


def prepare(faces, polygons, image_size, anisotropy):
    if len(faces) not in (2, 4):
        return
    back = [i for i, f in enumerate(faces) if f[0] >= 0]
    front = [i for i, f in enumerate(faces) if f[0] < 0]
    if len(back) != 2 or any(faces[i][3] for i in back):
        return
    obj = _quad(back, polygons, faces, 4)
    if not obj:
        return
    mask, projection = [], None
    if front:
        _, planes, _, cut = faces[front[0]]
        if (not cut or not cut.trace or cut.blend or cut.filter != "BASE" or not cut.linear
                or cut.mode != "REPEAT" or cut.opacity <= cut.threshold or not faces[front[1]][3]):
            return
        panel = _quad(front, polygons, faces, 9)
        if not panel or panel[3] >= obj[2]:
            return
        mask = panel[1]
        projection = Projection([], cut, *planes)
    return Surface(obj, faces[back[0]][2], mask, projection, image_size, anisotropy)


def _split(poly, edges, x, y, outside=None):
    # 每次只切仍在所有已处理边内的部分，外侧各块互不重叠。
    for a, b, c in edges:
        d = a*x+b*y+c
        if d+min(a, 0)+min(b, 0) >= 0:
            continue
        if outside is not None:
            outside.extend(area._triangles(area._clip(poly, a, b, d)))
        if d+max(a, 0)+max(b, 0) <= 0:
            return []
        poly = area._clip(poly, -a, -b, -d)
        if len(poly) < 3:
            return []
    return poly


def _inside(edges, x, y):
    for a, b, c in edges:
        d = a*x+b*y+c
        if d < 0 or (d == 0 and (a < 0 or (a == 0 and b < 0))):
            return False
    return True


class Surface:
    def __init__(self, obj, target, mask, projection, image_size, anisotropy):
        xs, ys = zip(*obj[0])
        self.bounds = floor(min(xs)), ceil(max(xs)), floor(min(ys)), ceil(max(ys))
        self.edges, self.target = obj[1], target
        self.mask, self.projection = mask, projection
        self.size, self.anisotropy = image_size, anisotropy
        self.last = max(image_size).bit_length()-1
        self.stats = dict(pixels=0, cells=0, mixed_cells=0, shade_points=0, confirmed=0,
                          disputed=0, target_edges=0, mask_edges=0, lod_range=None)
        self.receiver_samples = None
        self.eligible = {}

    def _parts(self, x, y):
        poly = _split(_PIXEL, self.edges, x, y)
        if not poly:
            return
        whole = list(area._triangles(poly))
        geometry = min(1., fsum(t[0] for t in whole))
        if not geometry:
            return
        if not self.mask:
            return geometry, whole, None
        visible = []
        overlap = _split(poly, self.mask, x, y, visible)
        if not overlap:
            return geometry, whole, None
        footprint = self.projection.footprint(x, y, overlap)
        if footprint:
            return geometry, visible, footprint

    def contains(self, x, y):
        p = x, y
        if p not in self.eligible:
            self.eligible[p] = self._parts(x, y) is not None
        return self.eligible[p]

    def _read(self, x, y, weight, stats):
        point = interpolate(self.target, x, y)
        major, minor, _, _ = _axes(point["dx"], point["dy"], self.size)
        level = _lod(max(minor, major/self.anisotropy), self.last)
        limits = stats["lod_range"]
        if limits is None:
            stats["lod_range"] = [level, level]
        else:
            limits[0], limits[1] = min(limits[0], level), max(limits[1], level)
        stats["shade_points"] += 1
        return weight, point["uv"], level, x-.5, y-.5

    def measure(self, x, y, count, risk, level):
        geometry, tris, footprint = self._parts(x, y)
        stats = self.stats
        stats["pixels"] += 1
        stats["target_edges"] += geometry < 1.-1e-9
        if footprint:
            stats["mask_edges"] += bool(tris)
            corners, u, v, inverse = footprint
            tris.extend(area._footprint(self.projection.cut, corners, stats, u, v, inverse))
        total = fsum(t[0] for t in tris)
        weight = min(geometry, total)
        data = None
        if weight and risk:
            n = max(4, ceil(count*sqrt(weight)))
            readings = [self._read(x+s, y+t, weight/n, stats) for s, t in area._samples(tris, total, n)]
            data = area._measure_risk(self, x, y, weight, risk, readings)
        return geometry, weight, data

    def _visible(self, x, y):
        if not self.mask or not _inside(self.mask, x, y):
            return True
        a, cut = self.projection.a, self.projection.cut
        s, t = x-a[0], y-a[1]
        q = a[3]+s*self.projection.qx+t*self.projection.qy
        u = (a[9]+(s*self.projection.ux+t*self.projection.uy)/cut.w)/q
        v = (a[10]+(s*self.projection.vx+t*self.projection.vy)/cut.h)/q
        return _sample(cut.alpha, cut.w, cut.h, u, v, "REPEAT", True)*cut.opacity <= cut.threshold

    def receivers(self, patterns, composite):
        x0, x1, y0, y1 = self.bounds
        pixels = (x1-x0)*(y1-y0)
        if pixels > 262144 or pixels*sum(map(len, patterns.values())) > 4194304:
            raise QueryError("LIMIT_EXCEEDED", "接收端复核范围或子点超限")
        for name, points in patterns.items():
            risk = _Risk(composite, None) if composite else None
            n = len(points)
            rows = {}
            info = dict(positions=pixels*n, shade_points=0, lod_range=None)
            for y in range(y0, y1):
                for x in checked(range(x0, x1)):
                    geometry = hits = 0
                    readings = []
                    for u, v in points:
                        sx, sy = x+u, y+v
                        if _inside(self.edges, sx, sy):
                            geometry += 1
                            if self._visible(sx, sy):
                                hits += 1
                                if risk:
                                    readings.append(self._read(sx, sy, 1./n, info))
                    if geometry:
                        data = risk.measure(x, y, readings) if hits and risk else None
                        rows[x, y] = geometry/n, hits/n, data
            yield name, rows, info
