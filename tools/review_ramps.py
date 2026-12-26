"""只读复核 T、V 或 W 系列既有回执。按源帧分开检查斜坡、拐点和修改器开销。"""

import argparse
import json
from pathlib import Path
from statistics import median

if __package__:
    from . import run_adaptive_test as runner
else:
    import run_adaptive_test as runner


def sections(times, start, scale):
    """直接按原始样本定义划分。分区不依赖哪一档的补采键、窗口或修改器。"""
    parts = {k: set() for k in ("pose", "shape", "plateau", "outside")}
    for t in times:
        for owner, left, factor in (("pose", start+3, scale), ("shape", start+3.5, 1.)):
            x = (t-left)*32768
            if 0 <= x <= 112:
                edge = min(x, abs(x-56), 112-x) <= .0001*factor*32768
                parts["plateau" if edge else owner].add(t)
                break
        else:
            parts["outside"].add(t)
    if not all(parts.values()) or sum(map(len, parts.values())) != len(times):
        raise ValueError("实际读数未覆盖全部分区或存在重复时刻")
    return parts


def midpoint_delta(old, new, frames):
    """独立列出容限内的退化，不用全片峰值抵消单个中点的变化。"""
    if not frames or len(set(frames)) != len(frames) or not set(frames) <= old.keys() & new.keys():
        raise ValueError("原中点不完整或重复")
    result = {}
    for metric in old[frames[0]]:
        delta = {t: new[t][metric]-old[t][metric] for t in frames}
        peak = max(delta, key=delta.get)
        result[metric] = dict(increased=sum(x > 0 for x in delta.values()),
                              max_increase=max(0., delta[peak]), frame=peak if delta[peak] > 0 else None)
    return result


def _corners(record, data, metrics, source, times, start, end):
    runs = data["variants"]
    adaptive = runs["corners"]["plan"]["request"]["handoff"]["meta"]["adaptive"]
    middle = runner._helper("exchange_side_residual")._schedule(start, end, adaptive)[1][1::2]
    centers = (4.125, 4.25, 5.) if start == 1 else (14.75, 14.875, 15.)
    groups = {str(c): {t for t in times if abs(t-c) < .00025} for c in centers}
    audit = runner.hint_fixture.corner_audit(start)
    if len(middle) != 1046 or any(len(points & audit) != 128 for points in groups.values()):
        raise ValueError("中点或错位网格不完整")
    result, paired = {}, {}
    owned = "ownership" in record
    for label in (("clock", "corners", "owned") if owned else ("clock", "corners")):
        run = runs[label]
        read = record["variants"][label]["corrected"]
        errors = metrics._errors(source, run, start, end, times)
        paired[label] = errors
        counts = {f"{path}[{index}]": len(spans) for _, path, index, spans in run["schedule"]}
        if (not run["restored"] or run["keys"] != runs["clock"]["keys"]
                or abs(max(e["skin_m"] for e in errors.values())-read["all"]["skin_max"]) > 1e-12
                or sum(counts.values()) != run["generators"]
                or run["generators"] != run["plan"]["timing"]["adaptive"]["clock"]["full_modifiers"]):
            raise ValueError("原键、修改器、蒙皮峰值或恢复不符")
        result[label] = dict(channels=counts, modifiers=sum(counts.values()),
                             groups={k: metrics._stats(errors, points) for k, points in groups.items()})
    if owned:
        for a, b in (("clock", "corners"), ("clock", "owned"), ("corners", "owned")):
            key = b+"_vs_"+a
            result[key] = dict(review=metrics.midpoint_changes(paired[a], paired[b], middle, adaptive["options"]),
                               delta=midpoint_delta(paired[a], paired[b], middle))
            if result[key] != record["ownership"][key]:
                raise ValueError("原中点配对与回执不符")
        return result
    if metrics.midpoint_changes(paired["clock"], paired["corners"], middle, adaptive["options"]) != record["corners"]["review"]:
        raise ValueError("与接收中点回执不符")
    result["midpoint_delta"] = midpoint_delta(paired["clock"], paired["corners"], middle)
    return result


def review(folder):
    """按源场景帧重新配对两档的原始顶点和骨骼。计时只报告同一进程内的重复读数。"""
    receipt = json.loads((folder/"receipt.json").read_bytes())
    src = json.loads((folder/"export.json").read_bytes())
    case = receipt["case"]
    corners = case in runner.hint_fixture.CORNER_CASES
    if (not (corners or case in runner.hint_fixture.RAMP_CASES)
            or src["case"] != case or src["pid"] != receipt["processes"][0]
            or not src["restored"] or src["format"] != receipt["format"]):
        raise ValueError("需要同一组已恢复的 T、V 或 W 系列源与接收记录")
    output = src["outputs"]["x8"]
    metrics = runner._helper("exchange_side_metrics")
    clips = {}
    for name, (start, end) in runner.intervals.SPANS.items():
        record = receipt["validation"][name]
        data = json.loads((folder/("read-x8-"+name+"-60")/"import.json").read_bytes())
        if data["case"] != case or data["name"] != name or data["pid"] not in receipt["processes"][1:]:
            raise ValueError("导入与回执不匹配")
        original = runner.base.cut(src["before"], start, end)
        source, times = runner._side_source(output, name, original, start, end, case)
        if corners:
            clips[name] = _corners(record, data, metrics, source, times, start, end)
            del data
            continue
        scale = runner.hint_fixture.RAMP_CASES[case][0] if name == "Return" else 1.
        parts = sections(times, start, scale)
        info = record["ramp"]
        clips[name] = {}
        for label in ("window", "ramp"):
            run = data["variants"][label]
            errors = metrics._errors(source, run, start, end, times)
            peak = max(row["skin_m"] for row in errors.values())
            group = record["variants"][label]
            bench = run["bench"]
            count = run["limits"] if label == "window" else run["generators"]
            if (not run["restored"] or run["keys"] != data["variants"]["window"]["keys"]
                    or abs(peak-group["corrected"]["all"]["skin_max"]) > 1e-12
                    or count != info["window_modifiers" if label == "window" else "modifiers"]
                    or info["bench"][label] != bench or len(bench["ns"]) != 7 or min(bench["ns"]) <= 0):
                raise ValueError("键、峰值、修改器数量、计时或恢复不符")
            clips[name][label] = dict(modifiers=count, ns_per_call=median(bench["ns"])/bench["calls"],
                                      groups={k: metrics._stats(errors, t) for k, t in parts.items()})
    return dict(case=case, format=receipt["format"], clips=clips)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="run_adaptive_test 的 T、V 或 W 系列输出目录")
    print(json.dumps(review(parser.parse_args().folder), ensure_ascii=False, allow_nan=False, indent=2))
