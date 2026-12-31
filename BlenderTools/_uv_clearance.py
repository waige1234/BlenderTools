"""按像素坐标计算 UV 岛三角形并集之间的切比雪夫距离。"""

from fractions import Fraction
from math import isfinite, nextafter

from ._core import checked
from ._uv_overlap import _charge, _triangles


class IncompleteProfile(Exception):
    """无法可靠取得参与比较的面轮廓。"""


def _pixel_triangles(profile, size, budget):
    # 已在调用方按实际面角剖分检查折叠。这里只需各简单面在 UV 空间占用的区域。
    uv, starts, faces = profile
    denominator = 1
    for face in checked(faces):
        start, stop = starts[face], starts[face+1]
        _charge(budget, stop-start)
        for u, v in checked(uv[start:stop]):
            if not isfinite(u) or not isfinite(v):
                raise IncompleteProfile
            denominator = max(denominator, u.as_integer_ratio()[1], v.as_integer_ratio()[1])

    def integer(value, extent):
        n, d = value.as_integer_ratio()
        return n * extent * (denominator // d)

    triangles = []
    for face in checked(faces):
        points = [(integer(u, size[0]), integer(v, size[1]))
                  for u, v in checked(uv[starts[face]:starts[face+1]])]
        pieces = _triangles(points, budget)
        if not pieces:
            raise IncompleteProfile
        triangles.extend(pieces)
    if not triangles:
        raise IncompleteProfile
    return denominator, triangles


def _axes(a, b):
    yield 1, 0
    yield 0, 1
    for triangle in (a, b):
        for i, (x, y) in enumerate(triangle):
            u, v = triangle[i-1]
            yield v-y, x-u


def _gap(a, b):
    # 两三角形的差集按方形外扩到原点时，候选分离轴是两组边法线和方形两轴。
    # 单位方形沿轴 (x,y) 的投影半径为 |x|+|y|。全程比较整数分数，避免临界值上舍入。
    n, d = 0, 1
    for x, y in _axes(a, b):
        pa = [x*u + y*v for u, v in a]
        pb = [x*u + y*v for u, v in b]
        gap = max(min(pa)-max(pb), min(pb)-max(pa))
        norm = abs(x) + abs(y)
        if gap*d > n*norm:
            n, d = gap, norm
    return n, d


def _scaled(triangles, factor):
    if factor == 1:
        return triangles
    return [tuple((x*factor, y*factor) for x, y in tri) for tri in checked(triangles)]


class IslandDistances:
    """只在包围盒间距不足时准备轮廓。所有岛对共享调用方预算。"""

    def __init__(self, profiles, size, budget):
        self.profiles = profiles
        self.size = size
        self.budget = budget
        self.cache = {}

    def _load(self, key):
        if key not in self.cache:
            if key not in self.profiles:
                raise IncompleteProfile
            self.cache[key] = _pixel_triangles(self.profiles[key], self.size, self.budget)
        return self.cache[key]

    def distance(self, first, second):
        sa, left = self._load(first)
        sb, right = self._load(second)
        scale = max(sa, sb)
        _charge(self.budget, (len(left) if scale != sa else 0) + (len(right) if scale != sb else 0))
        left = _scaled(left, scale // sa)
        right = _scaled(right, scale // sb)
        n, d = None, None
        for a in checked(left):
            for b in checked(right):
                _charge(self.budget)
                u, v = _gap(a, b)
                if not u:
                    return 0.
                if n is None or u*d < n*v:
                    n, d = u, v
        exact = Fraction(n, d*scale)
        value = float(exact)
        return nextafter(value, 0.) if value > exact else value
