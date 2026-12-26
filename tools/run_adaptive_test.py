"""比较八倍对照和源端补采。GUIDED 比较候选预算，CLOCKS 比较接收时钟，REDUCE 比较邻键补采，
PROTECT 复核原中点，P{H|1|2}_{30|60|120|240} 组合反向 NLA 缩放与接收时钟。
将 P 换成 Q 可在相同时钟下对比 PROTECT 和 SELECT，R 增加 EDGE 与固定奇八分步复核，S 增加 WINDOW 与独立边界读数，T 复用 WINDOW 检查局部斜坡，U 核对浮点时钟、宽峰与整数预览，V 对照原拐点与连续段并压缩子帧修改器。W 复核自动归属和包络。
"""

import argparse
from datetime import datetime, timezone
from functools import partial
import json
from math import dist
from pathlib import Path
import sys

if __package__:
    from . import run_precision_test as precision
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    import run_precision_test as precision
    from run_exchange_test import _helper, _stage, _SUFFIX, require


rotation = precision.rotation
intervals, base, fixture = precision.intervals, precision.base, precision.fixture
settings = _helper("blender_adaptive")
profiles = settings.PROFILES
local_metrics = _helper("exchange_local_metrics")
verify_keys = _helper("exchange_adaptive_keys").verify
source_metrics = precision.source_metrics
hint_fixture = _helper("blender_hint_fixture")
_TASKS = {"GUIDED": "HINT", "CLOCKS": "NEAR", "REDUCE": "SIDES", "PROTECT": "GUARDED"}
_TASKS.update(dict.fromkeys(hint_fixture.PLATFORMS, "PLATFORM"))
_CASES = (*fixture.CASES, *_TASKS)


def _readings(src, dst, start, end):
    size = 1+(end-start)*256
    subsets = dict(on_grid=range(0, size, 32), probes=range(0, size, 2), held_out=range(1, size, 2))
    result = rotation.metrics._variant._compare(src, dst, start, end, ticks=256, subsets=subsets)
    frames = []
    for x, y in zip(src["snapshot"]["samples"], dst["snapshot"]["samples"], strict=True):
        errors = []
        for name in ("Root", "Tip", "Side"):
            a, b = (source_metrics._quat(row["pose"][name]) for row in (x, y))
            _, angle = source_metrics._arc(a, b)
            errors.append((name, 2*angle, x["frame"], y["received_frame"]))
        frames.append(errors)
    for group, indices in dict(all=range(size), **subsets).items():
        result[group]["rotation"] = rotation.metrics._variant._stats(r for i in indices for r in frames[i])
    return result


def _within(row, limits):
    return (row["rotation"]["max"] <= limits["angle_rad"] and row["shape_max"] <= limits["shape"]
            and max(row["root_max"], row["tail_max"]) <= limits["position_m"]
            and row["skin_max"] <= limits["skin_m"])


