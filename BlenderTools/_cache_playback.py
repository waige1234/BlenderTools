"""按请求顺序对照可信清单和实际文件。离线报告不推断宿主内部取样路径。"""

from bisect import bisect_left
from collections import Counter
import math

from . import _cache_package as package
from ._core import checked
from ._physics import _arguments
from ._queries import _invalid, _page


def _windows(rows):
    # 在闭区间起点和终点后一帧分割。大跨度空档无需展开。
    cuts = sorted({n for r in rows for n in (r["frame_start"], r["frame_end"]+1)})
    return [dict(start=a, end=b-1, slots=[r["slot_id"] for r in rows
                                        if r["frame_start"] <= a <= r["frame_end"]])
            for a, b in zip(cuts, cuts[1:])]


def _motion(delta):
    if delta is None:
        return "FIRST"
    if delta < 0:
        return "BACKWARD"
    if delta == 0:
        return "REPEAT"
    if delta < 1:
        return "SUBSTEP"
    return "NEXT" if delta == 1 else "JUMP"


def _state(row, frame, errors):
    if frame < row["frame_start"]:
        return "BEFORE_START"
    if frame > row["frame_end"]:
        return "AFTER_END"
    k = row["slot_id"]
    if isinstance(frame, float):
        lo = math.floor(frame)
        return "BRACKET_GAP" if (k, lo) in errors or (k, lo+1) in errors else "BRACKET_MATCH"
    return errors.get((k, frame), "MATCH")


def _gaps(row, errors):
    """按槽合并连续不可用文件。相邻但原因不同的错误也会阻断同一段。"""
    start, end, k = row["frame_start"], row["frame_end"], row["slot_id"]
    gaps = []
    n = start
    while n <= end:
        if (k, n) not in errors:
            n += 1
            continue
        first = n
        while n <= end and (k, n) in errors:
            n += 1
        location = ("ALL" if n > end else "HEAD") if first == start else (
            "TAIL" if n > end else "INTERIOR")
        gaps.append(dict(start=first, end=n-1, count=n-first, location=location,
                         prior_match=first-1 if first > start else None, next_match=n if n <= end else None))
    return gaps


def plan_cache_playback(*, directory, manifest, frames, offset=0, limit=20):
    """离线核对单槽或多槽包的帧段交集及跳帧路径。frames 为 1 至 4096 个整数帧或有限小数帧，保留顺序和重复。
    分页按请求步。MATCH 表示文件与清单一致，槽外无文件要求。整包不完整时禁止交接。
    gap_sample 列每槽前 8 段缺口。BRACKET_GAP 提示子帧相邻整数文件异常。仅核对请求时刻，不推断实际求值。
    """
    package._directory(directory)
    m = package._validate(manifest)
    _arguments(None, offset, limit)
    if (type(frames) is not list or not 1 <= len(frames) <= package.disk.MAX_FILES
            or not all(type(n) in (int, float) and -1048574 <= n <= 1048574 for n in frames)):
        _invalid("frames", "需要 1 至 4096 个 -1048574 至 1048574 的整数或小数帧")
    order = [int(n) if type(n) is float and n.is_integer() else n for n in frames]

    def read():
        result = package.scan(directory, m)
        if "slots" in m:
            rows = package._slot_summary(m, result["errors"])["slots"]
        else:
            row = {k: m[k] for k in package._OWNER}
            rows = [dict(row, slot_id=package._slot_id(m["scene"], row), errors=len(result["errors"]))]
        errors = {(x.get("slot_id", rows[0]["slot_id"]), x["frame"]): x["reason"] for x in result["errors"]}
        # 末帧损坏时，槽外请求也可能受影响。只列可核对的邻帧，不断言回退算法。
        matches = {r["slot_id"]: [n for n in range(r["frame_start"], r["frame_end"]+1)
                                  if (r["slot_id"], n) not in errors] for r in rows}
        for r in rows:
            gaps = _gaps(r, errors)
            r.update(start_error=errors.get((r["slot_id"], r["frame_start"])),
                     end_error=errors.get((r["slot_id"], r["frame_end"])),
                     gap_count=len(gaps), gap_sample=gaps[:8])
        counts = Counter()
        movements = Counter()
        for i, n in enumerate(checked(order)):
            movements[_motion(n-order[i-1] if i else None)] += 1
            counts.update(_state(row, n, errors) for row in rows)

        def describe(i):
            n = order[i]
            delta = n-order[i-1] if i else None
            states = {r["slot_id"]: _state(r, n, errors) for r in rows}
            risks = {}
            for row in rows:
                k = row["slot_id"]
                state = states[k]
                if state in ("BEFORE_START", "MATCH", "BRACKET_MATCH") or (state == "AFTER_END" and not row["end_error"]):
                    continue
                pos = bisect_left(matches[k], n)
                risks[k] = dict(reason="END_FRAME_UNAVAILABLE" if state == "AFTER_END" else state,
                                prior_match=matches[k][pos-1] if pos else None,
                                next_match=matches[k][pos] if pos < len(matches[k]) else None)
                if state == "BRACKET_GAP":
                    risks[k]["unavailable"] = [dict(frame=f, reason=errors[k, f])
                                               for f in (math.floor(n), math.ceil(n)) if (k, f) in errors]
            return dict(step=i, frame=n, delta=delta, motion=_motion(delta), states=states, risks=risks,
                        bracket=[math.floor(n), math.ceil(n)] if isinstance(n, float) else None)

        return dict(complete=not (errors or result["problems"]), issues=result["problems"],
                    error_count=len(errors), checked_frames=len(result["frames"]), manifest_digest=m["digest"],
                    scene=m["scene"], slots=rows, windows=_windows(rows), counts=dict(counts),
                    movements=dict(movements), playback_verified=False,
                    **_page(range(len(order)), offset, limit, describe))
    return read
