"""只读复核 斜坡、拐点和曲率系列既有回执。按源帧分开检查斜坡、拐点和修改器开销。"""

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
    if data["case"] in runner.hint_fixture.COMPONENT_CASES:
        result["components"] = _components(data, paired, metrics, middle, start, source)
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


def _components(data, paired, metrics, middle, start, source):
    """独立逐帧核对存键处的完整几何，不以全片最大值相等替代。"""
    runs = data["variants"]
    current = runs["owned"]
    report = current["plan"]["request"]["source_corners"]["report"]
    components = report["components"]
    clock = current["plan"]["timing"]["adaptive"]["clock"]
    nonlinear = data["case"][0] in "YJZMKBNF"
    pose = data["case"][0] in "ZMKBNF"
    mixed = data["case"][0] == "M"
    mid = 4.125 if start == 1 else 14.875
    original = {start+i/8 for i in range(65)}

    def sampled(run):
        return [s for s in run["corrected"]["snapshot"]["samples"] if s["frame"] in original]

    keys = sampled(current)
    if len(keys) != 65 or keys != sampled(runs["clock"]):
        raise ValueError("逐原键姿势或形变不同")
    limits = runner.hint_fixture.COMPONENT_LIMITS.get(data["case"][1:])
    count = current["plan"]["timing"]["adaptive"]["inserted"]
    if limits and count > limits[int(start != 1)]:
        raise ValueError("补采时刻超过已验收预算")
    expected = [dict(bone="Root", frame=mid)] if nonlinear else []
    if pose:
        expected.append(dict(bone="Tip", frame=mid))
        if start != 1:
            expected.append(dict(bone="Tip", frame=14.75))
        spans = components["coupled"]["regions"]["Tip"]
        curves = [s for c in report["pose"]["channels"] if c["bone"] == "Tip" for s in c.get("bezier", [])]
        if (len(curves) != 1 or [mid, mid+.125] not in spans or
                (curves[0][0][0], curves[0][-1][0]) != (mid, mid+.125)
                or "Tip" not in clock["basis_changes"]):
            raise ValueError("未复核 XYZ 短段与动作时钟")
    if data["case"] in ("B2_60", "N2_60", "F2_60"):
        joint = components["coupled"]
        side = [c for c in report["pose"]["channels"] if c["bone"] == "Side"]
        if (joint["quaternion"] != ["Side"] or joint["regions"]["Side"] != [[mid+.125, mid+.25]]
                or {c["index"] for c in side} != {0, 1, 2, 3}
                or [c["index"] for c in side if c.get("bezier")] != [3]
                or "Side" not in clock["basis_changes"]):
            raise ValueError("未核准四元数来源或手柄")
    if mixed:
        if (clock["root_indices"] is not None or data["roll"]["max_m"] >= 1e-6
                or any(max(map(abs, clock["basis_changes"][n][0])) > .9 for n in ("Root", "Tip"))):
            raise ValueError("未复核接收换基")
    if ((not mixed and sorted(clock["root_indices"]) != [0, 1, 2]) or clock["bezier_segments"] != int(nonlinear)
            or sorted(components["separated"], key=str) != sorted(expected, key=str)
            or [mid in e["holds"] for e in components["entries"]] != [nonlinear, False, False]):
        raise ValueError("分量拆分、轴映射或手柄数量异常")
    report = dict(original=len(keys), inserted=count, axes=clock["root_indices"],
                  separated=components["separated"], bezier_segments=clock["bezier_segments"])
    if pose:
        report.update(basis=clock["basis_changes"], roll=data.get("roll"))
    for k in ("clock", "corners", "owned"):
        errors = paired[k]
        section = {t for t in errors if abs(t-mid) <= .125}
        close = {t for t in section if abs(t-mid) < .00025}
        if not len(section) > len(close) >= 128:
            raise ValueError("异步拐点覆盖不足")
        report[k] = dict(segment=metrics._stats(errors, section), middle=metrics._stats(errors, middle),
                         close=metrics._stats(errors, close))
        if pose:
            interior = {t for t in errors if mid+.001 < t < mid+.124}
            if mid+.0625 not in interior or len(interior) < 16:
                raise ValueError("贝塞尔内部或曲段中点覆盖不足")
            report[k]["pose"] = metrics._stats(errors, interior)
            report[k]["center"] = errors[mid+.0625]
            if data["case"] in runner.hint_fixture.CURVE_CASES:
                _source = metrics._source
                before = source["snapshot"]["samples"]
                now = runs[k]["corrected"]["snapshot"]["samples"]
                for name, left in (("Tip", mid), ("Side", mid+.125)):
                    angles = {a["frame"]: 2*_source._arc(_source._quat(a["pose"][name]),
                              _source._quat(b["pose"][name]))[1] for a, b in zip(before, now, strict=True)
                              if left+.001 < a["frame"] < left+.124}
                    if len(angles) < 16 or left+.0625 not in angles:
                        raise ValueError("独立逐骨角度复读点不足")
                    t = max(angles, key=angles.get)
                    report[k][name] = dict(count=len(angles), peak=angles[t], frame=t,
                                           center=angles[left+.0625])
    return report


def review(folder):
    """按源场景帧重新配对两档的原始顶点和骨骼。计时只报告同一进程内的重复读数。"""
    receipt = json.loads((folder/"receipt.json").read_bytes())
    src = json.loads((folder/"export.json").read_bytes())
    case = receipt["case"]
    corners = case in runner.hint_fixture.CORNER_CASES
    if (not (corners or case in runner.hint_fixture.RAMP_CASES)
            or src["case"] != case or src["pid"] != receipt["processes"][0]
            or not src["restored"] or src["format"] != receipt["format"]):
        raise ValueError("需要同一组已恢复的 斜坡、拐点和曲率系列源与接收记录")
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
    parser.add_argument("folder", type=Path, help="run_adaptive_test 的 斜坡、拐点和曲率系列输出目录")
    print(json.dumps(review(parser.parse_args().folder), ensure_ascii=False, allow_nan=False, indent=2))
