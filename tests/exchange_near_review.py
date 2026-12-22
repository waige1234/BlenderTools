"""在每个时钟上独立复核预警、实存键距与密集读数。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import floor, isclose, log2
from pathlib import Path


def _load(name):
    spec = spec_from_file_location(name, Path(__file__).with_name(name+".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_clocks = _load("blender_near").clocks
_metrics = _load("exchange_near_metrics")
_keys = _load("exchange_rotation_keys")
_check = _keys._check


def _review(output, name, clock, rate):
    plan = output["preflights"][clock]
    ref = output["plan"]
    request = dict(ref["request"], receiver_fps=rate[0], receiver_fps_base=rate[1])
    _check(plan["request"] == request and plan["status"] == "REVIEW" and not plan["blockers"]
           and all(plan[k] == ref[k] for k in ("guard", "receiver", "reference", "review", "adaptive"))
           and len(plan["clips"]) == 2, "切换预检时钟时改变了源或采样计划")
    clip, = [c for c in plan["clips"] if c["name"] == name]
    timing = clip["timing_risk"]
    source, target = plan["review"]["fps_effective"], rate[0]/rate[1]
    _check(timing["source_rate"] == source and timing["target_rate"] == target and timing["grid_safe"]
           and {"KEY_NEIGHBORHOOD", "KEY_CLOCK_MISMATCH", "FRAME_ROUNDING_RISK"} <= set(plan["warnings"]),
           "接收预警缺失或时钟不符")
    for kind, left, count in (("pose", clip["start"]+3, 8), ("shape", clip["start"]+3.5, 2)):
        scale = 2 if kind == "pose" and name == "Return" else 1
        risk = timing[kind]
        mismatch = not isclose(scale, source/target, rel_tol=1e-6)
        _check(risk["source_radius"] == 1e-4*scale and isclose(risk["target_radius"], 1e-4*source/target)
               and risk["narrow_segments"] == count and risk["mismatched_segments"] == count*mismatch
               and risk["rounding_segments"] >= count and len(risk["examples"]) == min(4, count)
               and (risk["max_rounding"] > 1e-10) == (clock == "60"), "窄峰区间或时间半径不符")
        for row in risk["examples"]:
            a, b = row["scene_range"]
            _check(row["span"] == b-a == 7/4096 and a in (left, left+7/4096)
                   and row["narrow"] and row["rounding"], "告警偏离实际窄峰")
    return timing


def _insertions(run, rate):
    keys = _keys._curves(run["keys"])
    times = list(keys[_keys._TIP[0]])
    risk = run["plan"]["timing"]["adaptive"]["timing_risk"]
    meta = run["plan"]["request"]["handoff"]["meta"]
    gaps = {}
    for sample in meta["adaptive"]["samples"]:
        t = sample["frame"]
        at = t/(meta["fps"]/meta["fps_base"])*rate
        index = times.index(_keys._single(at))
        gap = min(times[index]-times[index-1], times[index+1]-times[index])
        gaps[t] = dict(scene_frame=t, target_frame=times[index], gap=gap, rounding=abs(times[index]-at))
    examples = sorted(gaps.values(), key=lambda row: (row["gap"], -row["rounding"]))[:4]
    # 样本均在正的正规浮点范围内。由保存后的键位独立反推单精度半间距。
    rounding = sum(2.**(floor(log2(r["target_frame"]))-24) >= min(1e-4, 1e-4*r["gap"])
                   for r in gaps.values())
    _check(risk["target_rate"] == rate and risk["inserted"] == len(gaps) and risk["precision"] == 0
           and risk["narrow"] == sum(r["gap"] <= .01 for r in gaps.values()) > 0
           and risk["rounding"] == rounding > 0 and risk["examples"] == examples
           and risk["warnings"] == ["INSERT_NEIGHBORHOOD", "INSERT_ROUNDING_RISK"],
           "实际新增键时刻或相邻键距未匹配预警")
    return risk


def verify(output, name, data, measure):
    rates = _clocks(output["plan"]["review"]["fps_base"])
    _check(output["preflights"].keys() == rates.keys() == data["clocks"].keys()
           and output["plan"] == output["preflights"]["60"], "时钟覆盖不全")
    results = {}
    for clock, rate in rates.items():
        risk = _review(output, name, clock, rate)
        group = data["clocks"][clock]
        variants = measure(dict(data, **group), clock=rate)
        fine = group["variants"]["fine"]
        inserted = _insertions(fine, rate[0]/rate[1])
        if clock == "60":
            _check(output["handoff_risks"]["fine"][name] == inserted, "交接和接收时钟相同时预警不一致")
        diagnostics = _metrics.verify(fine)
        _check(diagnostics["count"] == diagnostics["two_step_matches"] == 2557,
               "实测帧与两次单精度舍入不符")
        for kind in ("rotation", "shape"):
            row = diagnostics[kind]
            _check(0 < row["snapped_inserted"] <= row["snapped"] and row["snap_max_frames"] <= 1e-4
                   and (row["peak"]["timing"] > 0) == (clock == "60"),
                   "曲线近键读数或舍入对照不符")
        results[clock] = dict(preflight=risk, insertions=inserted, variants=variants, decomposition=diagnostics)
    return results
