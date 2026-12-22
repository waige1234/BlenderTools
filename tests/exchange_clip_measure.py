"""独立片段实测。只用两端快照，在原始世界方向、实际米制下验收。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import asin, degrees, dist, hypot, isfinite
from pathlib import Path


_spec = spec_from_file_location("exchange_scaled", Path(__file__).with_name("exchange_scaled.py"))
_scaled = module_from_spec(_spec)
_spec.loader.exec_module(_scaled)
TOLERANCE = 2e-5


def _diagonal(sample):
    spans = [max(axis)-min(axis) for axis in zip(*sample["vertices"], strict=True)]
    value = _scaled._finite(hypot(*spans)*sample["scale"])
    if not value:
        raise ValueError("静止网格包围盒为空")
    return value


def _difference(a, b):
    return [x-y for x, y in zip(a, b, strict=True)]


def _unit(v):
    length = _scaled._finite(hypot(*v))
    if not length:
        raise ValueError("方向向量退化")
    return [x/length for x in v]


def _axis(sample):
    root = sample["bones"][0]
    return _unit(_difference(root["tail"], root["head"]))


def _lateral(sample, axis):
    # 以首点为原点，取垂直于根骨的横向分量。两端按固定顶点对应取同一条边。
    origin = sample["vertices"][0]
    result = []
    for point in sample["vertices"]:
        v = _difference(point, origin)
        dot = sum(x*y for x, y in zip(v, axis, strict=True))
        result.append(_difference(v, (dot*y for y in axis)))
    return result


def _angle(a, b):
    # 单位向量的弦长比小夹角的余弦更易分辨。
    return 2*asin(min(1., dist(a, b)/2))


def _direction(src, dst, mapping):
    left, right = _axis(src), _axis(dst)
    # 仅重排索引，不能在此缩放或旋转坐标。
    ordered = dict(dst, vertices=[dst["vertices"][mapping.index(i)] for i in range(len(src["vertices"]))])
    a, b = _lateral(src, left), _lateral(ordered, right)
    index = max(range(len(a)), key=lambda i: hypot(*a[i]))
    return max(_angle(left, right), _angle(_unit(a[index]), _unit(b[index])))


def _binding(report, owner):
    shape = owner == "SHAPE_KEYS"
    active = [i for i in report["items"] if i["kind"] == "ACTIVE" and i["owner_kind"] == owner]
    if len(active) != 1:
        return False, None
    row = active[0]
    valid = (report["action_total"] == report["active_total"] == 1
             and not row["disabled"] and not row["muted"] and bool(row["slot"])
             and row["slot"]["target_id_type"] == ("KEY" if shape else "OBJECT")
             and row["shape_curves" if shape else "curves"] > 0
             and row["shape_keys" if shape else "keys"] > 0)
    return valid, row["key_range"]


def _texture(data):
    images = data["texture"]
    rows = data["materials"]["items"]
    if len(images) != 1 or len(rows) != 1 or rows[0]["connection"] != "OUTPUT":
        return None
    image = images[0]
    if (image["size"] != [2, 2] or image["space"] != "sRGB" or len(image["pixels"]) != 16
            or image["connections"] != [["BSDF_PRINCIPLED", "Base Color"]]):
        return None
    return [_scaled._finite(x) for x in image["pixels"]]


def _measure(src, dst, start, end):
    a, b = src["snapshot"], dst["snapshot"]
    count = 2*(end-start)+1
    for sample in (a, b):
        rows = sample["samples"]
        if len(rows) != count or any(row["frame"] != start+i/2 for i, row in enumerate(rows)):
            raise ValueError("片段应按原帧号每半帧采样，包含首尾")
        if _scaled._finite(sample["fps"]) <= 0 or _scaled._finite(sample["fps_base"]) <= 0:
            raise ValueError("帧率无效")
        for weights in sample["weights"]:
            for value in weights.values():
                _scaled._finite(value)
    diff = _scaled.compare_scaled(a, b, tolerance=TOLERANCE)
    # physical 仅使用唯一静止参考确定顶点索引，误差本身不应用拟合矩阵。
    physical = diff["physical"]
    motion, rest = physical["all"], physical["rest"]
    source, received = _diagonal(a), _diagonal(b)
    ratio = _scaled._finite(received/source)
    angle = _direction(a, b, physical["mapping"]) if physical["matched"] else None
    rig, rig_range = _binding(dst["rig_clips"], "OBJECT")
    shape, shape_range = _binding(dst["mesh_clips"], "SHAPE_KEYS")
    source_texture = _texture(src)
    texture = source_texture is not None and source_texture == _texture(dst)
    issues = list(physical["issues"])
    if abs(a["fps"]/a["fps_base"]-b["fps"]/b["fps_base"]) > TOLERANCE:
        issues.append("FPS")
    if abs(ratio-1) > TOLERANCE or abs(source-received) > TOLERANCE:
        issues.append("SIZE")
    axes = diff["alignment"]["axes"]
    if angle is None or angle > TOLERANCE or axes != ["X", "Y", "Z"]:
        issues.append("DIRECTION")
    if not texture:
        issues.append("TEXTURE")
    for kind, bound, span in (("RIG", rig, rig_range), ("SHAPE", shape, shape_range)):
        if not bound:
            issues.append(kind+"_INACTIVE")
        if not span or len(span) != 2 or any(abs(_scaled._finite(t)-f) > TOLERANCE
                                             for t, f in zip(span, (start, end))):
            issues.append(kind+"_RANGE")
    peaks = {k: motion[k] for k in ("root", "head", "tail", "shape", "vertices")}
    for name, metric in rest.items():
        if not metric["count"] or metric["violations"]:
            issues.append("REST_"+name.upper())
    for name, metric in peaks.items():
        expected = count * (len(b["vertices"]) if name == "vertices" else 1)
        if metric["count"] != expected or metric["violations"]:
            issues.append("MOTION_"+name.upper())
    return dict(frames=count, subframes=end-start, tolerance=TOLERANCE,
                source_diagonal_m=source, received_diagonal_m=received, physical_ratio=ratio,
                direction_deg=degrees(angle) if angle is not None else None, axes=axes,
                root_max=motion["root"]["max"], head_max=motion["head"]["max"], tail_max=motion["tail"]["max"],
                shape_max=motion["shape"]["max"], skin_max=motion["vertices"]["max"],
                morph_max=rest["morph"]["max"], rest_max=rest["vertices"]["max"],
                uv_max=rest["uv"]["max"], weight_max=rest["weights"]["max"],
                texture=texture, rig_active=rig, shape_active=shape, rig_range=rig_range,
                shape_range=shape_range, issues=issues, peaks=peaks)


def verify_clip(src, dst, start, end, *, corrected=True):
    """核对合成角色片段。位置以米计，方向为两条静止方向的最大角差（度）。

    容差 2e-5 分别用于米、比例、弧度、形态系数、UV、权重、帧率与帧号。
    corrected=False 仍检查时间配对及数值有效性，但仅报告复读损耗。
    """
    if type(corrected) is not bool or type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段需有序整数首尾及布尔校正标记")
    try:
        result = _measure(src, dst, start, end)
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("片段读数缺失或无效") from exc
    if corrected and result["issues"]:
        raise RuntimeError("校正后片段不符 " + ", ".join(result["issues"]))
    return result
