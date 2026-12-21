"""重定向两端的精确名称、坐标系和可跨调用传递的只读参考样本。"""

from math import fsum, hypot, isclose, isfinite

from ._core import checked
from ._plans import _validate_uid, digest
from ._queries import _invalid


def _bone(key, value):
    if type(value) is not str or not value.strip() or "\0" in value:
        _invalid(key, "须为非空的精确骨名")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        _invalid(key, "骨名须可编码为 UTF-8")
    return value


def validate(source_uid, target_uid, mapping, root, supports, scale_bone):
    _validate_uid("source_uid", source_uid)
    _validate_uid("target_uid", target_uid)
    if source_uid == target_uid:
        _invalid("target_uid", "源与目标应为两个不同骨架对象")
    _bone("root", root)
    if scale_bone is not None:
        _bone("scale_bone", scale_bone)
    pairs = None
    if mapping is not None:
        if type(mapping) not in (list, tuple) or not mapping:
            _invalid("mapping", "须为非空映射列表，省略时精确同名匹配")
        pairs = []
        for pair in checked(mapping):
            if type(pair) is not dict or set(pair) != {"source", "target"}:
                _invalid("mapping", "每项须指定 source 和 target 骨名")
            pairs.append({k: _bone("mapping", pair[k]) for k in ("source", "target")})
    if type(supports) not in (list, tuple) or len(supports) > 32:
        _invalid("supports", "最多指定 32 个源骨支撑点")
    points = []
    for item in checked(supports):
        if type(item) is not dict or set(item) != {"bone", "point"}:
            _invalid("supports", "每项须指定 bone 和 point")
        if type(item["point"]) is not str or item["point"] not in ("HEAD", "TAIL") or item in points:
            _invalid("supports", "point 须为 HEAD 或 TAIL，不可重复指定同一支撑点")
        points.append(dict(bone=_bone("supports", item["bone"]), point=item["point"]))
    return dict(source_uid=source_uid, target_uid=target_uid, mapping=pairs, root=root,
                scale_bone=scale_bone, supports=points)


def axes(matrix):
    """验证等比、正交、右手的三轴。返回尺度和按行排列的单位旋转，异常时不猜测朝向。"""
    cols = [tuple(matrix[r][c] for r in range(3)) for c in range(3)]
    lengths = [hypot(*c) for c in cols]
    if not all(isfinite(n) and n > 1e-10 for n in lengths):
        return None, None, "SINGULAR_TRANSFORM"
    if not all(isclose(n, lengths[0], rel_tol=1e-5) for n in lengths):
        return None, None, "NON_UNIFORM_TRANSFORM"
    x, y, z = units = [[a / n for a in col] for col, n in zip(cols, lengths)]
    if any(abs(sum(a*b for a, b in zip(u, v))) > 1e-5 for u, v in ((x, y), (x, z), (y, z))):
        return None, None, "SHEAR"
    cross = (x[1]*y[2] - x[2]*y[1], x[2]*y[0] - x[0]*y[2], x[0]*y[1] - x[1]*y[0])
    if sum(a*b for a, b in zip(cross, z)) < 0:
        return None, None, "MIRRORED_TRANSFORM"
    return fsum(lengths) / 3, [list(row) for row in zip(*units)], None


def _number(value):
    if type(value) not in (int, float) or not -1e100 <= value <= 1e100:
        _invalid("reference", "样本只接受有限且在可测范围内的数字")
    # JSON 客户端可能把 1.0 写成 1 或把 -0.0 写成 0。
    return float(value) if value else 0.0


def _vector(value, size=3):
    if type(value) is not list or len(value) != size:
        _invalid("reference", "参考样本向量维度不符")
    return [_number(x) for x in value]


def _matrix(value, size):
    if type(value) is not list or len(value) != size:
        _invalid("reference", "参考样本矩阵维度不符")
    result = [_vector(row, size) for row in value]
    scale, _, issue = axes(result)
    if (issue or (size == 3 and abs(scale - 1) > 1e-5)
            or (size == 4 and result[3] != [0, 0, 0, 1])):
        _invalid("reference", "参考样本坐标系不符")
    return result


def _end(value, count):
    if type(value) is not dict or set(value) != {"world", "root", "rotation", "supports"}:
        _invalid("reference", "缺少对象、根骨或支撑点读数")
    if type(value["supports"]) is not list or len(value["supports"]) != count:
        _invalid("reference", "参考支撑点数量不符")
    return dict(world=_matrix(value["world"], 4), root=_vector(value["root"]),
                rotation=_matrix(value["rotation"], 3), supports=[_vector(v) for v in value["supports"]])


def sample(binding_id, frame, scale, source, target, count):
    """只保存本次所需的点和坐标系。摘要用于发现样本误改，不是授权凭据。"""
    result = dict(binding_id=binding_id, frame=_number(frame), scale=_number(scale),
                  source=_end(source, count), target=_end(target, count))
    return dict(result, sample_id=digest(result))


def validate_reference(value, count):
    if value is None:
        return None
    keys = {"sample_id", "binding_id", "frame", "scale", "source", "target"}
    if (type(value) is not dict or set(value) != keys or type(value["binding_id"]) is not str
            or len(value["binding_id"]) != 64 or type(value["sample_id"]) is not str):
        _invalid("reference", "请传入 retarget_motion 的完整 data.sample")
    frozen = sample(value["binding_id"], value["frame"], value["scale"], value["source"], value["target"], count)
    if frozen["scale"] <= 0 or frozen["sample_id"] != value["sample_id"]:
        _invalid("reference", "参考样本已改变，请重新取样")
    return frozen
