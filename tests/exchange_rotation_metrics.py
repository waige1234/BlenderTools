"""八倍交换片段的等角速率参考和 1/256 源帧独立复读。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import pi, sin
from pathlib import Path


def _helper(name):
    spec = spec_from_file_location(name, Path(__file__).with_name(name+".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_variant = _helper("exchange_variant_metrics")
_fixture = _helper("blender_interval_axes")
_clip = _variant._clip
TOLERANCE = _variant.TOLERANCE
TICKS = 256
TOLERANCES = {"base": None, "5e-3": .005, "1e-3": .001, "1e-4": .0001, "2e-5": .00002, "1e-5": .00001}
_STEP = TICKS//8


def _axis(row, name):
    bone = row["pose"][name]
    return _clip._unit(_clip._difference(bone["tail"], bone["head"]))


def validate_source(case, snapshot):
    """逐点验算源骨端与蒙皮，再仅用每段两端的源方向预测内部读数。

    样例的叶骨垂直于各自的固定旋转轴，根骨只平移，可用单位方向的短弧检验
    等角速度。这个对照无法识别沿骨长轴的扭转。count 计内部时刻，每时刻测三骨。
    """
    _fixture.validate_source(case, snapshot, ticks=TICKS)
    rows = snapshot["samples"]
    peak = dict(max_rad=-1.)
    count = 0
    for i in range(0, len(rows)-1, _STEP):
        for name in ("Root", "Tip", "Side"):
            axes = [_axis(row, name) for row in rows[i:i+_STEP+1]]
            a, b = axes[0], axes[-1]
            angle = _clip._angle(a, b)
            if pi-angle <= TOLERANCE:
                raise ValueError("源端相邻方向相反，最短弧不唯一")
            for j, actual in enumerate(axes[1:-1], 1):
                t = j/_STEP
                # 分母 sin(angle) 由归一化消去，重合方向直接取首向量。
                left, right = sin((1-t)*angle), sin(t*angle)
                expected = _clip._unit([left*x+right*y for x, y in zip(a, b, strict=True)]) if angle else a
                error = _clip._angle(actual, expected)
                if error > peak["max_rad"]:
                    peak = dict(max_rad=error, bone=name, frame=rows[i+j]["frame"])
        count += _STEP-1
    if peak["max_rad"] > TOLERANCE:
        raise ValueError("源方向与八倍网格最短弧等角速率参考不符")
    return dict(count=count, **peak)


def rotation_metrics(src, dst, start, end):
    """按源帧和接收帧配对，原八倍键、全部键间和原间隔中点分组。

    common 固定排除 64 倍网格，保留最多三层二分加密后都在键间的时刻。
    """
    if type(start) is not int or type(end) is not int or start >= end:
        raise ValueError("片段须使用递增整数首尾")
    try:
        rows = dst["snapshot"]["samples"]
        size = (end-start)*TICKS+1
        if len(rows) != size or any("received_frame" not in row for row in rows):
            raise ValueError("接收端须保留完整的 1/256 源帧实际读数")
        subsets = dict(on_grid=range(0, size, _STEP),
                       between=[i for i in range(size) if i % _STEP],
                       midpoint=range(_STEP//2, size, _STEP),
                       common=[i for i in range(size) if i % (TICKS//64)])
        return _variant._compare(src, dst, start, end, ticks=TICKS, subsets=subsets)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("片段读数缺失或无效") from exc
