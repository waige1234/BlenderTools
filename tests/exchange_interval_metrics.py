"""用共同的三十二分之一帧读数分别检查导出采样点和键间损耗。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import atan2, cos, dist, pi, sin
from pathlib import Path


_spec = spec_from_file_location("exchange_variant_metrics", Path(__file__).with_name("exchange_variant_metrics.py"))
_variant = module_from_spec(_spec)
_spec.loader.exec_module(_variant)
TOLERANCE = _variant.TOLERANCE
TICKS = 32


def interval_metrics(src, dst, start, end, n):
    """按源帧 f 与接收端实际 received_frame 配对。位置和长度用米，方向用弧度，时间用秒。

    on_grid 含片段首尾。between 是其补集，midpoint 是每个采样区间的中点。
    common 排除八倍网格，取四档均未采样的相同时刻。quarter_grid 对照上批的四分之一帧读数。
    """
    if type(n) is not int or n not in (1, 2, 4, 8):
        raise ValueError("采样倍率须为 1、2、4 或 8")
    if type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段须使用递增整数首尾")
    try:
        rows = dst["snapshot"]["samples"]
        if len(rows) != TICKS*(end-start)+1 or any("received_frame" not in row for row in rows):
            raise ValueError("接收端须保留完整的三十二分之一帧实际读数")
        # 用整数序号分类，避免接收时钟的单精度舍入改变所属区间。
        step = TICKS//n
        subsets = dict(on_grid=range(0, len(rows), step),
                       quarter_grid=range(0, len(rows), TICKS//4),
                       between=[i for i in range(len(rows)) if i % step],
                       midpoint=range(step//2, len(rows), step),
                       common=[i for i in range(len(rows)) if i % (TICKS//8)])
        return _variant._compare(src, dst, start, end, ticks=TICKS, subsets=subsets)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("片段读数缺失或无效") from exc


def _plane(rest, samples):
    """仅用源静止方向和八倍网格上的方向建立固定旋转平面。"""
    def dot(a, b):
        return sum(x*y for x, y in zip(a, b, strict=True))

    origin = rest["Tip"]["axis"]
    guide = min((s["pose"]["Tip"]["axis"] for s in samples[::4]), key=lambda u: abs(dot(origin, u)))
    projection = [v*dot(guide, origin) for v in origin]
    if dist(guide, projection) <= TOLERANCE:
        raise ValueError("源端旋转平面不确定")
    tangent = _variant._clip._unit(_variant._clip._difference(guide, projection))

    def direction(angle):
        return [x*cos(angle)+y*sin(angle) for x, y in zip(origin, tangent, strict=True)]

    angles = []
    for sample in samples:
        root, tip = (sample["pose"][key] for key in ("Root", "Tip"))
        angle = atan2(dot(tip["axis"], tangent), dot(tip["axis"], origin))
        if (_variant._clip._angle(root["axis"], rest["Root"]["axis"]) > TOLERANCE
                or abs(root["length"]/rest["Root"]["length"]-1) > TOLERANCE
                or dist(root["tail"], tip["head"]) > TOLERANCE
                or abs(tip["length"]/rest["Tip"]["length"]-1) > TOLERANCE
                or _variant._clip._angle(tip["axis"], direction(angle)) > TOLERANCE):
            raise ValueError("源端不满足根平移、固定骨长与叶骨单轴转动假设")
        angles.append(angle)
    return angles, direction


def _residuals(rows):
    def peak(group):
        error, frame, received = max(group, key=lambda r: r[0])
        return dict(max=error, frame=frame, received_frame=received, count=len(group))

    return dict(peak(rows), quarters={key: peak(rows[j::3]) for j, key in enumerate(("1/4", "1/2", "3/4"))})


def rotation_models(src, dst, start, end):
    """八倍网格三骨样例的 Tip 世界方向残差（弧度），独立于实测误差与通过标志。

    source_slerp 核实源端在每个短弧上等角速度运动。slerp、nlerp 将两种预测分别与
    接收端实际方向比较。只用方向无法观察绕骨长轴的扭转，也不能证明软件采用某种算法。
    """
    if type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段须使用递增整数首尾")
    try:
        a, fps, rest = _variant._prepare(src, start, end, False, TICKS)
        b, rate, _ = _variant._prepare(dst, start, end, True, TICKS)
        parents = dict(Root=None, Tip="Root", Side="Root")
        if any({bone["name"]: bone["parent"] for bone in s["bones"]} != parents for s in (a, b)):
            raise ValueError("旋转诊断仅支持指定的三骨样例")
        x, y = a["samples"], b["samples"]
        if any(abs(p["frame"]/fps-q["received_frame"]/rate) > 1e-7 for p, q in zip(x, y, strict=True)):
            raise ValueError("旋转诊断要求按同一绝对秒取样")
        angles, direction = _plane(rest, x)
        readings = dict(source_slerp=[], slerp=[], nlerp=[])
        for i in range(0, len(x)-1, 4):
            delta = angles[i+4]-angles[i]
            turn = atan2(sin(delta), cos(delta))
            if pi-abs(turn) <= TOLERANCE:
                raise ValueError("相邻键方向相反，最短弧不唯一")
            for j in (1, 2, 3):
                t = j/4
                p, q = x[i+j], y[i+j]
                times = p["frame"], q["frame"]
                slerp = direction(angles[i]+t*turn)
                # 固定轴下，相对四元数为 (cos(turn/2), sin(turn/2))。
                # 从单位元线性混合后归一化不改变半角，直接用 atan2 取回转角。
                nlerp = direction(angles[i]+2*atan2(t*sin(turn/2), 1-t+t*cos(turn/2)))
                actual = q["pose"]["Tip"]["axis"]
                readings["source_slerp"].append((_variant._clip._angle(p["pose"]["Tip"]["axis"], slerp), *times))
                readings["slerp"].append((_variant._clip._angle(actual, slerp), *times))
                readings["nlerp"].append((_variant._clip._angle(actual, nlerp), *times))
        result = {key: _residuals(rows) for key, rows in readings.items()}
        if result["source_slerp"]["max"] > TOLERANCE:
            raise ValueError("源端方向与八倍区间的等角速度预测不符")
        return result
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("旋转诊断读数缺失或无效") from exc
