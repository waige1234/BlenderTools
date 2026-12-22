"""按最终补采清单检查邻键。源端交付前和接收副本写入前共用同一个时钟模型。"""

from ._clip_timing import NEAR, NEAR_FRACTION, ROUNDING_FRACTION, half_ulp
from ._core import checked
from ._keyframe_values import _EPS, _single


def review(start, source, target, samples):
    """只看新增时刻，不展开整段。调用方已核准递增的八倍网格外补采。"""
    origin, step = start/source*target, target/(source*8)
    rows = []
    for sample in checked(samples):
        t = sample["frame"]
        requested = t/source*target
        rows.append((t, int((t-start)*8), requested, _single(requested)))

    warnings = set()
    examples = []
    narrow = rounding = precision = 0
    for i, (t, slot, requested, stored) in enumerate(checked(rows)):
        # 同一格内的多个补采会互相缩小插值区间。跨格时只需比较保留的网格键。
        left = rows[i-1][3] if i and rows[i-1][1] == slot else _single(origin+slot*step)
        right = (rows[i+1][3] if i+1 < len(rows) and rows[i+1][1] == slot
                 else _single(origin+(slot+1)*step))
        gap = min(stored-left, right-stored)
        error = abs(stored-requested)
        if gap <= _EPS or error > _EPS or (not i and stored-origin <= _EPS):
            precision += 1
            warnings.add("INSERT_PRECISION_RISK")
        if NEAR >= NEAR_FRACTION*gap:
            narrow += 1
            warnings.add("INSERT_NEIGHBORHOOD")
        if half_ulp(stored) >= min(NEAR, ROUNDING_FRACTION*gap):
            rounding += 1
            warnings.add("INSERT_ROUNDING_RISK")
        examples.append(dict(scene_frame=t, target_frame=stored, gap=gap, rounding=error))
    examples.sort(key=lambda row: (row["gap"], -row["rounding"]))
    return dict(target_rate=target, inserted=len(rows), narrow=narrow, rounding=rounding, precision=precision,
                warnings=sorted(warnings), examples=examples[:4])
