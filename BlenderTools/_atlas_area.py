"""平面遮罩上的基础层硬裁切。积分可见面积，按面积在可见片内分配图集子点。"""

from math import ceil, floor, fsum, sqrt

from . import _atlas_perspective
from ._atlas_joint_coverage import JointCoverage


def _clip(poly, a, b, c):
    """以 ax+by+c <= 0 裁剪凸多边形。"""
    out = []
    if poly:
        u, v = poly[-1]
        s = a*u+b*v+c
        for x, y in poly:
            t = a*x+b*y+c
            if (s > 0) != (t > 0):
                k = s/(s-t)
                out.append((u+k*(x-u), v+k*(y-v)))
            if t <= 0:
                out.append((x, y))
            u, v, s = x, y, t
    return out


def _unit(poly, axis, high):
    """纹素单元的轴对齐半平面。保留顶点次序和原来交点的运算顺序。"""
    if not poly:
        return poly
    out = []
    prev = poly[-1]
    s = prev[axis]-1 if high else -prev[axis]
    for point in poly:
        t = point[axis]-1 if high else -point[axis]
        if (s > 0) != (t > 0):
            k = s/(s-t)
            u, v = prev
            out.append((u+k*(point[0]-u), v+k*(point[1]-v)))
        if t <= 0:
            out.append(point)
        prev, s = point, t
    return out


def _pieces(poly, a, b, c, d):
    # 单元内双线性阈值 a+bu+cv+duv <= 0。单轴和线性斜面直接裁剪。
    if d == 0:
        yield _clip(poly, b, c, a)
        return
    # 混合项按 v 方向切片，在片中点冻结 uv 项中的 v。上限固定，
    # 临界位置追加 b+dv=0 分割，避免跨过左右翻转。
    levels = [k/16 for k in range(17)]
    if 0 < -b/d < 1:
        levels.append(-b/d)
        levels.sort()
    # 不相交的纵向分片无需裁剪。保留片内顶点顺序，避免改变分位点。
    heights = [v for u, v in poly]
    bottom, top = min(heights), max(heights)
    for low, high in zip(levels, levels[1:]):
        if high <= bottom or low >= top:
            continue
        part = _clip(poly, 0, -1, low) if low > bottom else poly
        if high < top:
            part = _clip(part, 0, 1, -high)
        if part:
            yield _clip(part, b+d*(low+high)*.5, c, a)


def _triangles(poly):
    for i in range(2, len(poly)):
        (x, y), (u, v), (s, t) = poly[0], poly[i-1], poly[i]
        area = abs((u-x)*(t-y)-(v-y)*(s-x))*.5
        if area > 0:
            yield area, (x, y, u-x, v-y, s-x, t-y)


def _visible(cut, u, v, du, dv, stats):
    """将屏幕像素映到纹素格，按实际相交的单元逐一裁剪。"""
    a, b = du
    c, d = dv
    points = [(u, v), (u+a, v+c), (u+a+b, v+c+d), (u+b, v+d)]
    yield from _footprint(cut, points, stats, u, v)


def _footprint(cut, points, stats, u, v, inverse=None):
    xs, ys = zip(*points)
    x0, x1 = floor(min(xs)), ceil(max(xs))
    y0, y1 = floor(min(ys)), ceil(max(ys))
    threshold = cut.threshold/cut.opacity
    alpha, w, h = cut.alpha, cut.w, cut.h
    stats["cells"] += (x1-x0)*(y1-y0)
    for j in range(y0, y1):
        first, second = j % h*w, (j+1) % h*w
        left = x0 % w
        q, s = alpha[first+left], alpha[second+left]
        for i in range(x0, x1):
            right = (i+1) % w
            p, q, r, s = q, alpha[first+right], s, alpha[second+right]
            if p > threshold and q > threshold and r > threshold and s > threshold:
                continue
            poly = [(x-i, y-j) for x, y in points]
            if i > x0:
                poly = _unit(poly, 0, False)
            if i+1 < x1:
                poly = _unit(poly, 0, True)
            if not poly:
                continue
            if j > y0:
                poly = _unit(poly, 1, False)
            if j+1 < y1:
                poly = _unit(poly, 1, True)
            if len(poly) < 3:
                continue
            if max(p, q, r, s) <= threshold:
                pieces = [poly]
            else:
                mixed = p-q-r+s
                stats["mixed_cells"] += mixed != 0
                pieces = _pieces(poly, p-threshold, q-p, r-p, mixed)
            for piece in pieces:
                if inverse:
                    # 透视除法的面积比例在像素内部不恒定。先反投影每个顶点再三角化。
                    if len(piece) >= 3:
                        yield from _triangles([inverse(x+i-u, y+j-v) for x, y in piece])
                else:
                    for area, (x, y, a, b, c, d) in _triangles(piece):
                        yield area, (x+(i-u), y+(j-v), a, b, c, d)


