"""同一份八倍采样交换文件，对照按源端实测选择的各档补采记录。"""

from copy import deepcopy


def _limits(a, p, s, m):
    return dict(angle_rad=a, position_m=p, skin_m=s, shape=m, max_keys=128)


PROFILES = dict(loose=_limits(.02, .0002, .0002, .02),
                medium=_limits(.002, .00002, .00002, .002),
                fine=_limits(.0002, .000002, .000002, .0002),
                skin=_limits(.3, .005, .00005, .5))
LOCAL = {k: dict(PROFILES[k], max_keys=256) for k in ("medium", "fine")}
SIDES = {k: dict(LOCAL["fine"], max_keys=40, neighbors=k.upper()) for k in ("audit", "prune", "correct")}
SIDE_PROFILES = {"REDUCE": SIDES, "PROTECT": dict(SIDES, protect=dict(SIDES["correct"], neighbors="PROTECT"))}
SIDE_PROFILES["SELECT"] = dict(SIDE_PROFILES["PROTECT"], select=dict(SIDES["correct"], neighbors="SELECT"))
SIDE_PROFILES["EDGE"] = dict(SIDE_PROFILES["SELECT"], edge=dict(SIDES["correct"], neighbors="EDGE"))


SIDE_PROFILES["WINDOW"] = dict(SIDE_PROFILES["EDGE"], window=dict(SIDES["correct"], neighbors="WINDOW"))


def prepare_sides(params, root, measure, before, *, case="REDUCE"):
    """旧最低预算足够覆盖提示与中点。额外邻键时刻超限时须在写文件前停止并恢复。"""
    import BlenderTools as bt
    from blender_clip_exchange import _error
    from blender_hint_fixture import CASES, PLATFORMS, platform_rate, side_profile
    from blender_phase_one import check, success

    depth, limit = CASES[case]
    minimum = CASES["GUIDED"][1]
    profiles = SIDE_PROFILES[side_profile(case)]
    rate = platform_rate(case, before["snapshot"]["fps_base"]) if case in PLATFORMS else (60, 1.)
    params.update(adaptive=profiles, local_depth=3, key_depth=depth, sample_limit=limit,
                  require_independent=False, receiver_fps=rate[0], receiver_fps_base=rate[1])
    args = dict(params, subdivisions=8, sample_limit=minimum)
    plan = success(bt.plan_clip_exchange(**args))
    check(plan["guard"] and not plan["blockers"] and all(
        c["key_hints"]["minimum_samples"] == minimum for c in plan["clips"]), "neighbor lower bound")
    path = root/"over-limit"
    reply = bt.export_clips(plan=plan, output=str(path), keep=True, timeout=180)
    code = _error(reply, "SOURCE_SAMPLE_LIMIT")
    check(not path.exists() and not path.is_symlink() and not bt._exchange_bundle._pending
          and measure() == before and success(bt.plan_clip_exchange(**args)) == plan, "neighbor budget recovery")
    return dict(limit=minimum, blockers=plan["blockers"], code=code, written=False, restored=True)


def verify_budget(params, root, measure, before):
    import BlenderTools as bt
    from blender_clip_exchange import _error
    from blender_phase_one import check, success

    args = dict(params, subdivisions=8, adaptive=dict(test=dict(PROFILES["fine"], max_keys=0)))
    plan = success(bt.plan_clip_exchange(**args))
    path = root/"over-budget"
    _error(bt.export_clips(plan=plan, output=str(path), keep=True, timeout=120), "SOURCE_BUDGET")
    check(not path.exists() and measure() == before and success(bt.plan_clip_exchange(**args)) == plan,
          "failed export affected source")


def verify_residual(params, root, measure, before):
    import BlenderTools as bt
    from blender_clip_exchange import _error
    from blender_phase_one import check, success

    args = dict(params, subdivisions=8, local_depth=1, require_independent=True)
    plan = success(bt.plan_clip_exchange(**args))
    path = root/"over-limit"
    reply = bt.export_clips(plan=plan, output=str(path), keep=True, timeout=180)
    _error(reply, "SOURCE_RESIDUAL")
    details = reply["error"]["details"]
    check(not details["stats"]["independent"]["within"] and not path.exists()
          and measure() == before and success(bt.plan_clip_exchange(**args)) == plan,
          "failed residual guard affected source")
    return details


