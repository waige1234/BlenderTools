"""离线核对八倍样本的原键、校时键和自适应插入的 Tip 四元数。"""

from bisect import bisect_left
from math import atan2, cos, dist, hypot, isfinite, sin
from struct import pack, unpack


_TIP = tuple(("rig", 'pose.bones["Tip"].rotation_quaternion', i) for i in range(4))


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _single(value):
    return unpack("f", pack("f", value))[0]


def _curves(rows):
    curves = {}
    for row in rows:
        owner, path, index = row["owner"], row["path"], row["index"]
        key = owner, path, index
        _check(owner in ("rig", "shape") and type(path) is str and path
               and type(index) is int and index >= 0 and key not in curves, "通道身份错误或重复")
        points = curves[key] = {}
        last = -1
        for frame, value, interpolation in row["keys"]:
            _check(all(type(v) in (int, float) and isfinite(v) for v in (frame, value))
                   and frame > last and interpolation == "LINEAR", "原键或新增键读数异常")
            points[frame] = value
            last = frame
    _check(set(_TIP) <= curves.keys() and any(owner == "shape" for owner, _, _ in curves), "缺少 Tip 分量或形态通道")
    return curves


def _quaternion(curves, frame, tolerance):
    q = [curves[channel][frame] for channel in _TIP]
    length = hypot(*q)
    _check(abs(length-1) <= tolerance, "Tip 四元数未归一化")
    return tuple(x/length for x in q)


def _error(a, b, actual, t):
    # 在左端四元数和与其正交的单位切向构成的平面内转动。保留原符号，
    # 翻转新增键虽不改变该键的单帧姿势，仍会改变两侧的分量插值。
    dot = sum(x*y for x, y in zip(a, b))
    _check(dot > 1e-7, "原段的短弧方向不确定")
    tangent = [y-dot*x for x, y in zip(a, b)]
    length = hypot(*tangent)
    turn = t*atan2(length, dot)
    expected = [cos(turn)*x+sin(turn)*v/length for x, v in zip(a, tangent)] if length else a
    return 4*atan2(dist(actual, expected), hypot(*(x+y for x, y in zip(actual, expected))))


def _verify(original, base, current, timing):
    total = sum(map(len, original.values()))
    _check(original.keys() == base.keys() == current.keys() and len(original) == timing["curves"]
           and timing["keys"] == total and timing["count"] == 65, "通道或原键计数与计划不符")
    target = [_single(timing["target_range"][0]+i*timing["target_step"]) for i in range(65)]
    received = [timing["received_range"][0]+i*timing["received_step"] for i in range(65)]
    _check(received[1] > received[0] and abs(received[-1]-timing["received_range"][1]) < 1e-8
           and target[-1] == _single(timing["target_range"][1]), "校时时钟或边界异常")
    _check(all(original[key].keys() == original[_TIP[0]].keys() for key in _TIP), "原四元数键未同步")
    extra = current[_TIP[0]].keys()-base[_TIP[0]].keys()
    for key, rows in original.items():
        before, after = base[key], current[key]
        _check(len(rows) == 65 and all(abs(f-t) <= max(2e-5, t*5e-7) for f, t in zip(rows, received))
               and list(before) == target and list(rows.values()) == list(before.values()), "原键校时或原值异常")
        _check(before.items() <= after.items(), "校时后原键发生变化")
        _check(after.keys()-before.keys() == (extra if key in _TIP else set()), "四轴不同步或非目标通道新增键")
    added = sum(map(len, current.values()))-total
    stats = timing.get("rotation", dict(inserted=0, scalar_keys=0))
    _check(type(stats["inserted"]) is int and type(stats["scalar_keys"]) is int
           and stats["inserted"] == len(extra) and stats["scalar_keys"] == added == 4*len(extra),
           "新增时刻或标量键数不符")

    # 按实际写入的单精度帧在相邻原键之间定位。三层二分最多将每个 1/8 帧等分为八份。
    reference = [_quaternion(base, frame, 1e-5) for frame in target]
    peak = 0.
    slots = set()
    depth = 0
    for frame in sorted(extra):
        i = bisect_left(target, frame)
        _check(0 < i < len(target), "新增键越过片段边界")
        t = (frame-target[i-1])/(target[i]-target[i-1])
        j = round(8*t)
        _check(0 < j < 8 and abs(t-j/8) <= 3e-5 and (i, j) not in slots, "新增键偏离 1/64 源帧网格")
        slots.add((i, j))
        depth = max(depth, 3 if j % 2 else 2 if j != 4 else 1)
        actual = _quaternion(current, frame, 1e-7)
        peak = max(peak, _error(reference[i-1], reference[i], actual, t))
    _check(peak <= 2e-7, "新增四元数与实际时刻的 SLERP 不符")
    # 二分产生的四分点必须有中点，八分点也必须保留所在半段的四分点。
    parents = {1: 2, 2: 4, 3: 2, 5: 6, 6: 4, 7: 6}
    _check(all(j == 4 or (i, parents[j]) in slots for i, j in slots)
           and stats.get("depth", depth) == depth, "新增键缺少父级中点或分层计数不符")
    return dict(inserted=len(extra), scalar_keys=added, max_rad=peak, original=total)


def verify_keys(original_keys, base_keys, keys, timing):
    """核准三份活动槽标量读数。original 和 scalar_keys 分别为原键数和新增标量键数。"""
    try:
        return _verify(_curves(original_keys), _curves(base_keys), _curves(keys), timing)
    except (KeyError, IndexError, TypeError, ArithmeticError, AttributeError) as exc:
        raise ValueError("校时或旋转键记录缺失、无效") from exc