def _samples(tris, total, count, *, indexed=False):
    # 面积累计分位数确定三角形与第一重心坐标，第二维用固定无理步长。
    it = iter(tris)
    index = 0
    size, tri = next(it)
    start = 0.
    for k in range(count):
        p = (k+.5)*total/count
        while p >= start+size:
            start += size
            size, tri = next(it)
            index += 1
        x, y, a, c, b, d = tri
        t = sqrt((p-start)/size)
        s = t*((.5+k*.6180339887498949) % 1)
        point = x+a*(t-s)+b*s, y+c*(t-s)+d*s
        yield (index, *point) if indexed else point


def _rect(indices, polygons, faces, start):
    """两个三角形必须共用对角线、深度、裁切规则和连续的仿射坐标。"""
    if len(indices) != 2:
        return
    left, right = indices
    first, second = ({tuple(p[:2]) for p in polygons[i]} for i in indices)
    corners = first | second
    common = first & second
    if len(corners) != 4 or len(common) != 2 or any(len(polygons[i]) != 3 for i in indices):
        return
    xs, ys = zip(*corners)
    if len(set(xs)) != 2 or len(set(ys)) != 2 or any(len(set(axis)) != 2 for axis in zip(*common)):
        return
    _, (a, gx, gy), _, cut = faces[left]
    _, (b, hx, hy), _, other = faces[right]
    if cut is not other or a[2:4] != b[2:4] or hx[2] or hy[2] or hx[3] or hy[3]:
        return
    for x, y in corners:
        for j in (start, start+1):
            delta = a[j]+gx[j]*(x-a[0])+gy[j]*(y-a[1])-(b[j]+hx[j]*(x-b[0])+hy[j]*(y-b[1]))
            if abs(delta) > 1e-7*a[3]:
                return
    return min(xs), max(xs), min(ys), max(ys)


def prepare(faces, polygons):
    if len(faces) != 4:
        return
    back = [i for i, f in enumerate(faces) if f[0] >= 0]
    front = [i for i, f in enumerate(faces) if f[0] < 0]
    if len(back) != 2:
        return
    pair = JointCoverage._pair({i: faces[i] for i in (front[0], back[0])})
    other = _rect(back, polygons, faces, 4)
    if not other:
        return
    if not pair:
        target = faces[back[0]][2]
        a, gx, gy = target
        if (faces[back[0]][3] or a[3] <= 0 or gx[2] or gy[2] or gx[3] or gy[3]):
            return
        projection = _atlas_perspective.prepare(front, polygons, faces, target)
        if projection:
            item = Area(other, other, projection.cut, None, None, None, None, target)
            item.projection = projection
            return item
        return
    _, (a, gx, gy), cut, target = pair
    if not cut.linear or cut.mode != "REPEAT" or cut.opacity <= cut.threshold:
        return
    box = _rect(front, polygons, faces, 9)
    if not box:
        return
    du, dv = [(gx[j]*n/a[3], gy[j]*n/a[3]) for j, n in ((9, cut.w), (10, cut.h))]
    det = du[0]*dv[1]-du[1]*dv[0]
    if not abs(det) >= 1e-6 or not max(*map(abs, du+dv)) <= 63:
        return
    if (1+ceil(sum(map(abs, du))))*(1+ceil(sum(map(abs, dv)))) > 64:
        return
    return Area(box, other, cut, a, du, dv, det, target)


