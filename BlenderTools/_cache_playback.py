"""按请求顺序对照可信清单和实际文件。离线报告不推断宿主内部取样路径。"""

from bisect import bisect_left
from collections import Counter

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
    return "NEXT" if delta == 1 else "JUMP"


def _state(row, frame, errors):
    if frame < row["frame_start"]:
        return "BEFORE_START"
    if frame > row["frame_end"]:
        return "AFTER_END"
    return errors.get((row["slot_id"], frame), "MATCH")


def plan_cache_playback(*, directory, manifest, frames, offset=0, limit=20):
    """离线核对单槽或多槽包的帧段交集及跳帧路径。frames 为 1 至 4096 个整数帧，保留顺序和重复。
    分页按请求步。MATCH 表示文件与清单一致，槽外无文件要求。整包不完整时禁止交接。
    risks 提示问题帧、末帧损坏的段后风险及邻近匹配帧。不加载，不推断实际读取、插值或回算。
    """
    package._directory(directory)
    m = package._validate(manifest)
    _arguments(None, offset, limit)
    if (type(frames) is not list or not 1 <= len(frames) <= package.disk.MAX_FILES
            or not all(type(n) is int and -1048574 <= n <= 1048574 for n in frames)):
        _invalid("frames", "需要 1 至 4096 个 -1048574 至 1048574 的整数帧")
    order = list(frames)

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
            r["end_error"] = errors.get((r["slot_id"], r["frame_end"]))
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
                if state in ("BEFORE_START", "MATCH") or (state == "AFTER_END" and not row["end_error"]):
                    continue
                pos = bisect_left(matches[k], n)
                risks[k] = dict(reason="END_FRAME_UNAVAILABLE" if state == "AFTER_END" else state,
                                prior_match=matches[k][pos-1] if pos else None,
                                next_match=matches[k][pos] if pos < len(matches[k]) else None)
            return dict(step=i, frame=n, delta=delta, motion=_motion(delta), states=states, risks=risks)

        return dict(complete=not (errors or result["problems"]), issues=result["problems"],
                    error_count=len(errors), checked_frames=len(result["frames"]), manifest_digest=m["digest"],
                    scene=m["scene"], slots=rows, windows=_windows(rows), counts=dict(counts),
                    movements=dict(movements), playback_verified=False,
                    **_page(range(len(order)), offset, limit, describe))
    return read