def _invalid_edge(handoff):
    """同步篡改采样清单和摘要，分别核对错位复核点、实际键数上限与换值配对。"""
    from BlenderTools._plans import digest
    from blender_hint_fixture import edge_audit

    for field in ("frame", "limit", "shifts"):
        bad = deepcopy(handoff)
        meta = bad["meta"]
        adaptive = meta["adaptive"]
        stats, samples = adaptive["stats"], adaptive["samples"]
        info = stats["neighbors"]
        if field == "frame":
            # 低帧率可能没有新增邻键，此时替换一枚非源动作键的初选键。
            fixed = set(stats["hints"]["keys"]) | {t for pair in info["shifts"] for t in pair}
            row = next(p for p in samples if p["frame"] not in fixed)
            row["frame"] = min(edge_audit(meta["start"]), key=lambda t: (abs(t-row["frame"]), t))
            samples.sort(key=lambda p: p["frame"])
            remaining = {p["frame"] for p in samples}
            info.update(added=sorted(remaining-set(info["seed"])), removed=len(set(info["seed"])-remaining))
        elif field == "limit":
            info["limit"] = len(samples)-1
        else:
            info["shifts"] = [[samples[0]["frame"], samples[0]["frame"]]]
        bad["digest"] = digest(meta)
        yield bad


