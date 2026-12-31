"""相机投影的齐次裁剪、透视校正 UV 及纹理足迹。坐标原点在左下。"""

from fractions import Fraction
from itertools import combinations
from math import atan2, ceil, cos, hypot, log2, sin, sqrt, ulp


def _axes(dx, dy, image_size):
    w, h = image_size
    a, b = dx[0]*w, dy[0]*w
    c, d = dx[1]*h, dy[1]*h
    # 对 J Jᵀ 求主轴，小奇异值用行列式避免相近特征值相减。
    scale = max(abs(a), abs(b), abs(c), abs(d))
    if not scale:
        return 0., 0., 0., 0.
    a, b, c, d = a/scale, b/scale, c/scale, d/scale
    p, q, r = a*a+b*b, c*c+d*d, a*c+b*d
    major = sqrt((p+q+hypot(p-q, 2*r))/2)
    minor = min(major, abs(a*d-b*c)/major)*scale
    if 0 < abs(a*d-b*c) < 1e-10*max(abs(a*d), abs(b*c)):
        # 两个导数近乎平行时，归一化行列式会损失有效位。
        det = Fraction(dx[0])*Fraction(dy[1])-Fraction(dx[1])*Fraction(dy[0])
        minor = float(abs(det)*w*h/(major*scale))
    return major*scale, minor, p-q, 2*r


def _lod(width, last):
    return min(float(last), log2(max(1., width)))


def footprint(dx, dy, image_size, anisotropy):
    """UV 导数是列向量。给出椭圆短轴受限模型及各向同性最大列长参照。"""
    major, minor, diff, cross = _axes(dx, dy, image_size)
    theta = atan2(cross, diff)/2 if diff or cross else 0.
    w, h = image_size
    axis_width = max(hypot(dx[0]*w, dx[1]*h), hypot(dy[0]*w, dy[1]*h))
    last = max(w, h).bit_length()-1
    return dict(major=major, minor=minor, axis=[cos(theta), sin(theta)],
                lod=_lod(max(minor, major/anisotropy), last), axis_lod=_lod(axis_width, last))


def _clip(vertices):
    for i in range(3):
        for sign in (-1, 1):
            out = []
            a = vertices[-1]
            da = a[3]+sign*a[i]
            for b in vertices:
                db = b[3]+sign*b[i]
                if da*db < 0:
                    # 共享边无论遍历方向，始终从内向外插值。
                    inner, outer, di, do = (a, b, da, db) if da > 0 else (b, a, db, da)
                    t = di/(di-do)
                    out.append(tuple(x+t*(y-x) for x, y in zip(inner, outer)))
                if db >= 0:
                    out.append(b)
                a, da = b, db
            if len(out) < 3:
                return []
            vertices = out
    return vertices


def _area(a, b, c):
    return (b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])


def project(clip, uv, size, positions=((), (), ())):
    """可附带眼空间坐标。裁剪后用最大面积的三个点建立插值平面。"""
    vertices = _clip([(*p, *t, *v) for p, t, v in zip(clip, uv, positions)])
    poly = [((x/w+1)*size[0]/2, (y/w+1)*size[1]/2, z/w, 1/w, *(v/w for v in attrs))
            for x, y, z, w, *attrs in vertices if w > 0]
    if len(poly) < 3:
        return None
    a, b, c = max(combinations(poly, 3), key=lambda t: abs(_area(*t)))
    det = _area(a, b, c)
    if not det:
        return None
    extent = max(abs(p[i]-a[i]) for p in (b, c) for i in (0, 1))
    if abs(det) < 1e-9*extent**2:
        # 极细长三角形的平面系数可能很大，像素中心求值时相消。
        a, b, c = (tuple(map(Fraction, row)) for row in (a, b, c))
        det = _area(a, b, c)
        if not det:
            return None
    gx = tuple(((v-u)*(c[1]-a[1])-(s-u)*(b[1]-a[1]))/det for u, v, s in zip(a, b, c))
    gy = tuple(((s-u)*(b[0]-a[0])-(v-u)*(c[0]-a[0]))/det for u, v, s in zip(a, b, c))
    return poly, (a, gx, gy)


def spans(poly, size):
    """左闭右开、下闭上开，逐行覆盖像素中心。"""
    tolerance = 16*ulp(max(size))

    def boundary(x):
        # 理论上正好落在中心的交点，避免因裁剪舍入跨过半开区间端点。
        p = x-.5
        nearest = round(p)
        return nearest if abs(p-nearest) <= tolerance else ceil(p)

    ys = [p[1] for p in poly]
    for j in range(max(0, boundary(min(ys))), min(size[1], boundary(max(ys)))):
        y = j+.5
        xs = []
        a = poly[-1]
        for b in poly:
            if (a[1] <= y+tolerance) != (b[1] <= y+tolerance):
                low, high = (a, b) if a[1] < b[1] else (b, a)
                xs.append(low[0]+(high[0]-low[0])*(max(0., y-low[1])/(high[1]-low[1])))
            a = b
        if xs:
            start, end = max(0, boundary(min(xs))), min(size[0], boundary(max(xs)))
            if start < end:
                yield j, start, end


def interpolate(planes, x, y):
    a, gx, gy = planes
    exact = isinstance(a[0], Fraction)
    if exact:
        x, y = Fraction(x), Fraction(y)
    s, t = x-a[0], y-a[1]
    z, q, u, v, *pos = (a[i]+gx[i]*s+gy[i]*t for i in range(2, len(a)))
    if q <= 0:
        raise ArithmeticError("投影倒数深度无效")
    u, v = u/q, v/q
    dx = [(gx[4]-gx[3]*u)/q, (gx[5]-gx[3]*v)/q]
    dy = [(gy[4]-gy[3]*u)/q, (gy[5]-gy[3]*v)/q]
    if exact:
        z, u, v, q = map(float, (z, u, v, q))
        dx, dy = list(map(float, dx)), list(map(float, dy))
        pos = list(map(float, pos))
    out = dict(ndc_z=z, uv=[u, v], dx=dx, dy=dy)
    if pos:
        out.update(distance=hypot(*pos)/q, depth=-pos[2]/q)
    return out


def probe_triangle(clip, uv, size, point):
    """单点几何参照包含边界，屏幕统计另用半开区间处理共享边。"""
    result = project(clip, uv, size)
    if result is None:
        return None
    poly, planes = result
    sides = [_area(poly[i-1], b, point) for i, b in enumerate(poly)]
    if min(sides) < 0 < max(sides):
        return None
    return interpolate(planes, *point)
