"""透视遮罩只接受同一连续映射的两个三角形。所有界限都在屏幕空间检查。"""

from fractions import Fraction
from math import atan2, ceil, floor, isfinite


def _edges(points):
    cx = sum(p[0] for p in points)/4
    cy = sum(p[1] for p in points)/4
    ring = sorted(points, key=lambda p: atan2(p[1]-cy, p[0]-cx))
    result = []
    for (x, y), (s, t) in zip(ring, ring[1:]+ring[:1]):
        a, b = y-t, s-x
        c = -a*x-b*y
        if any(a*u+b*v+c <= 1e-9 for u, v in points if (u, v) not in ((x, y), (s, t))):
            return
        # 取该边法向上最不利的像素角。四个角都在边内才能使用整像素积分。
        result.append((a, b, c+min(a, 0)+min(b, 0)))
    return ring, result


def prepare(front, polygons, faces, target):
    left, right = front
    if any(len(polygons[k]) != 3 for k in front):
        return
    first, second = ({tuple(p[:2]) for p in polygons[k]} for k in front)
    points = first | second
    if len(points) != 4 or len(first & second) != 2:
        return
    shape = _edges(points)
    if not shape:
        return
    ring, edges = shape
    if first & second not in ({ring[0], ring[2]}, {ring[1], ring[3]}):
        return
    _, (a, gx, gy), _, cut = faces[left]
    _, (b, hx, hy), _, other = faces[right]
    if (cut is not other or not cut or not cut.trace or cut.blend or cut.filter != "BASE"
            or not cut.linear or cut.mode != "REPEAT" or cut.opacity <= cut.threshold
            or isinstance(a[0], Fraction) or isinstance(b[0], Fraction)):
        return
    for x, y in points:
        for k in (2, 3, 9, 10):
            p = a[k]+gx[k]*(x-a[0])+gy[k]*(y-a[1])
            r = b[k]+hx[k]*(x-b[0])+hy[k]*(y-b[1])
            if not isfinite(p+r) or abs(p-r) > 1e-6*max(abs(a[3]), abs(b[3])):
                return
            if (k == 2 and max(p, r) >= target[0][2]) or (k == 3 and min(p, r) <= 0):
                return
    return Projection(edges, cut, a, gx, gy)


class Projection:
    def __init__(self, edges, cut, a, gx, gy):
        self.edges, self.cut, self.a = edges, cut, a
        self.qx, self.qy = gx[3], gy[3]
        self.ux, self.uy = cut.w*gx[9], cut.w*gy[9]
        self.vx, self.vy = cut.h*gx[10], cut.h*gy[10]

    def footprint(self, x, y, poly=None):
        if any(a*x+b*y+c < 0 for a, b, c in self.edges):
            return
        a = self.a
        dx, dy = x-a[0], y-a[1]
        qx, qy = self.qx, self.qy
        q = a[3]+dx*qx+dy*qy
        if q+min(0., qx)+min(0., qy) <= 0:
            return
        u = (self.cut.w*a[9]+dx*self.ux+dy*self.uy)/q
        v = (self.cut.h*a[10]+dx*self.vx+dy*self.vy)/q
        # 以左下角为原点。纹素偏移为 J·(s,t) / (q+qx*s+qy*t)。
        ax, ay = self.ux-u*qx, self.uy-u*qy
        bx, by = self.vx-v*qx, self.vy-v*qy
        det = ax*by-ay*bx
        if not isfinite(det) or abs(det) < 1e-6*q*q or max(abs(u), abs(v)) > 1e9:
            return
        u, v = u-.5, v-.5
        corners = [(u, v), (u+ax/(q+qx), v+bx/(q+qx)),
                   (u+(ax+ay)/(q+qx+qy), v+(bx+by)/(q+qx+qy)), (u+ay/(q+qy), v+by/(q+qy))]
        if poly is not None:
            corners = [(u+(ax*s+ay*t)/(q+qx*s+qy*t), v+(bx*s+by*t)/(q+qx*s+qy*t))
                       for s, t in poly]
        xs, ys = zip(*corners)
        if (ceil(max(xs))-floor(min(xs)))*(ceil(max(ys))-floor(min(ys))) > 128:
            return

        def inverse(du, dv):
            s, t = by*du-ay*dv, ax*dv-bx*du
            factor = q/(det-qx*s-qy*t)
            return s*factor, t*factor

        return corners, u, v, inverse