class Area:
    def __init__(self, box, other, cut, origin, du, dv, det, target):
        self.x0, self.x1, self.y0, self.y1 = (op(i, j) for i, j, op in zip(box, other, (max, min, max, min)))
        self.cut, self.origin, self.target = cut, origin, target
        self.du, self.dv, self.det = du, dv, det
        self.projection = None
        self.receiver_samples = None
        self.stats = dict(pixels=0, cells=0, mixed_cells=0, shade_points=0, confirmed=0, disputed=0)

    def contains(self, x, y):
        return self.x0 <= x and x+1 <= self.x1 and self.y0 <= y and y+1 <= self.y1 and (
            self.projection is None or self.projection.footprint(x, y) is not None)

    def measure(self, x, y, count, risk, level):
        self.stats["pixels"] += 1
        if self.projection:
            corners, u, v, inverse = self.projection.footprint(x, y)
            tris = list(_footprint(self.cut, corners, self.stats, u, v, inverse))
            scale = 1.
        else:
            a, cut = self.origin, self.cut
            dx, dy = x-a[0], y-a[1]
            u = a[9]*cut.w/a[3]-.5+dx*self.du[0]+dy*self.du[1]
            v = a[10]*cut.h/a[3]-.5+dx*self.dv[0]+dy*self.dv[1]
            tris = list(_visible(cut, u, v, self.du, self.dv, self.stats))
            scale = abs(self.det)
        total = fsum(t[0] for t in tris)
        weight = min(1., total/scale)
        data = None
        if risk and weight:
            # 缝隙很窄时减少实际着色次数，保留至少四个方向样本。
            count = max(4, ceil(count*sqrt(weight)))
            self.stats["shade_points"] += count
            readings = []
            a, gx, gy = self.target
            for s, t in _samples(tris, total, count):
                if self.projection:
                    px, py = x+s, y+t
                else:
                    px = x+(s*self.dv[1]-t*self.du[1])/self.det
                    py = y+(t*self.du[0]-s*self.dv[0])/self.det
                uv = [(a[j]+gx[j]*(px-a[0])+gy[j]*(py-a[1]))/a[3] for j in (4, 5)]
                readings.append((weight/count, uv, level, px-.5, py-.5))
            data = _measure_risk(self, x, y, weight, risk, readings)
        return 1., weight, data


def _measure_risk(study, x, y, weight, risk, readings):
    samples = risk._read(x, y, readings, 0.)
    data = risk.primary.measure(x, y, samples)
    if data["status"] == "FAIL":
        support = _support(samples, weight, risk.primary.base.limits, data)
        data["confirmed_channels"] = support
        if study.receiver_samples:
            expected = weight*study.receiver_samples
            data["expected_hits"] = expected
            channels = _priority(support, expected, data, risk.primary.base.limits)
            data["priority_channels"] = channels
            study.stats["priority" if channels else "review"] += 1
        study.stats["confirmed" if support else "disputed"] += 1
    return data


def _support(samples, weight, limits, data):
    """原始失败保留。按面积分位点奇偶分组，各自归一到相同的透光面积。"""
    groups = samples[::2], samples[1::2]
    confirmed = []
    if data.get("ao", 0.) > limits["ao"]+1e-9:
        def signed(group):
            return weight*fsum(row["ao"]["actual"][0]-row["ao"]["isolated"][0]
                               for _, row in group)/len(group)
        a, b = map(signed, groups)
        if a*b > 0 and min(abs(a), abs(b)) > limits["ao"]+1e-9:
            confirmed.append("ao")
    if data.get("normal", 0.) > limits["normal"]+1e-9:
        if all(any(row["normal"]["error"] > limits["normal"]+1e-9 for _, row in group) for group in groups):
            confirmed.append("normal")
    return confirmed


def _priority(support, expected, data, limits):
    # AO 取有符号合成，需要两组同向超限。法线看峰值，仅以预计可见命中数分流。
    # 这里不改变原始状态，亚像素缝仍有机会被接收端命中。
    result = ["ao"] if "ao" in support else []
    if expected >= 1 and data.get("normal", 0.) > limits["normal"]+1e-9:
        result.append("normal")
    return result


def allocate(order, budget, area):
    """内部像素先分配四个面积分位点。轮廓仍使用完整的分层子集。"""
    plans = {}
    if budget < 4:
        return plans
    for p in order:
        cost = 4 if area.contains(*p) else 16
        if budget >= cost:
            plans[p] = cost
            budget -= cost
        if budget < 4:
            return plans
    for level in (8, 16, 32, 48, 64):
        for p, n in plans.items():
            if n < level and budget >= level-n:
                plans[p] = level
                budget -= level-n
            if budget < 4:
                return plans
    return plans
