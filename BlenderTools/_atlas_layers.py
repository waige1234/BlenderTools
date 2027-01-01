"""连续三角网片与多层前景。分区后相乘透射率，再按可见面积分配着色点。"""

from fractions import Fraction
from math import fsum, isfinite

from . import _atlas_area as area
from ._atlas_perspective import Projection
from ._atlas_surface_coverage import Surface, _quad, _inside, _split, _PIXEL


def _triangle(poly):
    points = [p[:2] for p in poly]
    edges = []
    for i, (x, y) in enumerate(points):
        u, v = points[i-2]
        a, b = y-v, u-x
        s, t = points[i-1]
        c = -a*x-b*y
        d = a*s+b*t+c
        if abs(d) < 1e-9:
            return
        edges.append((a, b, c) if d > 0 else (-a, -b, -c))
    return edges


def _separate(edges, poly):
    return any(all(a*x+b*y+c <= 1e-10 for x, y, *_ in poly) for a, b, c in edges)


def prepare(faces, polygons, image_size, anisotropy):
    back = [i for i, f in enumerate(faces) if f[0] >= 0]
    if not 1 <= len(back) <= 32 or len(faces)-len(back) > 8:
        return
    # 用投影面积最大的三角形作为公共平面，降低细长三角形外推误差。
    if any(len(polygons[i]) != 3 for i in back):
        return

    def extent(i):
        u, v, w = polygons[i]
        return abs((v[0]-u[0])*(w[1]-u[1])-(v[1]-u[1])*(w[0]-u[0]))

    target = faces[max(back, key=extent)][2]
    a, gx, gy = target
    triangles, points = [], []
    for i in back:
        poly = polygons[i]
        if faces[i][3] or isinstance(faces[i][2][0][0], Fraction):
            return
        edges = _triangle(poly)
        if not edges or any(not (_separate(old, poly) or _separate(edges, other)) for old, other in triangles):
            return
        for p in poly:
            if p[3] <= 0:
                return
            for k in range(2, 6):
                v = a[k]+gx[k]*(p[0]-a[0])+gy[k]*(p[1]-a[1])
                # NDC 深度已完成透视除法，UV 分量仍乘倒数深度。
                scale = 1. if k == 2 else p[3]
                if not isfinite(v) or abs(v-p[k]) > scale*1e-6 or (k == 3 and v <= 0):
                    return
            points.append(p)
        triangles.append((edges, poly))
    depth = min(p[2] for p in points)
    groups = {}
    for i, (index, _, _, cut) in enumerate(faces):
        if index < 0:
            groups.setdefault(cut, []).append(i)
    layers, mask, projection = [], [], None
    for cut, indices in groups.items():
        if not cut:
            return
        panel = _quad(indices, polygons, faces, 9 if cut.trace else 4)
        if not panel or panel[3] >= depth:
            return
        if not cut.trace:
            opacity = cut.opacity if cut.blend else float(cut.opacity > cut.threshold)
            layers.append((panel[1], 1.-opacity))
        else:
            if (projection or cut.blend or cut.filter != "BASE" or not cut.linear
                    or cut.mode != "REPEAT" or cut.opacity <= cut.threshold):
                return
            mask = panel[1]
            projection = Projection([], cut, *faces[indices[0]][1])
    obj = ([p[:2] for p in points], [e for e, _ in triangles])
    result = Layered(obj, target, mask, projection, image_size, anisotropy)
    result.layers = layers
    result.boxes = [bounds(poly) for _, poly in triangles]
    result.stats.update(triangles=len(back), blend_planes=len(layers), attenuated_pixels=0)
    return result


def bounds(poly):
    xs, ys = zip(*(v[:2] for v in poly))
    return min(xs), max(xs), min(ys), max(ys)


def _partition(poly, edges, x, y, weight, through):
    for a, b, c in edges:
        d = a*x+b*y+c
        if d+min(a, 0)+min(b, 0) >= 0:
            continue
        outer = area._clip(poly, a, b, d)
        if len(outer) >= 3:
            yield outer, weight
        poly = area._clip(poly, -a, -b, -d)
        if len(poly) < 3:
            return
    yield poly, weight*through


class Layered(Surface):
    def _inside(self, x, y):
        return any(_inside(edges, x, y) for edges in self.edges)

    def _visible(self, x, y):
        if not super()._visible(x, y):
            return 0.
        weight = 1.
        for edges, through in self.layers:
            if _inside(edges, x, y):
                weight *= through
        return weight

    def _parts(self, x, y):
        regions = []
        for edges, (left, right, bottom, top) in zip(self.edges, self.boxes):
            if x > right or x+1 < left or y > top or y+1 < bottom:
                continue
            poly = _split(_PIXEL, edges, x, y)
            if poly:
                regions.append((poly, 1.))
        geometry = min(1., fsum(t[0] for poly, _ in regions for t in area._triangles(poly)))
        if not geometry:
            return
        for edges, through in self.layers:
            regions = [part for poly, weight in regions if weight
                       for part in _partition(poly, edges, x, y, weight, through)]
            if len(regions) > 64:
                return
        tris, footprints = [], []
        attenuated = any(w < 1 for _, w in regions) or not regions
        for poly, w in regions:
            if not w:
                continue
            outside = []
            if self.mask:
                overlap = _split(poly, self.mask, x, y, outside)
                if overlap:
                    fp = self.projection.footprint(x, y, overlap)
                    if not fp or len(footprints) >= 8:
                        return
                    footprints.append((fp, w))
            else:
                outside = area._triangles(poly)
            tris.extend((v*w, t) for v, t in outside)
        return geometry, tris, (footprints, attenuated)

    def _integrate(self, tris, footprint, stats):
        footprints, attenuated = footprint
        stats["attenuated_pixels"] += attenuated
        stats["mask_edges"] += bool(footprints and tris)
        for (corners, u, v, inverse), w in footprints:
            tris.extend((size*w, tri) for size, tri in
                        area._footprint(self.projection.cut, corners, stats, u, v, inverse))
