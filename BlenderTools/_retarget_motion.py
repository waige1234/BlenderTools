"""对照同一骨骼映射的两个世界空间样本。纯数值计算，不读取或改变场景帧。"""

from math import atan2, degrees, dist, fsum, hypot, isfinite

from ._core import QueryError, check_time, checked
from ._retarget_values import axes


def _sub(a, b):
    return [x - y for x, y in zip(a, b, strict=True)]


def _transform(matrix, vector, scale=1.0):
    return [scale * fsum(x * y for x, y in zip(row, vector, strict=True)) for row in matrix]


def _multiply(a, b):
    columns = list(zip(*b, strict=True))
    return [_transform(columns, row) for row in a]


def _relative(current, reference):
    """两组右手正交轴的相对世界旋转 current @ reference.T。"""
    if current == reference:
        return [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    return _multiply(current, list(zip(*reference, strict=True)))


def _angle(rotation):
    # 同时使用反对称部分和迹，在接近零度或半周时仍可分辨旋转差。
    a, b, c = rotation
    twice_sine = hypot(c[1] - b[2], a[2] - c[0], b[0] - a[1])
    twice_cosine = a[0] + b[1] + c[2] - 1
    return degrees(atan2(twice_sine, twice_cosine))


def _object_frame(world):
    scale, basis, issue = axes(world)
    if issue:
        raise QueryError("INVALID_TRANSFORM", "对象世界坐标系无法对齐", reason=issue)
    return [row[3] for row in world[:3]], basis, scale


def _motion(reference, current):
    origin, axes, scale = _object_frame(reference["world"])
    moved, new_axes, new_scale = _object_frame(current["world"])
    obj_rotation = _relative(new_axes, axes)
    obj_delta = _sub(moved, origin)
    root_rotation = _relative(current["rotation"], reference["rotation"])
    # 固定参考根点的对象局部坐标，单独测算对象旋转和缩放对偏心根骨的带动。
    offset = _sub(reference["root"], origin)
    new_offset = _transform(obj_rotation, offset, new_scale / scale)
    carried = [d + (x - y) for d, x, y in zip(obj_delta, new_offset, offset, strict=True)]
    pose = _sub(_sub(current["root"], reference["root"]), carried)
    return dict(axes=axes, scale=scale, object_delta=obj_delta, carried_delta=carried,
                pose_delta=pose, object_angle_deg=_angle(obj_rotation),
                pose_angle_deg=_angle(_relative(root_rotation, obj_rotation)), rotation=root_rotation)


def _displacement(src0, src1, dst0, dst1, alignment, scale, tolerance):
    source, target = _sub(src1, src0), _sub(dst1, dst0)
    expected = _transform(alignment, source, scale)
    error = dist(target, expected)
    return dict(source_delta=source, target_delta=target, expected_delta=expected, error=error,
                within_tolerance=error <= tolerance)


def _support(delta, tolerance):
    for label in ("source", "target"):
        x, y, z = delta[label + "_delta"]
        drift = hypot(x, y, z)
        delta[label + "_drift"] = drift
        delta[label + "_horizontal"] = hypot(x, y)
        delta[label + "_dz"] = z
        delta[label + "_planted"] = drift <= tolerance
    planted = delta["source_planted"]
    # 两个时刻只能判断端点漂移，无法证明中间时段一直着地。
    target_status = "PLANTED" if delta["target_planted"] else "TARGET_DRIFT"
    delta.update(status=target_status if planted else "SOURCE_MOVED",
                 target_sliding=planted and delta["target_horizontal"] > tolerance,
                 target_lifted=planted and delta["target_dz"] > tolerance,
                 target_dropped=planted and delta["target_dz"] < -tolerance)
    return delta


def compare(reference, current, tolerance):
    """按参考对象的世界轴和所选骨长比例对齐增量。距离按世界单位，旋转差另列角度。"""
    check_time()
    s0, s1 = reference["source"], current["source"]
    t0, t1 = reference["target"], current["target"]
    src, dst = _motion(s0, s1), _motion(t0, t1)
    alignment = _relative(dst["axes"], src["axes"])
    scale = reference["scale"] * dst["scale"] / src["scale"]
    if not isfinite(scale) or scale <= 0:
        raise QueryError("INVALID_TRANSFORM", "世界位移比例须为正有限数")

    root = _displacement(s0["root"], s1["root"], t0["root"], t1["root"], alignment, scale, tolerance)
    for label, motion in (("source", src), ("target", dst)):
        for key in ("object_delta", "carried_delta", "pose_delta", "object_angle_deg", "pose_angle_deg"):
            root[label + "_" + key] = motion[key]
        root[label + "_angle_deg"] = _angle(motion["rotation"])
    # A @ (S1 @ S0.T) @ A.T。使用相对旋转消除两端根骨参考朝向的固有差异。
    expected = _relative(_multiply(alignment, src["rotation"]), alignment)
    root["angle_error_deg"] = _angle(_relative(dst["rotation"], expected))

    supports = [s0["supports"], s1["supports"], t0["supports"], t1["supports"]]
    if len({len(points) for points in supports}) != 1:
        raise QueryError("SUPPORT_MISMATCH", "两端支撑点数量与参考样本不一致")
    rows = [_support(_displacement(*points, alignment, scale, tolerance), tolerance)
            for points in checked(zip(*supports, strict=True))]
    return dict(reference_frame=reference["frame"], frame=current["frame"], tolerance=tolerance,
                world_scale=scale, root=root, supports=rows)