def compare(data, request, expected, rig, mesh, measure, conform, *, local=False, hints=False, near=False, sides=None):
    import BlenderTools as bt
    from BlenderTools._plans import digest
    from blender_clip_exchange import _error
    from blender_phase_one import check, success
    from blender_rotation import _keys, _conflict

    original = _keys(rig, mesh)
    handoffs = expected["adaptive_handoffs"]
    labels = {"fine"} if near else {"fine", "blind", "keys"} if hints else (LOCAL if local else PROFILES).keys()
    check(handoffs.keys() == (SIDE_PROFILES[sides].keys() if sides else labels), "profiles")
    label = sides.lower() if sides in ("PROTECT", "SELECT", "EDGE", "WINDOW") else "correct" if sides else "fine"
    fine = dict(request, handoff=handoffs[label])
    _error(bt.plan_clip_conform(**fine, rotation_tolerance=.001, timeout=60), "INVALID_ARGUMENT")
    invalid = deepcopy(fine)
    meta = invalid["handoff"]["meta"]
    meta["adaptive"]["samples"][0]["frame"] = meta["start"]
    invalid["handoff"]["digest"] = digest(meta)
    _error(bt.plan_clip_conform(**invalid), "INVALID_HANDOFF")
    if hints and "hints" in fine["handoff"]["meta"]["adaptive"]["stats"]:
        invalid = deepcopy(fine)
        meta = invalid["handoff"]["meta"]
        meta["adaptive"]["stats"]["hints"]["frames"][0] = meta["start"]
        invalid["handoff"]["digest"] = digest(meta)
        _error(bt.plan_clip_conform(**invalid), "INVALID_HANDOFF")
    if local or hints:
        invalid = deepcopy(fine)
        meta = invalid["handoff"]["meta"]
        meta["adaptive"]["stats"]["independent"]["frames"]["skin_m"] = meta["start"]
        invalid["handoff"]["digest"] = digest(meta)
        _error(bt.plan_clip_conform(**invalid), "INVALID_HANDOFF")
    if sides:
        for record in handoffs.values():
            invalid = deepcopy(record)
            meta = invalid["meta"]
            meta["adaptive"]["stats"]["neighbors"]["seed"][0] = meta["start"]
            invalid["digest"] = digest(meta)
            _error(bt.plan_clip_conform(**dict(request, handoff=invalid)), "INVALID_HANDOFF")
    for profile in ("protect", "select", "edge", "window"):
        if profile not in handoffs:
            continue
        invalid = deepcopy(handoffs[profile])
        invalid["meta"]["adaptive"]["stats"]["neighbors"]["guard"]["holdout"]["count"] += 1
        invalid["digest"] = digest(invalid["meta"])
        _error(bt.plan_clip_conform(**dict(request, handoff=invalid)), "INVALID_HANDOFF")
        data["blocked_holdout"] = True
    if "edge" in handoffs:
        for invalid in _invalid_edge(handoffs["edge"]):
            _error(bt.plan_clip_conform(**dict(request, handoff=invalid)), "INVALID_HANDOFF")
        data["blocked_edge"] = True
    if "window" in handoffs:
        invalid = deepcopy(handoffs["window"])
        invalid["meta"]["adaptive"]["stats"]["neighbors"]["windows"] = [[float(invalid["meta"]["start"]), 99.]]
        invalid["digest"] = digest(invalid["meta"])
        _error(bt.plan_clip_conform(**dict(request, handoff=invalid)), "INVALID_HANDOFF")
        data["blocked_window"] = True
    altered = success(bt.plan_clip_conform(**fine, timeout=60))
    altered["timing"]["adaptive"]["inserted"] += 1
    _error(bt.conform_clip(plan=altered, timeout=60), "STALE_PLAN")
    check(original == _keys(rig, mesh), "negative preflight affected keys")
    data.update(original_keys=original, variants={}, blocked=["INVALID_ARGUMENT", "INVALID_HANDOFF", "STALE_PLAN"])

    from blender_hint_fixture import RAMP_CASES, CLOCK_CASES, PLATFORMS, CORNER_CASES, corner_frames
    corners = data.get("case") in CORNER_CASES
    from blender_hint_fixture import OWNERSHIP_CASES
    owned = data.get("case") in OWNERSHIP_CASES
    full = "owned" if owned else "corners" if corners else "clock"
    clock = corners or data.get("case") in CLOCK_CASES
    ramp = clock or data.get("case") in RAMP_CASES

    def inspect(plan, token):
        keys = _keys(rig, mesh)
        if near and label == "fine":
            from blender_near import direct
            run["direct"] = direct(rig, mesh, run["corrected"]["snapshot"]["samples"])
        if plan["timing"].get("adaptive", {}).get("inserted"):
            path = rig.pose.bones["Tip"].path_from_id("rotation_quaternion")

            def frames(rows):
                row, = [r for r in rows if r["path"] == path and r["index"] == 0]
                return {p[0] for p in row["keys"]}

            _conflict(rig, token, min(frames(keys)-frames(data["variants"]["base"]["keys"])))
            run["guards_copy"] = True
        if ramp and label in ("window", "ramp"):
            _benchmark(run, rig, mesh, plan)
        if label in ("ramp", "clock", "corners", "owned", "preview"):
            _generators(run, rig, mesh, token, plan)
            if clock:
                run["frames"] = _frame_test(rig, mesh, plan)
                if label == "preview":
                    check(run["frames"]["digest"] == data["variants"][full]["frames"]["digest"],
                          "preview changed evaluated animation")
        if label == "window":
            from BlenderTools._fcurves import _curves
            spans = plan["timing"]["adaptive"]["windows"]
            mods = []
            for owner in (rig, mesh.data.shape_keys):
                ad = owner.animation_data
                for _, curve in _curves(ad.action, ad.action_slot_handle, None, None):
                    if curve.modifiers:
                        actual = [[m.frame_start, m.frame_end, m.min_x] for m in curve.modifiers]
                        check(actual == spans and all(m.max_x == m.min_x and m.use_restricted_range
                              and m.use_min_x and m.use_max_x and m.is_valid for m in curve.modifiers), "limits")
                        mods.extend(curve.modifiers)
            check(len(mods) == 12*len(spans), "modifier count")
            if mods:
                mod = mods[0]
                try:
                    mod.mute = True
                    _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
                    check(mod.mute, "modifier edit overwritten")
                finally:
                    mod.mute = False
                name = mod.name
                try:
                    mod.name = "BT_Modified"
                    _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
                finally:
                    mod.name = name
                check(mod.name == name, "modifier name was not restored")
            run["limits"] = len(mods)
        return keys

    variants = [("base", request["handoff"]), *handoffs.items()]
    if ramp:
        variants.append(("ramp", handoffs["window"]))
        _error(bt.plan_clip_conform(**request, ramp_scale=1.), "INVALID_ARGUMENT")
    if clock:
        variants.append(("clock", handoffs["window"]))
        if corners:
            variants.append(("corners", handoffs["window"]))
        variants.append(("preview", handoffs["window"]))
    if owned:
        variants = [("base", request["handoff"])] + [
            (label, handoffs["window"]) for label in ("clock", "corners", "owned", "preview")]
        invalid = deepcopy(expected["source_corners"])
        invalid["report"]["scale"] = 3.
        _error(bt.plan_clip_conform(**dict(request, handoff=handoffs["window"], source_corners=invalid)),
               "INVALID_HANDOFF")
    for label, handoff in variants:
        run = dict(initial=data["initial"])
        params = dict(request, handoff=handoff)
        if label in ("ramp", "clock", "corners", "preview"):
            params["ramp_scale"] = PLATFORMS[data["case"]][0] if data["name"] == "Return" else 1.
        if corners and label in ("corners", "preview"):
            params["corner_frames"] = corner_frames(data["name"])
        if label in ("clock", "corners", "preview"):
            params.update(pulse_centers=[handoff["meta"]["start"]+5.125], integer_preview=label == "preview")
        if owned and label in ("owned", "preview"):
            params = dict(request, handoff=handoff, source_corners=expected["source_corners"],
                          integer_preview=label == "preview")
        conform(run, params, rig, measure, inspect=inspect)
        del run["initial"]
        check(original == _keys(rig, mesh) and not bt._clip_conform._pending, "key or receipt recovery")
        if label == "preview":
            check(run.pop("keys") == data["variants"][full]["keys"], "preview changed keys")
            del run["corrected"]
            data["preview"] = run
        else:
            data["variants"][label] = run


