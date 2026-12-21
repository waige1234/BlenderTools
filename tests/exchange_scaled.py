"""独立交换样本的原始读数、物理距离和静止对齐残差。仅用数值快照。"""

from importlib.util import module_from_spec, spec_from_file_location
from itertools import permutations, product
from math import dist, hypot, isfinite, prod
from pathlib import Path


# 运行器按路径加载测试辅助文件，不假设 tests 已在 sys.path。
_spec = spec_from_file_location("exchange_compare", Path(__file__).with_name("exchange_compare.py"))
_base = module_from_spec(_spec)
_spec.loader.exec_module(_base)


def _finite(x):
    if type(x) not in (int, float) or not isfinite(x):
        raise ValueError("expected finite number")
    return x


def _validate(snapshot):
    if _finite(snapshot["scale"]) <= 0:
        raise ValueError("expected positive scale")

    def point(v):
        if len(v) != 3:
            raise ValueError("expected world XYZ")
        for x in v:
            _finite(x)

    for v in snapshot["vertices"]:
        point(v)
    if snapshot["morph"] is not None:
        for v in snapshot["morph"]:
            point(v)
    for b in snapshot["bones"]:
        point(b["head"])
        point(b["tail"])
    for row in snapshot["samples"]:
        _finite(row["frame"])
        if row["shape"] is not None:
            _finite(row["shape"])
        for k in ("root", "head", "tail"):
            point(row[k])
        for v in row["vertices"]:
            point(v)


def _axis_maps():
    # 既保留旋转也识别反射。不能强制套用某种格式的默认轴向。
    for p in permutations(range(3)):
        inversions = sum(p[i] > p[j] for i in range(3) for j in range(i+1, 3))
        for s in product((1, -1), repeat=3):
            axes = [("-" if sign < 0 else "") + "XYZ"[i] for i, sign in zip(p, s)]
            yield axes, (-1)**inversions * prod(s) < 0


def _convert(point, factor, axes):
    return [point["XYZ".index(axis[-1])] * (-factor if axis.startswith("-") else factor)
            for axis in axes]


def _fit(src, dst, tolerance):
    # 以世界原点为基准。最大半径不随顶点重排或面角拆点改变。只接受全覆盖且唯一的匹配。
    results = []
    a, b = (max((hypot(*v) for v in points), default=0.) for points in (src, dst))
    if a and b:
        observed = _finite(b/a)
        if not observed:
            raise ValueError("scale underflow")
        for axes, reflected in _axis_maps():
            issues = []
            _base._map(src, [_convert(v, 1/observed, axes) for v in dst], tolerance, issues)
            if not issues:
                results.append((axes, reflected, observed))
    return results


def _transform(snapshot, factor, axes="XYZ"):
    def transform(v):
        return _convert(v, factor, axes)

    def points(row):
        return [transform(v) for v in row["vertices"]]

    return dict(snapshot, vertices=points(snapshot),
                morph=None if snapshot["morph"] is None else [transform(v) for v in snapshot["morph"]],
                bones=[dict(b, head=transform(b["head"]), tail=transform(b["tail"])) for b in snapshot["bones"]],
                samples=[dict(s, root=transform(s["root"]), head=transform(s["head"]), tail=transform(s["tail"]),
                              vertices=points(s)) for s in snapshot["samples"]])


def _report(a, b, tolerance, reference=None):
    # compare 只用基本网格求映射。三种读数共用同一对静止参考，真实位置误差另算。
    x, y = reference if reference else (a, b)
    out = _base.compare(dict(a, vertices=x["vertices"]), dict(b, vertices=y["vertices"]), tolerance=tolerance)
    mapping = out["mapping"] if out["matched"] else []
    if reference:
        out["rest"]["vertices"] = _base._stats(
            ((i, dist(a["vertices"][i], b["vertices"][j])) for j, i in enumerate(mapping)), tolerance)
    left, right = a["morph"], b["morph"]
    if left is None or right is None:
        out["issues"].append("MISSING_MORPH")
        mapping = []
    elif len(left) != len(a["vertices"]) or len(right) != len(b["vertices"]):
        out["issues"].append("MORPH_VERTEX_COUNT")
        mapping = []
    out["rest"]["morph"] = _base._stats(((i, dist(left[i], right[j])) for j, i in enumerate(mapping)), tolerance)

    groups = dict(all=[], integer=[], subframe=[])
    for x, y in zip(a["samples"], b["samples"], strict=True):
        if x["shape"] is None or y["shape"] is None:
            continue
        pair = None, abs(x["shape"]-y["shape"]), x["frame"], y["frame"]
        groups["all"].append(pair)
        groups["integer" if float(x["frame"]).is_integer() else "subframe"].append(pair)
    if len(groups["all"]) != len(a["samples"]):
        out["issues"].append("MISSING_SHAPE")
    for name, rows in groups.items():
        out[name]["shape"] = _base._stats(rows, tolerance, timed=True)
    return out


def compare_scaled(src, dst, *, tolerance=2e-5):
    """返回 raw（原 BU 数值）、physical（米）和 aligned（源 BU）三组误差。

    observed_scale 是复读 BU 与源 BU 的比，physical_ratio 为对应的实际长度比。
    axes 依次指定用复读的哪些有向分量恢复源 XYZ。只允许以原点为中心的等比缩放与
    轴交换、反向。静止网格无法唯一判定时不生成 aligned，另两组仍按各自静止位置比较。
    shape 是各时刻的单个形态键系数，morph 是其世界空间目标点。缺失时不以零补齐。
    """
    if _finite(tolerance) < 0:
        raise ValueError("expected non-negative tolerance")
    for snapshot in (src, dst):
        _validate(snapshot)
    expected = _finite(src["scale"]/dst["scale"])
    if not expected:
        raise ValueError("unit ratio underflow")
    fits = _fit(src["vertices"], dst["vertices"], tolerance)
    alignment = dict(expected_scale=expected, observed_scale=None, physical_ratio=None,
                     axes=None, reflected=None, candidates=len(fits))
    reference = aligned = None
    if len(fits) == 1:
        axes, reflected, observed = fits[0]
        alignment.update(axes=axes, reflected=reflected, observed_scale=observed,
                         physical_ratio=_finite(observed/expected))
        reference = src, _transform(dst, 1/observed, axes)
        aligned = _report(*reference, tolerance)
    return dict(alignment=alignment, aligned=aligned, raw=_report(src, dst, tolerance, reference),
                physical=_report(_transform(src, src["scale"]), _transform(dst, dst["scale"]),
                                 tolerance, reference))
