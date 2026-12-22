"""独立动作片段的逐骨误差。按源场景帧分组，保留接收端实际采样时刻。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import dist, hypot
from pathlib import Path


_spec = spec_from_file_location("exchange_clip_measure", Path(__file__).with_name("exchange_clip_measure.py"))
_clip = module_from_spec(_spec)
_spec.loader.exec_module(_clip)
_scaled = _clip._scaled
_finite = _scaled._finite
TOLERANCE = _clip.TOLERANCE


def _bone(bone, scale):
    def point(key):
        if len(bone[key]) != 3:
            raise ValueError("骨端须为世界 XYZ")
        return [_finite(_finite(x)*scale) for x in bone[key]]

    head, tail = point("head"), point("tail")
    vector = _clip._difference(tail, head)
    return dict(head=head, tail=tail, length=hypot(*vector), axis=_clip._unit(vector))


def _errors(a, b):
    # 骨长重建可能只改变骨尾。另测两条单位方向向量的夹角，不用相同长度替换实际读数。
    return dict(head=dist(a["head"], b["head"]), tail=dist(a["tail"], b["tail"]),
                length=abs(a["length"]-b["length"]), direction=_clip._angle(a["axis"], b["axis"]))


def _prepare(data, start, end, received, ticks=4, *, source_times=None):
    snap = data["snapshot"]
    if any(_finite(snap[k]) <= 0 for k in ("fps", "fps_base", "scale")):
        raise ValueError("帧率、基数和单位比例必须为正")
    fps = _finite(snap["fps"]/snap["fps_base"])
    bones = {b["name"]: _bone(b, snap["scale"]) for b in snap["bones"]}
    if not {"Root", "Tip"} <= bones.keys() or len(bones) != len(snap["bones"]):
        raise ValueError("缺少 Root、Tip 或骨名重复")
    n = len(snap["vertices"])
    if not n or len(snap["weights"]) != n or len(snap["morph"]) != n:
        raise ValueError("缺少顶点、形态目标或逐点权重")
    for weights in snap["weights"]:
        for value in weights.values():
            _finite(value)
    for face in snap["uv"]:
        for uv in face:
            if len(uv) != 2:
                raise ValueError("无效 UV")
            for value in uv:
                _finite(value)
    rows = snap["samples"]
    if len(rows) != (len(source_times) if source_times is not None else ticks*(end-start)+1):
        raise ValueError("片段须按指定网格采样且包含首尾")
    samples = []
    for i, row in enumerate(rows):
        t = _finite(row["frame"])
        expected = source_times[i] if source_times is not None else start+i/ticks
        if t != expected or row["pose"].keys() != bones.keys() or len(row["vertices"]) != n:
            raise ValueError("帧序、逐骨姿势或求值点数不符")
        if received:
            t = _finite(row.get("received_frame", t))
            if samples and t <= samples[-1]["frame"]:
                raise ValueError("接收采样时刻须递增")
        _finite(row["shape"])
        pose = {name: _bone(b, snap["scale"]) for name, b in row["pose"].items()}
        for key, name, end_name in (("root", "Root", "head"), ("head", "Tip", "head"), ("tail", "Tip", "tail")):
            if dist(row[key], row["pose"][name][end_name]) > 1e-6:
                raise ValueError("主链与逐骨读数不一致")
        samples.append(dict(row, frame=t, pose=pose))
    return dict(snap, samples=samples), fps, bones


def _stats(rows):
    return _scaled._base._stats(rows, TOLERANCE, timed=True)


def _group(rows, physical, names):
    peaks = dict(root=physical["root"], shape=physical["shape"], skin=physical["vertices"],
                 travel=_stats((None, r["travel"], r["frame"], r["received_frame"]) for r in rows))
    bones = {name: {} for name in names}
    for key in ("head", "tail", "length", "direction"):
        readings = [(name, r["bones"][name][key], r["frame"], r["received_frame"])
                    for r in rows for name in names]
        peaks[key] = _stats(readings)
        for name in names:
            stat = _stats(x for x in readings if x[0] == name)
            bones[name][key+"_max"] = stat["max"]
            bones[name].setdefault("peaks", {})[key] = stat
    maxima = {key+"_max": stat["max"] for key, stat in peaks.items()}
    return dict(frames=len(rows), peaks=peaks, bones=bones, **maxima)


def _compare(src, dst, start, end, *, ticks=4, subsets=None, source_times=None):
    if source_times is not None:
        if (len(source_times) < 2 or source_times[0] != start or source_times[-1] != end
                or any(_finite(x) >= _finite(y) for x, y in zip(source_times, source_times[1:]))):
            raise ValueError("局部探测时刻须递增且包含片段首尾")
    a, fps, left = _prepare(src, start, end, False, ticks, source_times=source_times)
    b, received_fps, right = _prepare(dst, start, end, True, ticks, source_times=source_times)
    if left.keys() != right.keys():
        raise ValueError("两端骨名不一致，不能猜测分支对应关系")
    # 只沿用静止顶点对应和物理坐标结果，不能对运动再拟合轴向或缩放。
    physical = _scaled.compare_scaled(a, b, tolerance=TOLERANCE)["physical"]
    static = physical["rest"]
    issues = list(physical["issues"])
    rest = {}
    for name in left:
        errors = _errors(left[name], right[name])
        rest[name] = dict(source_length=left[name]["length"], received_length=right[name]["length"],
                          **{k+"_error": _finite(v) for k, v in errors.items()})
        if errors["direction"] > TOLERANCE:
            issues.append("REST_DIRECTION")
    for key, stat in static.items():
        if not stat["count"] or stat["violations"]:
            issues.append("REST_"+key.upper())

    rows = []
    # 所有组的位移都从本片首帧计算。以首个子帧为原点会掩盖首个子帧的偏移。
    x0, y0 = (s["samples"][0]["pose"]["Root"]["head"] for s in (a, b))
    for x, y in zip(a["samples"], b["samples"], strict=True):
        px, py = x["pose"], y["pose"]
        travel = dist(_clip._difference(px["Root"]["head"], x0), _clip._difference(py["Root"]["head"], y0))
        rows.append(dict(frame=x["frame"], received_frame=y["frame"], travel=travel,
                         bones={name: _errors(px[name], py[name]) for name in left}))
    # 局部探测会改变后续整帧在列表中的下标，须和物理坐标比较一样按源帧号分组。
    groups = dict(all=_group(rows, physical["all"], left),
                  integer=_group([r for r in rows if r["frame"] % 1 == 0], physical["integer"], left),
                  fractional=_group([r for r in rows if r["frame"] % 1], physical["subframe"], left))
    if subsets:
        # 各子集复用整段的静止顶点对应和上述逐骨、位移读数，不再单独拟合或改变时间原点。
        points = [_scaled._transform(s, s["scale"])["samples"] for s in (a, b)]
        mapping = physical["mapping"] if physical["matched"] else []
        for name, indices in subsets.items():
            pairs = [(points[0][i], points[1][i]) for i in indices]
            subset = _scaled._base._measure(pairs, mapping, TOLERANCE)
            subset["shape"] = _stats((None, abs(x["shape"]-y["shape"]), x["frame"], y["frame"])
                                     for x, y in pairs)
            groups[name] = _group([rows[i] for i in indices], subset, left)
    for key, stat in groups["all"]["peaks"].items():
        if not stat["count"] or stat["violations"]:
            issues.append("MOTION_"+key.upper())

    time_max = _finite(max(abs(r["frame"]/fps-r["received_frame"]/received_fps) for r in rows))
    if abs(fps-received_fps) > TOLERANCE:
        issues.append("FPS")
    if time_max > TOLERANCE:
        issues.append("SAMPLE_TIME")
    expected = [_finite(t*received_fps/fps) for t in (start, end)]
    bindings = {}
    for key, owner in (("rig", "OBJECT"), ("shape", "SHAPE_KEYS")):
        active, span = _clip._binding(dst["rig_clips" if key == "rig" else "mesh_clips"], owner)
        if not active:
            issues.append(key.upper()+"_INACTIVE")
        if span is not None:
            span = [_finite(t) for t in span]
        if not span or len(span) != 2 or any(abs(t-f) > TOLERANCE for t, f in zip(span, expected)):
            issues.append(key.upper()+"_RANGE")
        bindings[key+"_active"], bindings[key+"_range"] = active, span
    tex = _clip._texture(src)
    texture = tex is not None and tex == _clip._texture(dst)
    if not texture:
        issues.append("TEXTURE")
    return dict(tolerance=TOLERANCE, issues=list(dict.fromkeys(issues)), fps=fps, received_fps=received_fps,
                time_max=time_max, expected_range=expected, texture=texture, rest=rest, mapping=physical["mapping"],
                weight_max=static["weights"]["max"], uv_max=static["uv"]["max"],
                rest_max=static["vertices"]["max"], morph_max=static["morph"]["max"], **bindings, **groups)


def variant_metrics(src, dst, start, end):
    """比较同一片段源、接收端的场景时间和求值结果。异常读数拒绝，实测损耗列入 issues。

    frame 为源场景帧号，接收端可另传 received_frame。时间用秒、方向用弧度，位置和长度
    用米。组内 peaks 记录误差最大值的源帧、接收帧、骨名或源点号及超限次数。
    """
    if type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段须使用递增整数首尾")
    try:
        return _compare(src, dst, start, end)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("片段读数缺失或无效") from exc
