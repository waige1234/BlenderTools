"""自适应修正的世界位移需求与插值误差估计。仅用于已核准的线性 XYZ 骨链。"""

from math import dist, hypot

from ._core import checked
from ._retarget_motion import _multiply, _sub, _transform
from ._support_fk import position, root_offset
from ._support_fit import fit
from ._support_keys import evaluate
from ._support_values import _sample
from ._transfer_keys import _stored


def _bend(chain, rotations):
    # 对归一化时间 t∈[0,1]，线性欧拉轴的旋转矩阵一、二阶导数范数分别
    # 不超过角度行程和它的平方。乘积求导给出每段骨偏移对应的累计界。
    travel = total = 0.
    for name, _, offset in checked(reversed(chain.links)):
        total += hypot(*offset)*travel**2
        travel += rotations.get(name, 0.)
    return (total + hypot(*chain.tip)*travel**2)*chain.scale


def _angles(curves, left, right):
    turns = {}
    for (name, prop, _), curve in checked(curves.items()):
        if prop == "rotation_euler":
            turns[name] = turns.get(name, 0.) + abs(evaluate(curve, right)-evaluate(curve, left))
    return turns


def pose(curves, frame):
    location, rotations = [0.] * 3, {}
    for (bone, prop, i), curve in checked(curves.items()):
        vector = location if prop == "location" else rotations.setdefault(bone, [0.] * 3)
        vector[i] = evaluate(curve, frame)
    return location, rotations


def points(chains, curves, frame):
    location, rotations = pose(curves, frame)
    return [position(chain, location, rotations) for chain in checked(chains)]


class Motion:
    """一对角色共用的刚性根平移。每个点的位移均相对于自身的区间起点。"""

    def __init__(self, spec, scale, root, chains, curves):
        self.spec, self.scale, self.chains, self.curves = spec, scale, chains, curves
        self.origins = list(zip(*(points(side, data, spec["start"])
                                  for side, data in zip(chains, curves, strict=True)), strict=True))
        self.target = chains[1][0]
        self.world_scale = scale*self.target.scale/chains[0][0].scale
        self.basis = _multiply(self.target.axes, self.target.links[-1][1])
        self.keys = [(root, "location", i) for i in range(3)]
        self.indices = [i for i, k in enumerate(self.keys) if k in curves[1]]
        self.axes = [[r[i] for r in self.basis] for i in self.indices]

    def bend(self, a, b):
        # 线性根位置在每个原段中二阶导数为零。MATCH_SOURCE 还须计入源姿势的贡献。
        src, dst = self.chains
        x, y = (_angles(side, a, b) for side in self.curves)
        factor = self.world_scale if self.spec["mode"] == "MATCH_SOURCE" else 0.
        return max(_bend(v, y) + factor*_bend(u, x) for u, v in zip(src, dst, strict=True))

    def sample(self, frame):
        requests, rows = [], []
        for pair, origins in zip(zip(*self.chains, strict=True), self.origins, strict=True):
            row, location, error = _sample(self.spec, pair, self.curves, origins, self.scale, frame)
            requests.append([-v for v in error])
            rows.append(row)
        return location, requests, rows

    def offset(self, old, new):
        return _transform(self.basis, _sub(new, old), self.target.scale)

    def choose(self, location, requests):
        """先检查所有点有无共同解，再考虑缺轴、距离限制和实际单精度存储。"""
        tol = self.spec["tolerance"]
        center, radius = fit(requests)
        if radius > tol:
            return None, dict(reason="MULTI_SUPPORT_CONFLICT", radius=radius, requests=requests)
        if not self.axes:
            return None, dict(reason="MISSING_TARGET_CHANNEL")
        if len(self.axes) < 3:
            center, radius = fit(requests, self.axes)
            if radius > tol:
                return None, dict(reason="MISSING_TARGET_CHANNEL", radius=radius)
        if hypot(*center) > self.spec["max_correction"]:
            return None, dict(reason="CORRECTION_LIMIT", correction=hypot(*center))
        local = root_offset(self.target, center)
        values = list(location)
        for i in self.indices:
            values[i] = _stored(values[i]+local[i])
        if None in values:
            return None, dict(reason="VALUE_PRECISION")
        offset = self.offset(location, values)
        if hypot(*offset) > self.spec["max_correction"]:
            return None, dict(reason="CORRECTION_LIMIT", correction=hypot(*offset))
        if max(dist(offset, v) for v in requests) > tol:
            return None, dict(reason="VALUE_PRECISION")
        return (values, offset), None
