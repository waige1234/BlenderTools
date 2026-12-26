"""按归一化姿势细分包络。交接时钟及存键完全由原 WINDOW 方案确定。"""

from math import dist, hypot, isfinite

from ._component_corners import _next
from ._core import QueryError
from ._keyframe_values import _single
from ._retarget_map import _dot
from ._source_window import boundary


def quaternion_channels(parts):
    if len(parts) != 4 or {c["index"] for c in parts} != set(range(4)):
        return False
    ordered = sorted(parts, key=lambda c: c["index"])
    keys = ordered[0]["keys"]
    if not keys or any(c["keys"] != keys or len(c["values"]) != len(keys) for c in parts):
        return False
    previous = None
    for row in zip(*(c["values"] for c in ordered)):
        size = hypot(*row)
        if not 1e-5 < size < 1e5:
            return False
        unit = [v/size for v in row]
        if previous and _dot(previous, unit) <= 1e-5:
            return False
        previous = unit
    return True


def rotation(parts, t, width, basis):
    from ._coupled_corners import _component
    values = [0.]*4
    for c in parts:
        values[c["index"]] = _component(c, t, width)
    norm = hypot(*values)
    if not isfinite(norm) or not 1e-5 < norm < 1e5:
        raise QueryError("ADAPTIVE_ROTATION", "源四元数在联合区间内退化", frame=t)
    return [values[0]/norm, *(_dot(row, values[1:])/norm for row in basis)]


def uniform_xyz(parts, left, right):
    """旧等距手柄用原 1/128 网格。按二阶差分筛选平缓段，避免节点漂移。"""
    bound = 0.
    for c in parts:
        for segment in c.get("bezier", []):
            (a, w), (b, x), (d, y), (e, z) = segment
            if e <= left or a >= right:
                continue
            if max(abs((b-a)/(e-a)-1/3), abs((d-a)/(e-a)-2/3)) > 1e-5:
                return False
            # 均匀参数三次曲线的弦误差上界，作为选档指标，最终仍须实测姿势。
            bound += .75*max(abs(w-2*x+y), abs(x-2*y+z))/((e-a)*128)**2
    return bound <= 5e-7


def refine(left, right, width, value, emit):
    """在平台外按归一化弦误差分割。用源曲线直接算姿势，禁止访问验收网格。"""
    lo = _next(boundary(left, width, 1.), 1)
    hi = _next(boundary(right, -width, 1.), -1)
    if not left < lo < hi < right:
        raise QueryError("FRAME_PRECISION", "平台之间没有足够的可表示时刻")
    budget = 63

    def visit(a, b, x, y, depth):
        nonlocal budget
        if _dot(x, y) <= 1e-5:
            raise QueryError("ADAPTIVE_ROTATION", "源旋转出现符号不连续或接近半圈")
        # 同时检查靠近两端的曲率与中间的弧度。只用中点会漏掉反对称弯曲。
        worst = 0.
        for weight in (.1, .25, .5, .75, .9):
            chord = [u+(v-u)*weight for u, v in zip(x, y)]
            length = hypot(*chord)
            actual = value(a+(b-a)*weight)
            worst = max(worst, dist(actual, [u/length for u in chord]))
        if worst <= 2.5e-7:
            return
        t = _single((a+b)/2)
        if not depth or not budget or not a < t < b:
            raise QueryError("FRAME_PRECISION", "联合姿势曲率超出局部控制点上限", frame=t)
        budget -= 1
        emit(t)
        middle = value(t)
        visit(a, t, x, middle, depth-1)
        visit(t, b, middle, y, depth-1)

    visit(lo, hi, value(lo), value(hi), 10)