def _samples(handoff, expected, stats, options, source, grid=None):
    meta = handoff["meta"].copy()
    adaptive = meta.pop("adaptive")
    sides = "neighbors" in options
    values = {}
    if sides:
        review = _helper("exchange_side_residual")
        review.check_model(source, adaptive)
        if options["neighbors"] in ("EDGE", "WINDOW"):
            values = review.value_times(adaptive)
    require(base._digest(handoff["meta"]) == handoff["digest"] and meta == expected["meta"]
            and adaptive["root"] == "Root" and adaptive["shape"] is True
            and adaptive["stride"] == (16 << grid["depth"] if grid else 16)
            and adaptive["options"] == options and stats == adaptive["stats"]
            and stats["baseline"] == 65 and stats["probes"] == (1047 if sides else
                                                                (len(source["samples"])+1)//2 if grid else 1025)
            and sum(stats["triggers"].values()) == stats["inserted"] == len(adaptive["samples"])
            and stats["inserted"] <= options["max_keys"]
            and all(0 <= stats["after"][key] <= options[key] for key in stats["before"])
            and max(stats["model"].values()) < 1e-6, "源补采交接、模型或预算不符")
    original = {row["frame"]: row for row in (source["samples"] if sides else source["samples"][::2])}
    _sample_values(adaptive["samples"], original, source["scale"], values)
    if grid and not sides:
        require(stats["local"] == {k: grid[k] for k in ("regions", "depth")}
                and stats.get("hints", {}).get("frames", []) == grid.get("hints", [])
                and stats["independent"]["within"] is True,
                "局部区间或源端独立复核不符")
        local_metrics.check_model(source, adaptive)


def _sample_values(samples, original, scale, values):
    """换值时仅按交接指定的位置核对键值，原时刻的真值始终供误差复核使用。"""
    for sample in samples:
        t = sample["frame"]
        at = values.get(t, t)
        require(t in original and at in original, "新增键缺少对应时刻或取值时刻")
        row = original[at]
        position = [x*scale for x in row["root"]]
        require(dist(sample["root"], position) < 1e-8 and sample["shape"] == row["shape"],
                "交接与实测根位置或形态系数不同")
        for name in ("Tip", "Side"):
            a = source_metrics._quat(dict(rotation=sample["rotations"][name]))
            b = source_metrics._quat(row["pose"][name])
            require(2*source_metrics._arc(a, b)[1] < 1e-6, "交接与实测世界旋转不同")


def _sections(start, audit, *, reverse_scale=2):
    """按已知样本几何划分，和实际保留了哪些键无关。两侧各有一段斜坡。"""
    def at(divisor, indices):
        return {left+j*7/(4096*divisor) for left in (start+3, start+3.5) for j in indices}

    corners = at(1, range(3))
    adjacent = {t for t in audit for k in corners
                if 0 < abs(t-k) <= .0001*(reverse_scale if start == 11 and k < start+3.5 else 1)}
    return dict(corners=corners, quarters=at(4, range(1, 8, 2)), eighths=at(8, range(1, 16, 2)),
                adjacent=adjacent)


def _measure(data, source, output, inputs, name, timing, start, end, grid=None, *, audit=None, clock=None, sides=None):
    runs, results = data["variants"], {}
    limits = settings.LOCAL if grid else profiles
    declared = limits
    sections = {}
    if audit is not None:
        clip, = [c for c in output["plan"]["clips"] if c["name"] == name]
        sections = _sections(start, audit, reverse_scale=clip.get("scale", 1))
        declared = {"fine": settings.LOCAL["fine"]}
        limits = declared if clock else dict.fromkeys(("fine", "blind", "keys"), declared["fine"])
        if sides:
            limits = declared = settings.SIDE_PROFILES[sides]
            sections.update(prior=set(hint_fixture.audit_times(start, end)),
                            odd={t for t in audit if t*65536 % 2 == 1})
            if "protect" in declared:
                # 新中心会改变共同复读网格，另在上一批的时刻上原样复算各方案。
                previous = set(_side_grid(output, name, start, end, settings.SIDES))
                protected = output["adaptive_handoffs"]["protect"][name]["meta"]["adaptive"]
                review = _helper("exchange_side_residual")
                holdout = review.holdout_times(start, end, protected)
                bridges = review.bridge_times(start, end, protected)
                require(data.get("blocked_holdout") is True and sections["odd"].isdisjoint(holdout | bridges),
                        "遗漏保护档复核点拒绝用例或独立半步与桥接或复核点重合")
                sections.update(reduce=previous, reduce_odd=previous & sections["odd"],
                                protect_holdout=holdout, bridges=bridges)
                if "select" in declared:
                    # 补采中心会改变公共邻域。把新增方案带来的诊断点与原平台用例分开。
                    history = set(_side_grid(output, name, start, end, settings.SIDE_PROFILES["PROTECT"]))
                    selected = output["adaptive_handoffs"]["select"][name]["meta"]["adaptive"]
                    candidates = review.selection_times(start, end, selected)
                    require(holdout == review.holdout_times(start, end, selected)
                            and bridges == review.bridge_times(start, end, selected)
                            and candidates.isdisjoint(sections["odd"] | holdout | bridges),
                            "选点方案改变独立复核点或桥接点")
                    sections.update(protect_grid=history, protect_odd=history & sections["odd"])
                    if candidates:
                        sections["selection_extra"] = candidates
                    if "edge" in declared:
                        previous = set(_side_grid(output, name, start, end, settings.SIDE_PROFILES["SELECT"]))
                        edge = output["adaptive_handoffs"]["edge"][name]["meta"]["adaptive"]
                        extra = review.edge_times(start, end, edge)
                        fixed = hint_fixture.edge_audit(start)
                        require(data.get("blocked_edge") is True
                                and len(fixed) == 384 and all(t*262144 % 2 == 1 for t in fixed)
                                and fixed.isdisjoint(previous) and previous <= set(audit)
                                and holdout == review.holdout_times(start, end, edge)
                                and bridges == review.bridge_times(start, end, edge)
                                and candidates == review.selection_times(start, end, edge)
                                and extra.isdisjoint(sections["odd"] | holdout | bridges | candidates | fixed),
                                "平台边缘方案改变原候选或占用了独立复核点")
                        sections.update(select_grid=previous, select_odd=previous & sections["odd"],
                                        odd_eighth=fixed)
                        if extra:
                            sections["edge_extra"] = extra
                        if "window" in declared:
                            prior_grid = set(_side_grid(output, name, start, end, settings.SIDE_PROFILES["EDGE"]))
                            extra_grid = hint_fixture.window_audit(start)
                            require(data.get("blocked_window") is True and len(extra_grid) == 288
                                    and not prior_grid.intersection(extra_grid), "独立边界点或窗口负例无效")
                            sections.update(edge_grid=prior_grid, window_audit=extra_grid)
    variants = {"base"}
    if data.get("case") in hint_fixture.RAMP_CASES:
        variants.add("ramp")
    corners = data.get("case") in hint_fixture.CORNER_CASES
    if corners or data.get("case") in hint_fixture.CLOCK_CASES:
        variants.update(("ramp", "clock"))
        old = set(_side_grid(output, name, start, end, declared))
        extra = hint_fixture.clock_audit(start)
        grid20 = old | extra
        more = set()
        if corners:
            variants.add("corners")
            more = hint_fixture.corner_audit(start)
            require(len(more) == 384 and more.isdisjoint(grid20), "拐点独立网格异常")
            sections.update(clock_grid=grid20, corner_audit=more)
            points = hint_fixture.corner_frames(name)[0]
            for label in ("holds", "linear"):
                sections[label] = {t for t in audit if any(abs(t-x) < .00025 for x in points[label])}
        if data.get("case") in hint_fixture.CHAIN_CASES:
            more = more | hint_fixture.chain_audit(start)
        require(len(extra) == 384 and extra.isdisjoint(old) and grid20 | more == set(audit), "宽峰复核网格异常")
        sections.update(ramp_grid=old, clock_audit=extra,
                        wide={t for t in old if start+5 <= t <= start+5.25},
                        narrow={t for t in old if start+3 <= t <= start+3.5+2*hint_fixture.WIDTH})
    owned = data.get("case") in hint_fixture.OWNERSHIP_CASES
    wanted = {"base", "clock", "corners", "owned"} if owned else limits.keys() | variants
    require(output["plan"]["adaptive"] == declared and (grid or output["blocked"] == "SOURCE_BUDGET")
            and runs.keys() == wanted
            and data["blocked"] == ["INVALID_ARGUMENT", "INVALID_HANDOFF", "STALE_PLAN"]
            and inputs["adaptive_handoffs"] == {k: output["adaptive_handoffs"][k][name] for k in limits},
            "补采档位、交接输入或保护用例不符")
    original, control = data["original_keys"], runs["base"]
    for variant, run in runs.items():
        label = "window" if variant in ("ramp", "clock", "corners", "owned") else variant
        handoffs, stats = output["handoffs"], None
        if audit is not None:
            control_grid = "audit" if sides else "fine" if clock else "blind"
            stats_grid = output["adaptive"][control_grid if label == "base" else label][name]
            grid = dict(stats_grid["local"], hints=stats_grid.get("hints", {}).get("frames", []))
        compare = partial(local_metrics.readings, **grid, audit=audit, sections=sections) if grid else _readings
        if label == "base":
            keys = rotation.verify_keys(original, run["keys"], run["keys"], run["plan"]["timing"])
        else:
            handoffs = output["adaptive_handoffs"][label]
            stats = output["adaptive"][label][name]
            snapshot = source["snapshot"]
            if audit is not None and not sides:
                # 更密的复读只供验收。模型核算只使用该策略真正访问过的候选和中点。
                used = set(local_metrics.times(start, end, **grid))
                snapshot = dict(snapshot, samples=[r for r in snapshot["samples"] if r["frame"] in used])
            _samples(handoffs[name], output["handoffs"][name], stats, limits[label], snapshot, grid)
            keys = verify_keys(original, control, run, handoffs[name])
            require(not keys["inserted"] or run.get("guards_copy"), "未验证新增键冲突")
        actual = base._corrected(dict(data, **run), source, dict(output, handoffs=handoffs),
                                 name, clock or "60", start, end, subdivisions=8, compare=compare)
        status = intervals._status(timing, actual)
        status["sampled_faithful"] &= actual["on_grid"]["rotation"]["max"] <= actual["tolerance"]
        status["faithful"] &= actual["all"]["rotation"]["max"] <= actual["tolerance"]
        subsets = ["all", "probes", "held_out"]
        if grid:
            subsets.extend(("legacy", "dense_only"))
        if audit is not None:
            subsets.extend(k for k in ("hinted", "near_hints", "unseen") if k in actual)
            subsets.extend(sections)
        within = {k: _within(actual[k], limits[label]) if stats and actual[k] else None for k in subsets}
        results[variant] = dict(keys=keys, model=stats, corrected=actual, within=within, restored=True, **status)
    if owned:
        _owned(data, source, output, inputs, name, start, end, results, audit)
    elif sides:
        _sides(data, source, output, name, start, end, results, platform=bool(clock))
    return results


def _owned(data, source, output, inputs, name, start, end, results, audit):
    if __package__:
        from .review_ramps import midpoint_delta
    else:
        from review_ramps import midpoint_delta
    metrics = _helper("exchange_side_metrics")
    adaptive = output["adaptive_handoffs"]["window"][name]["meta"]["adaptive"]
    middle = _helper("exchange_side_residual")._schedule(start, end, adaptive)[1][1::2]
    runs, preview = data["variants"], data["preview"]
    run = runs["owned"]
    full = run["plan"]["timing"]["adaptive"]["clock"]
    compact = preview["plan"]["timing"]["adaptive"]["clock"]
    clip, = [c for c in output["plan"]["clips"] if c["name"] == name]
    if data.get("case") == "M2_60":
        require(data.get("roll") and inputs["case"] == "M2_60", "缺少换基前后读数")
    record = output["corner_reports"]["window"][name]
    require(record == inputs["source_corners"] == run["plan"]["request"]["source_corners"]
            and clip["corner_ownership"] == record["report"] and not record["report"]["conflicts"]
            and record["handoff"] == output["adaptive_handoffs"]["window"][name]["digest"]
            and len(middle) == 1046 and adaptive["stats"]["neighbors"]["total"] <= 3584,
            "源动作归属、交接、原中点或预算不符")
    frames = {k: runs[k]["frames"] for k in ("clock", "corners", "owned")}
    frames["preview"] = preview["frames"]
    require(preview["restored"] and not full["integer_preview"] and full["envelope"]
            and full["full_modifiers"] == run["generators"] >= preview["generators"]
            and run["generators"] < runs["corners"]["generators"]
            and full["control_points"] == sum(len(p) for *_, spans in run["schedule"] for _, _, p in spans)
            and compact == dict(full, integer_preview=True)
            and frames["owned"]["digest"] == frames["preview"]["digest"]
            and all(v["count"] == frames["owned"]["count"] > 0 and len(v["ns"]) == 5 and min(v["ns"]) > 0
                    for v in frames.values()), "包络计数、整数帧或恢复异常")
    info = dict(full, frames=frames, preview_modifiers=preview["generators"])
    paired = {}
    for k in ("clock", "corners", "owned"):
        actual = results[k]["corrected"]
        require(runs[k]["restored"] and run["keys"] == runs[k]["keys"]
                and results[k]["keys"] == results["owned"]["keys"]
                and actual["on_grid"] == results["clock"]["corrected"]["on_grid"]
                and actual["held_out"]["frames"] == 1046, "动作键、原键求值或原中点不符")
        paired[k] = metrics._errors(source, runs[k], start, end, audit)
    for a, b in (("clock", "corners"), ("clock", "owned"), ("corners", "owned")):
        review = metrics.midpoint_changes(paired[a], paired[b], middle, adaptive["options"])
        require(not review["violations"], "原中点新增超限或已有超限扩大")
        info[b+"_vs_"+a] = dict(review=review, delta=midpoint_delta(paired[a], paired[b], middle))
    results["owned"]["ownership"] = info


def _local_source(case, output, name, source, start, end):
    """用另一轮源求值复查交接，核对旧网格和新增时刻上的解析运动。"""
    plan = output["plan"]
    require(plan["local_depth"] == 3 and plan["require_independent"] is True, "局部复核设置错误")
    if case in ("BOTH", "EASE"):
        refusal = output["refusal"]
        stats = refusal["stats"]
        require(output["blocked"] == "SOURCE_RESIDUAL" and refusal["clip"] == "First"
                and refusal["profile"] == "fine" and stats["local"]["depth"] == 1
                and stats["independent"]["within"] is False and any(
                    v > settings.LOCAL["fine"][k] for k, v in stats["independent"]["peak"].items()),
                "缺少局部独立残差超限保护记录")
    else:
        require(output["blocked"] == "SOURCE_BUDGET" and output["refusal"] is None, "缺少预算保护")
    regions = {"CONTROL": [], "EASE": [40], "MULTI": [40, 41], "BOTH": [40, 41]}[case]
    grid = dict(regions=regions, depth=3)
    rows = output["measured"][name]
    require([row for row in rows if row["frame"]*256 % 1 == 0] == source["snapshot"]["samples"],
            "局部复读改变了第九批源网格读数")
    snapshot = dict(source["snapshot"], samples=rows)
    fixture.validate_source(case, snapshot, sample_times=local_metrics.times(start, end, **grid))
    return dict(source, snapshot=snapshot), grid


def _hint_source(output, name, original, start, end, *, clocks=False):
    """同一份文件和密集复读。分别核对动作时间与场景时间。"""
    audit = hint_fixture.audit_times(start, end)
    rows = output["measured"][name]
    require([r for r in rows if r["frame"]*256 % 1 == 0] == original["snapshot"]["samples"],
            "独立复读改变原网格")
    source = dict(original, snapshot=dict(original["snapshot"], samples=rows))
    hint_fixture.validate_source("GUIDED", source["snapshot"], sample_times=audit)
    wanted = [a+j*7/4096 for a in (start+3, start+3.5) for j in (1, 2)]
    require(output["blocked"] == "SOURCE_SAMPLE_LIMIT", "缺少预算拒绝")
    cases = (("fine", "CLOCKS"),) if clocks else (("blind", "BLIND"), ("keys", "KEYS"), ("fine", "GUIDED"))
    for label, case in cases:
        depth, limit = hint_fixture.CASES[case]
        record = output if label == "fine" else output["controls"][label]
        plan, failure = record["plan"], record["refusal"]
        clip, = [c for c in plan["clips"] if c["name"] == name]
        info = clip["key_hints"]
        model = output["adaptive"][label][name]
        require(all(plan[k] == output["plan"][k] for k in ("reference", "guard", "receiver", "adaptive"))
                and not plan["blockers"] and plan["require_independent"] and plan["local_depth"] == 3
                and (plan["key_depth"], plan["sample_limit"]) == (depth, limit)
                and model["local"] == dict(regions=[], depth=3) and model["independent"]["within"]
                and model["probes"]+model["independent"]["count"] == info["minimum_samples"] == limit
                and failure == dict(limit=limit-1, blockers=["SOURCE_SAMPLE_LIMIT"], written=False),
                "候选与独立复核预算不符")
        if not depth:
            require("hints" not in model and not info["count"], "对照意外使用提示")
            continue
        hints = model["hints"]
        require(hints["keys"] == wanted and hints["depth"] == depth and hints["limit"] == limit
                and (info["count"], info["pose"], info["shape"]) == (4, 2, 2)
                and [r["scene_frame"] for r in info["examples"]] == wanted
                and [r["owner"] for r in info["examples"]] == ["pose", "pose", "shape", "shape"]
                and (name == "First" or clip["reverse"] and clip["scale"] == 2), "提示来源、时间或数量异常")
        for r in info["examples"]:
            t = r["scene_frame"]
            expected = 5-(t-11)/2 if name == "Return" and r["owner"] == "pose" else t
            require(r["action_frame"] == expected, "条带逆查或形态时钟错误")
    return source, audit


def _side_grid(output, name, start, end, labels):
    centers = {start+i/8 for i in range(65)}
    for label in labels:
        handoff = output["adaptive_handoffs"][label][name]
        centers.update(p["frame"] for p in handoff["meta"]["adaptive"]["samples"])
    grid = set(_helper("exchange_side_metrics").audit_times(start, end, centers))
    if "protect" in labels:
        adaptive = output["adaptive_handoffs"]["protect"][name]["meta"]["adaptive"]
        grid.update(_helper("exchange_side_residual").bridge_times(start, end, adaptive))
    if "select" in labels:
        adaptive = output["adaptive_handoffs"]["select"][name]["meta"]["adaptive"]
        grid.update(_helper("exchange_side_residual").selection_times(start, end, adaptive))
    if "edge" in labels:
        adaptive = output["adaptive_handoffs"]["edge"][name]["meta"]["adaptive"]
        grid.update(_helper("exchange_side_residual").edge_times(start, end, adaptive),
                    hint_fixture.edge_audit(start))
    if "window" in labels:
        grid.update(hint_fixture.window_audit(start))
    return sorted(grid)


def _side_source(output, name, original, start, end, case):
    plan = output["plan"]
    profiles = settings.SIDE_PROFILES[hint_fixture.side_profile(case)]
    reserve = (48 if "edge" in profiles else 26 if "select" in profiles else 18 if "protect" in profiles else 16)
    clip, = [c for c in plan["clips"] if c["name"] == name]
    refusal = dict(limit=2093, blockers=[], code="SOURCE_SAMPLE_LIMIT", written=False, restored=True)
    require(output["adaptive_handoffs"].keys() == output["adaptive"].keys() == profiles.keys()
            and not plan["require_independent"] and output["blocked"] == "SOURCE_SAMPLE_LIMIT"
            and output["refusal"] == refusal and (plan["key_depth"], plan["sample_limit"]) == hint_fixture.CASES[case]
            and clip["key_hints"]["minimum_samples"] == 2093
            and clip["key_hints"]["neighbor_reserve"] == reserve*((end-start)*8+40)
            and (case in hint_fixture.PLATFORMS or
                 clip["timing_risk"]["target_rate"] == 60 and (start == 1 or clip["reverse"] and clip["scale"] == 2)),
            "邻点预算或动作映射不符")
    rows = output["measured"][name]
    prior = set(hint_fixture.audit_times(start, end))
    legacy = [r for r in rows if r["frame"] in prior]
    require([r for r in legacy if r["frame"]*256 % 1 == 0] == original["snapshot"]["samples"],
            "两侧复读改变原网格")
    hint_fixture.validate_source(case, dict(original["snapshot"], samples=legacy), sample_times=sorted(prior))
    audit = _side_grid(output, name, start, end, profiles)
    if case in hint_fixture.CORNER_CASES:
        audit = sorted(set(audit) | hint_fixture.corner_audit(start))
    if case in (hint_fixture.CLOCK_CASES | hint_fixture.CORNER_CASES):
        audit = sorted(set(audit) | hint_fixture.clock_audit(start))
    if case in hint_fixture.CHAIN_CASES:
        audit = sorted(set(audit) | hint_fixture.chain_audit(start))
    require([r["frame"] for r in rows] == audit, "未复读各组完整邻域")
    return dict(original, snapshot=dict(original["snapshot"], samples=rows)), audit


def _sides(data, source, output, name, start, end, results, *, platform=False):
    side_metrics = _helper("exchange_side_metrics")
    times = {k: {p["frame"] for p in h[name]["meta"]["adaptive"]["samples"]}
             for k, h in output["adaptive_handoffs"].items()}
    seed, kept, corrected = (times[k] for k in ("audit", "prune", "correct"))
    reference = output["adaptive"]["audit"][name]
    # 改变接收帧率会改变可插键的区间，可能没有可安全删除或增加的时刻。
    require(corrected & seed == kept and (platform or kept < seed and kept < corrected),
            "缺少削减、补采或跨档一致性")
    groups = dict(original=[start+i/8 for i in range(65)], seed=seed, removed=seed-kept, kept=kept,
                  added=corrected-kept, final=corrected)
    for mode in ("protect", "select", "edge", "window"):
        if mode in times:
            selected = times[mode]
            groups.update({mode+"_removed": seed-selected, mode+"_kept": seed & selected,
                           mode+"_added": selected-seed, mode+"_final": selected})
    groups["common"] = set(groups["original"]).union(*times.values())
    paired = {}
    if "protect" in times:
        adaptive = output["adaptive_handoffs"]["protect"][name]["meta"]["adaptive"]
        middle = _helper("exchange_side_residual")._schedule(start, end, adaptive)[1][1::2]
    for label, result in results.items():
        run = data["variants"][label]
        profile = "window" if label in ("ramp", "clock", "corners") else label
        if label != "base":
            stats = result["model"]
            info = stats["neighbors"]
            used = reference["neighbors"]["total"]
            guarded = profile in ("protect", "select", "edge", "window")
            limit = 3584 if profile in ("edge", "window") else 3456
            require(info["seed"] == sorted(seed)
                    and (used <= info["total"] <= limit if guarded else info["total"] == used)
                    and all(stats[k] == reference[k] for k in ("hints", "local", "before", "probes"))
                    and run["plan"]["timing"]["adaptive"]["timing_risk"] == output["handoff_risks"][profile][name],
                    "各档选点起点、求值预算或接收键距不符")
            if guarded:
                guard = info["guard"]
                actual = result["corrected"]
                extra = 0
                if profile in ("select", "edge", "window") and "selection_extra" in actual:
                    extra += actual["selection_extra"]["frames"]
                if profile in ("edge", "window") and "edge_extra" in actual:
                    extra += actual["edge_extra"]["frames"]
                require(actual["held_out"]["frames"] == guard["before"]["count"] == guard["after"]["count"] == 1046
                        and actual["protect_holdout"]["frames"] == guard["holdout"]["count"]
                        and actual["bridges"]["frames"]+extra == info["total"]-used,
                        "旧中点、桥接点或保护档复核点的实测数量与交接记录不同")
        result["sides"], errors = side_metrics.evaluate(source, run, groups)
        if "protect" in times and label != "base":
            paired[label] = {t: errors[t] for t in middle}
        if "edge" in times:
            # 取固定位置看平台内外的读数，避免峰值转移掩盖了原退化时刻。
            result["transition"] = side_metrics.transitions(errors, set(middle), start)
        require(result["sides"]["common"]["odd"]["count"] == result["corrected"]["odd"]["frames"],
                "独立半步时刻不符")
    for label in paired.keys()-{"audit"}:
        results[label]["midpoint_changes"] = side_metrics.midpoint_changes(
            paired["audit"], paired[label], middle, adaptive["options"])
    if "select" in results:
        results["select"]["selection"] = _selection(results)
    if "edge" in results:
        # 初选本身可能超限。直接与上批选点逐项比，防止已消除的超差在新档重现。
        prior = side_metrics.midpoint_changes(paired["select"], paired["edge"], middle, adaptive["options"])
        require(prior["count"] == 1046 and not prior["violations"], "平台过渡使选择档的原中点新增或加重超差")
        results["edge"]["edge"] = _edge(results)
    if "window" in results:
        old, new = results["edge"], results["window"]
        info = new["model"]["neighbors"]
        reviewed = side_metrics.midpoint_changes(paired["edge"], paired["window"], middle, adaptive["options"])
        run = data["variants"]["window"]
        sample = output["adaptive_handoffs"]["window"][name]["meta"]["adaptive"]
        src = source["snapshot"]
        spans = _helper("exchange_side_residual").window_ranges(sample, src["fps"]/src["fps_base"])
        require(new["keys"]["inserted"] <= info["limit"] == old["keys"]["inserted"]
                and new["keys"]["original"] == old["keys"]["original"]
                and old["model"]["neighbors"]["total"] == info["total"]
                and not reviewed["violations"] and not new["midpoint_changes"]["violations"]
                and run["plan"]["timing"]["adaptive"]["windows"] == spans
                and run["limits"] == len(spans)*12 and new["restored"],
                "时间窗、实际补采上限、原键、中点或恢复不符")
        new["window"] = dict(vs_edge=_difference(old, new, ("all", "edge_grid", "odd", "odd_eighth",
                              "window_audit", "protect_holdout", "held_out")), limits=run["limits"], review=reviewed)
    if "ramp" in results:
        old, new = results["window"], results["ramp"]
        runs = data["variants"]
        run = runs["ramp"]
        stats = run["plan"]["timing"]["adaptive"]["ramp"]
        scale = hint_fixture.PLATFORMS[data["case"]][0] if name == "Return" else 1.
        review = side_metrics.midpoint_changes(paired["window"], paired["ramp"], middle, adaptive["options"])
        bench = {k: runs[k]["bench"] for k in ("window", "ramp")}
        require(run["plan"]["request"]["ramp_scale"] == scale and old["keys"] == new["keys"]
                and run["keys"] == runs["window"]["keys"] and stats["modifiers"] == run["generators"]
                and stats["window_modifiers"] == runs["window"]["limits"]
                and bench["window"]["calls"] == bench["ramp"]["calls"] > 0
                and all(len(x["ns"]) == 7 and min(x["ns"]) > 0 for x in bench.values())
                and review["count"] == 1046 and not review["violations"] and not new["midpoint_changes"]["violations"],
                "斜坡原键、补采、原中点、修改器或计时不符")
        new["ramp"] = dict(stats, review=review, bench=bench, vs_window=_difference(old, new,
            ("all", "odd", "odd_eighth", "window_audit", "held_out", "protect_holdout")))
    if "clock" in results:
        before, after = ("clock", "corners") if "corners" in results else ("ramp", "clock")
        old, new = results[before], results[after]
        run = runs[after]
        preview = data["preview"]
        full = run["plan"]["timing"]["adaptive"]["clock"]
        compact = preview["plan"]["timing"]["adaptive"]["clock"]
        review = side_metrics.midpoint_changes(paired[before], paired[after], middle, adaptive["options"])
        frames = {label: entry["frames"] for label, entry in (
            (before, runs[before]), (after, run), ("preview", preview))}
        require(run["plan"]["request"]["ramp_scale"] == scale and old["keys"] == new["keys"]
                and run["keys"] == runs[before]["keys"] and preview["restored"]
                and full["full_modifiers"] == run["generators"] >= preview["generators"]
                and not full["integer_preview"] and compact == dict(full, integer_preview=True)
                and frames["preview"]["digest"] == frames[after]["digest"]
                and all(v["count"] == frames["clock"]["count"] > 0 and len(v["ns"]) == 5
                        and min(v["ns"]) > 0 for v in frames.values())
                and review["count"] == 1046 and not review["violations"] and not new["midpoint_changes"]["violations"],
                "宽峰修正或整数预览改变存键、中点保护、播放效果或恢复")
        fields = ("all", "odd", "odd_eighth", "window_audit", "held_out", "protect_holdout",
                  "ramp_grid", "clock_audit", "wide", "narrow")
        if after == "corners":
            fields += ("clock_grid", "corner_audit", "holds", "linear")
            require(full["corner_modifiers"] > 0 and new["corrected"]["on_grid"] == old["corrected"]["on_grid"]
                    and run["plan"]["request"]["corner_frames"] == hint_fixture.corner_frames(name),
                    "原键精度或拐点通道不符")
        new[after] = dict(full, review=review, frames=frames, preview_modifiers=preview["generators"])
        new[after]["vs_"+before] = _difference(old, new, fields)
    if platform:
        clip, = [c for c in output["plan"]["clips"] if c["name"] == name]
        risk = output["platform_risks"][name]
        evaluation = _helper("exchange_platform_metrics").compare(clip, risk, middle, paired, adaptive["options"])
        require(risk["corrected"] == len(corrected) and risk["protected"] == len(times["protect"])
                and risk["midpoints"] == len(middle) and all(
                    evaluation["separate"][k] == results[k]["midpoint_changes"]["violations"]
                    for k in ("correct", "protect")), "预警与交接或实测不一致")
        results["protect"]["platform"] = evaluation


def _selection(results):
    """在同一接收网格比较两档，正差值代表 SELECT 的误差更大。"""
    old, new = results["protect"], results["select"]
    a, b = old["model"]["neighbors"], new["model"]["neighbors"]
    require(a["total"] <= b["total"] <= 3456 and a["guard"]["before"] == b["guard"]["before"]
            and b["count"]-a["count"] == b["total"]-a["total"]
            and old["keys"]["original"] == new["keys"]["original"] and old["restored"] and new["restored"],
            "比较方案的预算、原中点初选、原键或恢复不符")
    changes = new["midpoint_changes"]
    require(changes["count"] == 1046 and not changes["violations"], "新方案使原中点超限或继续恶化")
    return _difference(old, new, ("all", "protect_grid", "held_out", "protect_holdout", "odd", "protect_odd"))


def _edge(results):
    """新档仅可沿用或减少 SELECT 的实际补采数，各档按同一固定网格复读。"""
    new = results["edge"]
    info = new["model"]["neighbors"]
    changes = new["midpoint_changes"]
    require(new["keys"]["inserted"] <= info["limit"] == results["select"]["keys"]["inserted"]
            and info["total"] <= 3584 and changes["count"] == 1046 and not changes["violations"]
            and new["corrected"]["odd_eighth"]["frames"] == 384,
            "平台边缘方案增加补采、超过预算、原中点恶化或遗漏固定复核点")
    comparisons = {}
    for label in ("select", "protect", "audit"):
        old = results[label]
        prior = old["model"]["neighbors"]
        require(prior["total"] <= info["total"] and info["count"]-prior["count"] == info["total"]-prior["total"]
                and (label == "audit" or prior["guard"]["before"] == info["guard"]["before"])
                and old["keys"]["original"] == new["keys"]["original"] and old["restored"] and new["restored"],
                "平台边缘方案与对照的采样计数、原中点、原键或恢复不符")
        comparisons["vs_"+label] = _difference(old, new, (
            "all", "protect_grid", "select_grid", "held_out", "protect_holdout",
            "odd", "protect_odd", "select_odd", "odd_eighth"))
    return comparisons


def _difference(old, new, groups):
    a, b = old["model"]["neighbors"], new["model"]["neighbors"]
    delta = {}
    for group in groups:
        left, right = (v["corrected"][group] for v in (old, new))
        require(left["frames"] == right["frames"] > 0, "两档实测网格不符")
        diff = {k: right[k+"_max"]-left[k+"_max"] for k in ("skin", "tail", "root", "shape", "travel")}
        delta[group] = dict(frames=left["frames"], rotation=right["rotation"]["max"]-left["rotation"]["max"],
                            **diff)
    left, right = (v["sides"]["common"]["all"] for v in (old, new))
    require(left["count"] == right["count"] > 0, "两档邻域计数不符")
    return dict(samples_delta=b["total"]-a["total"], inserted_delta=new["keys"]["inserted"]-old["keys"]["inserted"],
                midpoint_violations=new["midpoint_changes"]["violations"], peak_delta=delta,
                neighborhood=dict(frames=left["count"], peak_delta={k: right["peak"][k]-v
                                                                  for k, v in left["peak"].items()}))


def _platform_clock(case, plan, name, source, inputs, data):
    """从样本标识和 RNA 实读基数核对整条时钟链。形态峰始终使用场景时间。"""
    scale, fps = hint_fixture.PLATFORMS[case]
    pose_scale = scale if name == "Return" else 1.
    src_fps, src_base = source["fps"], source["fps_base"]
    base = hint_fixture.platform_rate(case, src_base)[1]
    request = plan["request"]
    clip, = [c for c in plan["clips"] if c["name"] == name]
    timing = clip["timing_risk"]
    target, native = fps/base, src_fps/src_base
    require(data["case"] == inputs["case"] == case and tuple(data["import_rate"]) == (60, 1.)
            and (request["receiver_fps"], request["receiver_fps_base"]) == (fps, base)
            and src_fps == 30 and abs(src_base-1.001) < 1e-7
            and timing["source_rate"] == native and timing["target_rate"] == target and timing["grid_safe"],
            "样本、源时钟、导入时钟或接收时钟不符")
    start, end = intervals.SPANS[name]
    if name == "Return":
        require(clip["reverse"] is True and clip["scale"] == scale
                and clip["action_window"] == [1, 1+(end-start)/scale], "反向条带缩放或动作窗口不符")
    for owner, factor in (("pose", pose_scale), ("shape", 1.)):
        require(timing[owner]["source_radius"] == .0001*factor
                and timing[owner]["target_radius"] == .0001*native/target, "近键平台半径与时钟不符")
    samples = clip["key_hints"]["examples"]
    wanted = [a+j*7/4096 for a in hint_fixture.windows(start) for j in (1, 2)]
    require([r["scene_frame"] for r in samples] == wanted
            and [r["owner"] for r in samples] == ["pose", "pose", "shape", "shape"], "源双峰提示不符")
    for row in samples:
        t = row["scene_frame"]
        expected = 1+(end-t)/scale if name == "Return" and row["owner"] == "pose" else t
        require(row["action_frame"] == expected, "反向条带逆查或独立形态时钟不符")
    for run in data["variants"].values():
        result = run["plan"]
        require((result["request"]["fps"], result["request"]["fps_base"]) == (fps, base)
                and result["timing"]["target_rate"] == target, "副本未切换到指定接收时钟")
    return fps, base


def verify(folder, src):
    """从源、原始导入和每组保持期间的读数重算。保真不通过的样本仍保留损耗。"""
    clocks = src["case"] == "CLOCKS"
    sides = src["case"] if src["case"] in settings.SIDE_PROFILES else None
    platform = src["case"] in hint_fixture.PLATFORMS
    if platform:
        sides = hint_fixture.side_profile(src["case"])
    scale = hint_fixture.PLATFORMS[src["case"]][0] if platform else 2
    guided = clocks or bool(sides) or src["case"] == "GUIDED"
    sample = hint_fixture if guided else fixture
    fps, removed = intervals._source(folder, src, grids={"x8": 8}, reverse=guided, reverse_scale=scale,
                                     validate=sample.validate_source, cases=sample.CASES)
    output = src["outputs"]["x8"]
    if not guided:
        precision._risks(output["plan"], src["case"])
    readers = src["readers"]
    require(len(readers) == 2 and {r["name"] for r in readers} == intervals.SPANS.keys()
            and all((r["profile"], r["clock"]) == ("x8", "60") for r in readers), "独立片段复读记录不完整")
    pids, validation = [src["pid"]], {}
    for reader in readers:
        data = base._reader(folder, src, reader, output, fps)
        require(data["version"] == src["version"] and data["baseline"] == src["baseline"]
                and data["operator"] == output["plan"]["receiver"]["name"], "复读入口或构建不符")
        pids.append(data["pid"])
        name = reader["name"]
        start, end = intervals.SPANS[name]
        original = base.cut(src["before"], start, end)
        timing = base._timing(data["timing"], src["format"], start, end, fps, 8)
        grid = audit = None
        if guided:
            if sides:
                original, audit = _side_source(output, name, original, start, end, src["case"])
            else:
                original, audit = _hint_source(output, name, original, start, end, clocks=clocks)
            grid = dict(depth=3, regions=[])
            initial = local_metrics.readings(original, data["initial"], start, end, **grid, audit=audit)
        elif "local_depth" in output["plan"]:
            original, grid = _local_source(src["case"], output, name, original, start, end)
            initial = local_metrics.readings(original, data["initial"], start, end, **grid)
        else:
            initial = rotation.metrics.rotation_metrics(original, data["initial"], start, end)
        require(initial["time_max"] < 1e-7, "导入时刻未按绝对秒对齐")
        inputs = json.loads((folder/("read-x8-"+name+"-60")/"expected.json").read_bytes())
        if clocks:
            measure = partial(_measure, source=original, output=output, inputs=inputs, name=name,
                              timing=timing, start=start, end=end, grid=grid, audit=audit)
            results = _helper("exchange_near_review").verify(output, name, data, measure)
            validation[name] = dict(initial=initial, timing=timing, clocks=results)
        else:
            rate = (_platform_clock(src["case"], output["plan"], name, original["snapshot"], inputs, data)
                    if platform else None)
            results = _measure(data, original, output, inputs, name, timing, start, end, grid,
                               audit=audit, sides=sides, clock=rate)
            validation[name] = dict(initial=initial, timing=timing, variants=results)
            if "owned" in results:
                validation[name].update(ownership=results["owned"].pop("ownership"),
                                        pose_scale=scale if name == "Return" else 1.,
                                        import_rate=data["import_rate"], receiver_rate=list(rate))
            elif platform:
                validation[name].update(pose_scale=scale if name == "Return" else 1.,
                                        platform=results["protect"].pop("platform"),
                                        import_rate=data["import_rate"], receiver_rate=list(rate))
                if "select" in results:
                    validation[name]["selection"] = results["select"].pop("selection")
                if "edge" in results:
                    validation[name]["edge"] = results["edge"].pop("edge")
                if "window" in results:
                    validation[name]["window"] = results["window"].pop("window")
                if "ramp" in results:
                    validation[name]["ramp"] = results["ramp"].pop("ramp")
                if "clock" in results:
                    after = "corners" if "corners" in results else "clock"
                    validation[name][after] = results[after].pop(after)
    return dict(format=src["format"], case=src["case"], build=src["build"], processes=pids,
                validation=validation, removed=removed)


def run(blender, output, fmt, case, *, timeout=1200, local=False):
    if (fmt not in _SUFFIX or case not in _CASES
            or type(timeout) is not int or type(local) is not bool
            or not 1 <= timeout <= 3600):
        raise ValueError("格式、样本或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    base._write(root/"start.json", dict(utc=started, fmt=fmt, case=case))
    task = _TASKS.get(case, "LOCAL" if local else "ADAPTIVE")
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant=task+":"+case)
    base._write(root/"elapsed.json", dict(ms=ms))
    result = dict(verify(root, src), started_utc=started, elapsed_ms=ms)
    base._write(root/"receipt.json", result)
    return result


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=_SUFFIX, required=True)
    parser.add_argument("--case", choices=_CASES, required=True)
    parser.add_argument("--local", action="store_true", help="三级局部加密，独立复核通过后导出")
    args = parser.parse_args()
    result = run(args.blender, args.output, args.format, args.case, local=args.local)
    def summary(group):
        if "clocks" in group:
            return {k: dict(skin=v["variants"]["fine"]["corrected"]["all"]["skin_max"],
                            rotation=v["decomposition"]["rotation"]["peak"]) for k, v in group["clocks"].items()}
        if "protect" in group["variants"]:
            variants = {k: dict(inserted=v["keys"]["inserted"], skin=v["corrected"]["all"]["skin_max"],
                            midpoint_skin=v["corrected"]["held_out"]["skin_max"],
                            holdout_skin=v["corrected"]["protect_holdout"]["skin_max"],
                            odd_skin=v["corrected"]["odd"]["skin_max"]) for k, v in group["variants"].items()}
            if "platform" in group:
                variants["platform"] = {k: group["platform"][k] for k in ("actual", "preflight", "handoff", "protection")}
            if "selection" in group:
                variants["selection"] = group["selection"]
            if "edge" in group:
                variants["edge_vs_select"] = group["edge"]["vs_select"]
            if "window" in group:
                variants["window_vs_edge"] = group["window"]["vs_edge"]
            return variants
        return {k: dict(inserted=v["keys"]["inserted"], held_out=v["within"]["held_out"],
                        skin=v["corrected"]["all"]["skin_max"]) for k, v in group["variants"].items()}

    print(json.dumps({name: summary(group) for name, group in result["validation"].items()}))