def _curves(rig, mesh):
    from BlenderTools._fcurves import _curves
    for owner in (rig, mesh.data.shape_keys):
        ad = owner.animation_data
        for _, curve in _curves(ad.action, ad.action_slot_handle, None, None):
            yield ad.action_slot_handle, curve


def _benchmark(run, rig, mesh, plan):
    from time import perf_counter_ns
    timing = plan["timing"]
    rate = timing["target_rate"]
    meta = plan["request"]["handoff"]["meta"]
    ratio = rate/(meta["fps"]/meta["fps_base"])
    curves = [c for _, c in _curves(rig, mesh)]
    frames = [(meta["start"]+3+x/32768)*ratio for x in range(128)]
    frames += [x+.5*ratio for x in frames]
    # 整个活动槽相同顺序重复求值。计入 Python 调用开销，不含帧切换与依赖图。
    elapsed = []
    for _ in range(8):
        t = perf_counter_ns()
        for c in curves:
            evaluate = c.evaluate
            for x in frames:
                evaluate(x)
        elapsed.append(perf_counter_ns()-t)
    run["bench"] = dict(calls=len(curves)*len(frames), ns=elapsed[1:])


def _generators(run, rig, mesh, token, plan):
    import BlenderTools as bt
    from BlenderTools._plans import digest
    from blender_clip_exchange import _error
    from blender_phase_one import check
    actual = []
    mods = []
    for slot, curve in _curves(rig, mesh):
        if not curve.modifiers:
            continue
        values = []
        for m in curve.modifiers:
            if m.type == "ENVELOPE":
                check(m.use_restricted_range and m.is_valid and not m.mute and not m.use_influence
                      and all(p.min == p.max or (m.default_min, p.min, p.max) == (0., 0., 1.)
                              for p in m.control_points), "envelope")
                values.append([m.frame_start, m.frame_end, [
                    [p.frame, p.min, p.max] if m.default_min == 0. else [p.frame, p.min]
                    for p in m.control_points]])
                mods.append(m)
                continue
            check(m.type == "GENERATOR" and m.use_restricted_range and m.is_valid and not m.mute
                  and not m.use_additive and not m.use_influence and m.coefficients[1] == 0., "ramp generator")
            values.append((m.frame_start, m.frame_end, m.blend_in, m.coefficients[0]))
            mods.append(m)
        actual.append((slot, curve.data_path, curve.array_index, values))
    stats = plan["timing"]["adaptive"]["ramp"]
    check(len(mods) == stats["modifiers"] and len(actual) == stats["channels"], "generator count")
    # 曲线遍历顺序可因格式而异，按计划的骨名和通道顺序核对。
    actual.sort(key=lambda row: (not row[1].startswith("pose."), row[1], row[2]))
    check(digest(actual) == stats["digest"], "ramp plan differs from curves")
    run["generators"] = len(mods)
    run["schedule"] = actual
    if not mods:
        check(plan["request"].get("integer_preview"), "missing generators")
        return
    m = mods[0]
    if m.type == "ENVELOPE":
        values = [p.min for p in m.control_points]
        try:
            m.control_points.foreach_set("min", [values[0]-.1, *values[1:]])
            _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
            check(m.control_points[0].min != values[0], "envelope conflict overwritten")
        finally:
            m.control_points.foreach_set("min", values)
        return
    value = m.coefficients[0]
    try:
        m.coefficients[0] = value+.1
        _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
        check(m.coefficients[0] != value, "generator conflict overwritten")
    finally:
        m.coefficients[0] = value


def _frame_test(rig, mesh, plan):
    import bpy
    from math import ceil, floor
    from time import perf_counter_ns
    from BlenderTools._plans import digest
    scene = bpy.context.scene
    original = scene.frame_current, scene.frame_subframe
    a, b = plan["timing"]["target_range"]
    frames = range(ceil(a), floor(b)+1)
    values, elapsed = [], []
    try:
        for t in frames:
            scene.frame_set(t)
            deps = bpy.context.evaluated_depsgraph_get()
            bones = rig.evaluated_get(deps).pose.bones
            obj = mesh.evaluated_get(deps)
            values.append(([list(p.tail) for p in bones], [list(obj.matrix_world @ v.co) for v in obj.data.vertices],
                           mesh.data.shape_keys.key_blocks[1].value))
        for _ in range(5):
            start = perf_counter_ns()
            for t in frames:
                scene.frame_set(t)
            elapsed.append(perf_counter_ns()-start)
    finally:
        scene.frame_set(original[0], subframe=original[1])
    return dict(count=len(frames), ns=elapsed, digest=digest(values))
