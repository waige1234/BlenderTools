"""独立片段的时钟和键间对照。写入仅限工厂后台测试进程。"""

from contextlib import ExitStack
import json
from pathlib import Path
import traceback

import bpy
import BlenderTools as bt
from blender_phase_one import check, success
from blender_clip_exchange import CLIPS, _error
from blender_variant_exchange import _times
import blender_clip_variants as variants
import blender_dependencies as sample
from tools import run_dependency_test as files
from tools.run_exchange_test import _stage, _SUFFIX
from exchange_clip_timing import inspect_timing


_CLOCKS = {"24": (24, 1.), "match": variants.rate("COMBINED"), "60": (60, 1.)}
_GRIDS = {"x1": 1, "x2": 2, "x4": 4, "x8": 8}
_SIDES = {"SIDES": "REDUCE", "GUARDED": "PROTECT", "PLATFORM": "PROTECT"}
_HINTS = ("HINT", "NEAR", *_SIDES)
_ADAPTIVE = ("ADAPTIVE", "LOCAL", *_HINTS)
_PRECISE = ("PRECISION", *_ADAPTIVE)


def _ticks(start, end, intervals, rotation):
    if rotation:
        from exchange_rotation_metrics import TICKS
        return [start+i/TICKS for i in range((end-start)*TICKS+1)]
    if intervals:
        return [start+i/32 for i in range((end-start)*32+1)]
    return _times(start, end)


def _conform(data, request, rig, measure, *, inspect=None):
    scene = bpy.context.scene

    def ids():
        return (rig.data.session_uid, sorted(a.session_uid for a in bpy.data.actions),
                sorted(a.session_uid for a in bpy.data.armatures))

    def preflight():
        return success(bt.plan_clip_conform(**request, timeout=60))

    original = ids()
    plan = preflight()
    bad = dict(request, handoff=dict(request["handoff"], digest="0"*64))
    _error(bt.plan_clip_conform(**bad), "INVALID_HANDOFF")
    # 模拟长度一致而方向相反的参考端点，检查不可用长度调整掩盖的差异。
    from BlenderTools._plans import digest
    flipped = json.loads(json.dumps(request))
    ref = flipped["handoff"]["meta"]
    leaf = "Tip" if "Tip" in ref["tails"] else "Side"
    ref["tails"][leaf] = [2*h-t for h, t in zip(ref["heads"][leaf], ref["tails"][leaf], strict=True)]
    flipped["handoff"]["digest"] = digest(ref)
    if "source_corners" in flipped:
        from BlenderTools._corner_ownership import bind
        _error(bt.plan_clip_conform(**flipped), "INVALID_HANDOFF")
        flipped["source_corners"] = bind(flipped["source_corners"]["report"], flipped["handoff"])
    _error(bt.plan_clip_conform(**flipped), "CLIP_RIG")
    scene.frame_set(5)
    _error(bt.conform_clip(plan=plan, timeout=60), "STALE_PLAN")
    scene.frame_set(3, subframe=.25)
    preview = success(bt.conform_clip(plan=plan, timeout=120))
    check(preview["restored"] and ids() == original and measure() == data["initial"]
          and preflight() == plan, "preview changed import")
    token = success(bt.conform_clip(plan=json.loads(json.dumps(plan)), keep=True, timeout=120))["token"]
    try:
        changed = ids()
        check((original[0] != changed[0]) == bool(plan["leaf"]["changes"]) and
              set(original[1]) < set(changed[1]), "missing copies")
        data["corrected"] = measure()
        if inspect:
            data["keys"] = inspect(plan, token)
        scene.frame_set(6)
        try:
            _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
            check(ids() == changed and scene.frame_current == 6, "restore overrode conflict")
        finally:
            scene.frame_set(3, subframe=.25)
    finally:
        success(bt.restore_clip(token=token, timeout=120))
    _error(bt.restore_clip(token=token), "INVALID_TOKEN")
    check(ids() == original and measure() == data["initial"] and preflight() == plan, "restore mismatch")
    data.update(plan=plan, restored=True, guards=dict(stale=True, preview=True, conflict=True, replay=True,
                                                      direction=True))


def _read(fmt, root, profile, name, clock, *, task):
    intervals, rotation = task != "FIDELITY", task == "ROTATION" or task in _PRECISE
    clip, = [c for c in CLIPS if c["name"] == name]
    valid = profile in _GRIDS and clock == "60" if intervals else profile in ("raw", "dense") and clock in _CLOCKS
    check(valid and
          root.name == "read-"+profile+"-"+name+"-"+clock, "unexpected reader")
    folder = root.parent/profile/name
    source = root.parent/"BT_Color.png"
    expected = json.loads((root/"expected.json").read_text(encoding="utf8"))
    check(not source.exists() and not source.is_symlink() and
          files.manifest(folder, fmt) == expected["files"], "reader inputs")
    start, end = clip["start"], clip["end"]
    fps, rate = expected["fps"], _CLOCKS[clock]
    n = _GRIDS[profile] if intervals else (4 if profile == "dense" else 1)
    timing = inspect_timing(folder, fmt, start*n, end*n, fps*n)
    path = folder/("sample"+_SUFFIX[fmt])
    imported = []

    def readback(fmt, rig, mesh):
        imported.extend((rig, mesh))
        return {}

    data = sample.stage("import", fmt, path, "REFERENCE", import_rate=rate, readback=readback,
                        import_options=expected["options"])
    rig, mesh = imported
    scene = bpy.context.scene
    if expected.get("case") == "M2_60":
        from blender_hint_fixture import roll_receiver
        data["roll"] = roll_receiver(rig, mesh)
    scene.frame_set(3, subframe=.25)

    times = _ticks(start, end, intervals, rotation)
    if task == "LOCAL":
        from exchange_local_metrics import times as local_times
        grid = expected["adaptive_handoffs"]["fine"]["meta"]["adaptive"]["stats"]["local"]
        times = local_times(start, end, **grid)
    elif task in _SIDES:
        from blender_hint_fixture import side_times, CLOCK_CASES, CORNER_CASES
        times = side_times(start, end, expected["adaptive_handoffs"], clock=expected.get("case") in CLOCK_CASES,
                           corners=expected.get("case") in CORNER_CASES)
    elif task in _HINTS:
        from blender_hint_fixture import audit_times
        times = audit_times(start, end)

    def measure():
        ratio = (scene.render.fps/scene.render.fps_base)/fps
        actual = sample.measure(fmt, rig, mesh, times=[f*ratio for f in times], all_bones=True,
                                precision=task in _PRECISE)
        for t, row in zip(times, actual["snapshot"]["samples"], strict=True):
            row["frame"], row["received_frame"] = t, row["frame"]
        return actual

    data.update(name=name, clock=clock, profile=profile, import_rate=rate, timing=timing, initial=measure())
    if profile == "dense" or intervals:
        sides = _SIDES.get(task)
        if task == "PLATFORM":
            from blender_hint_fixture import platform_rate, side_profile
            data["case"] = expected["case"]
            rate = platform_rate(data["case"], expected["handoff"]["meta"]["fps_base"])
            sides = side_profile(data["case"])
        request = dict(rig_uid=rig.session_uid, mesh_uid=mesh.session_uid, handoff=expected["handoff"],
                       filepath=str(path), fps=rate[0], fps_base=rate[1])
        if task == "NEAR":
            from blender_near import compare_clocks
            compare_clocks(data, request, expected, rig, mesh, measure, _conform)
        elif task in _ADAPTIVE:
            from blender_adaptive import compare
            compare(data, request, expected, rig, mesh, measure, _conform, local=task == "LOCAL",
                    hints=task in _HINTS, sides=sides)
        elif rotation:
            from blender_rotation import compare
            check(profile == "x8", "rotation grid")
            if task == "PRECISION":
                meta = request["handoff"]["meta"]
                # 在同一份导入上切换最终时钟，避免引入导入器重采样的差异。
                data["clocks"] = {}
                for key, rate in (("match", (meta["fps"], meta["fps_base"])), ("60", (60, 1.))):
                    group = dict(initial=data["initial"])
                    compare(group, dict(request, fps=rate[0], fps_base=rate[1]), rig, mesh, measure, _conform,
                            tolerances={"base": None, "2e-5": 2e-5})
                    del group["initial"]
                    data["clocks"][key] = group
            else:
                compare(data, request, rig, mesh, measure, _conform)
        else:
            _conform(data, request, rig, measure)
        if intervals and not rotation:
            from blender_interval_axes import probe_axis
            data["axis_probe"] = probe_axis(rig, request, data["plan"])
            check(measure() == data["initial"] and success(bt.plan_clip_conform(**request, timeout=60)) == data["plan"],
                  "axis probe changed the received character")
    check(data["files"] == expected["files"] == files.manifest(folder, fmt), "changed assets")
    return data


def _exercise(fmt, root, source, case, task):
    intervals, rotation = task != "FIDELITY", task == "ROTATION" or task in _PRECISE
    if task in _PRECISE:
        if task in _HINTS:
            import blender_hint_fixture as fixture
        else:
            import blender_precision as fixture
        profiles, clocks = (("x8", 8),), ("60",)
    elif intervals:
        import blender_interval_axes as fixture
        profiles, clocks = ((("x8", 8),) if rotation else _GRIDS.items()), ("60",)
    else:
        fixture = variants
        profiles, clocks = (("dense", 4), ("raw", None)), _CLOCKS
    rig, mesh = fixture.setup(source, case)
    scene = bpy.context.scene
    scene.frame_set(4, subframe=.25)

    def measure():
        return sample.measure(fmt, rig, mesh, times=_ticks(1, 19, intervals, rotation), all_bones=True,
                              precision=task in _PRECISE)

    before = measure()
    if task == "ROTATION":
        from exchange_rotation_metrics import validate_source
        validate_source(case, before["snapshot"])
    else:
        fixture.validate_source(case, before["snapshot"])
    params = dict(files.parameters(fmt, "AXES")["plan"], clips=CLIPS)
    del params["root_bone"]
    if task in _SIDES:
        from blender_adaptive import prepare_sides
        if case in fixture.OWNERSHIP_CASES:
            params["inspect_corners"] = ("CURVATURE" if case[0] in "KBNF" else
                                         "COUPLED" if case in fixture.COUPLED_CASES else
                                         "COMPONENTS" if case in fixture.COMPONENT_CASES else True)
            if case in fixture.COMPONENT_CASES and case[1:] in fixture.COMPONENT_LIMITS:
                first, last = fixture.COMPONENT_LIMITS[case[1:]]
                params["component_limits"] = dict(First=first, Return=last)
        refusal = prepare_sides(params, root, measure, before, case=case)
    elif task in _HINTS:
        refusal = fixture.prepare(params, case, root)
        if task == "NEAR":
            from blender_near import prepare_clocks
            preflights = prepare_clocks(params, root, scene)
    elif task in ("ADAPTIVE", "LOCAL"):
        from blender_adaptive import LOCAL, PROFILES, verify_budget, verify_residual
        params["adaptive"] = LOCAL if task == "LOCAL" else PROFILES
        if task == "LOCAL":
            params.update(local_depth=3, require_independent=True)
        if task == "LOCAL" and case in ("BOTH", "EASE"):
            refusal = verify_residual(params, root, measure, before)
        else:
            verify_budget(params, root, measure, before)
            refusal = None
    image_id = files.identity(source)
    readers, outputs = [], {}

    def cleanup(output, receipt):
        output["cleanup"] = success(bt.restore_exchange(receipt=receipt, timeout=120))
        check(sorted(receipt["files"]) == sorted(output["cleanup"]["removed"]), "incomplete cleanup")

    with ExitStack() as stack:
        for profile, n in profiles:
            plan = success(bt.plan_clip_exchange(**params, subdivisions=n))
            check(not plan["blockers"] and plan["guard"], plan["blockers"])
            result = success(bt.export_clips(plan=plan, output=str(root/profile), keep=True,
                                             timeout=360 if task == "PLATFORM" else 120))
            receipt = result["receipt"]
            output = outputs[profile] = dict(plan=plan, files=receipt["files"])
            stack.callback(cleanup, output, receipt)
            if task in _ADAPTIVE:
                blocked = "SOURCE_SAMPLE_LIMIT" if task in _HINTS else "SOURCE_RESIDUAL" if refusal else "SOURCE_BUDGET"
                output.update(adaptive=result["adaptive"], adaptive_handoffs=result["adaptive_handoffs"], blocked=blocked)
            if task == "NEAR":
                check(plan == preflights["60"] and result["clips"] == plan["clips"], "clock review changed")
                output.update(preflights=preflights, handoff_risks=result["handoff_risks"])
            if task in _SIDES:
                output["handoff_risks"] = result["handoff_risks"]
            if task == "PLATFORM":
                output["platform_risks"] = result["platform_risks"]
                if case in fixture.OWNERSHIP_CASES:
                    output["corner_reports"] = result["corner_reports"]
                    for c in plan["clips"]:
                        r = output["corner_reports"]["window"][c["name"]]["report"]
                        first = c["name"] == "First"
                        check(r == c["corner_ownership"] and r["pose"]["slot"] == c["slot"]
                              and r["shape"]["slot"] == plan["shape"]["slot"] and not r["conflicts"]
                              and r["pulse_centers"] == [6.125 if first else 16.125], "source ownership")
                        for channel in r["pose"]["channels"] + r["shape"]["channels"]:
                            side = channel["bone"] == "Side"
                            holds = ([] if first else [15.]) if side else ([4.25] if first else [14.75, 15.])
                            middle = 4.125 if first else 14.875
                            split = case[0] in "YJZMKBNF" and channel["bone"] == "Root" and channel["index"] == 0
                            curved = case[0] in "YJZMKBNF" and channel["bone"] is None
                            if case[0] in "ZMKBNF" and channel["bone"] == "Tip" and channel["index"] == 0:
                                holds = [4.25 if first else 15.]
                                curved = split = True
                            if case in ("B2_60", "N2_60", "F2_60") and side:
                                holds = [4.25, 4.375] if first else [15.]
                                check(channel["path"].endswith(".rotation_quaternion") and
                                      bool(channel.get("bezier")) == (channel["index"] == 3), "WXYZ channels")
                            elif split:
                                holds = sorted(holds+[middle])
                            check(channel["holds"] == holds and (middle in channel["linear"]) == (not split and not curved)
                                  and (case in ("B2_60", "N2_60", "F2_60") and side or bool(channel.get("bezier")) == curved),
                                  "source channel mismatch")
                            for t, key in channel["keys"]:
                                check(t == (19-(key-1)*c["scale"] if not first and channel["bone"] else key),
                                      "incorrect strip clock")
                clip, = [c for c in plan["clips"] if c["name"] == "Return"]
                scale, _ = fixture.PLATFORMS[case]
                check(clip["reverse"] and clip["scale"] == scale
                      and clip["action_range"] == [1+8/scale, 1], "NLA source mapping")
                check((plan["request"]["receiver_fps"], plan["request"]["receiver_fps_base"])
                      == fixture.platform_rate(case, scene.render.fps_base), "receiver clock")
            if task == "LOCAL" or task in _HINTS:
                from exchange_local_metrics import times as local_times
                output.update(refusal=refusal, measured={})
                for clip in CLIPS:
                    start, end, name = clip["start"], clip["end"], clip["name"]
                    if task == "LOCAL":
                        times = local_times(start, end, **output["adaptive"]["fine"][name]["local"])
                    elif task in _SIDES:
                        handoffs = {k: v[name] for k, v in output["adaptive_handoffs"].items()}
                        if "edge" in handoffs:
                            edge = handoffs["edge"]["meta"]["adaptive"]
                            selected = handoffs["select"]["meta"]["adaptive"]
                            info = edge["stats"]["neighbors"]
                            check(len(edge["samples"]) <= info["limit"] == len(selected["samples"])
                                  and info["total"] <= params["sample_limit"],
                                  "edge exceeded selected keys or sample limit")
                            rows = {p["frame"]: p for p in edge["samples"]}
                            for v, b in info["shifts"]:
                                check(v != b and v in rows and b in rows
                                      and all(rows[v][k] == rows[b][k] for k in ("root", "rotations", "shape")),
                                      "edge pair missing or values differ")
                        times = fixture.side_times(start, end, handoffs, clock=case in fixture.CLOCK_CASES,
                                                   corners=case in fixture.CORNER_CASES)
                    else:
                        times = fixture.audit_times(start, end)
                    reading = sample.measure(fmt, rig, mesh, times=times, all_bones=True, precision=True)
                    if task in _HINTS:
                        # 既有解析运动只覆盖旧网格。额外两侧的读数直接取自求值场景。
                        audit = fixture.audit_times(start, end)
                        wanted = set(audit)
                        rows = [r for r in reading["snapshot"]["samples"] if r["frame"] in wanted]
                        fixture.validate_source(case, dict(reading["snapshot"], samples=rows), sample_times=audit)
                    output["measured"][name] = reading["snapshot"]["samples"]
            if n:
                output["handoffs"] = result["handoffs"]
            if task == "HINT":
                fixture.controls(output, rig, mesh, root)
            check(result["source_restored"] and measure() == before and
                  success(bt.plan_clip_exchange(**params, subdivisions=n)) == plan, "source changed")
        check(files.identity(source) == image_id and source.read_bytes() == files.png(), "texture changed")
        source.unlink()
        for profile, output in outputs.items():
            for c in CLIPS:
                name = c["name"]
                manifest = files.manifest(root/profile/name, fmt)
                check(manifest == {k.split("/", 1)[1]: v for k, v in output["files"].items()
                                   if k.startswith(name+"/")}, "manifest mismatch")
                for clock in clocks:
                    reader = root/("read-"+profile+"-"+name+"-"+clock)
                    reader.mkdir()
                    (reader/"assets").mkdir()
                    plan = output["plan"]
                    expected = dict(files=manifest, fps=plan["review"]["fps_effective"],
                                    handoff=output.get("handoffs", {}).get(name), options=plan["receiver"]["options"])
                    if task in _ADAPTIVE:
                        expected["adaptive_handoffs"] = {k: v[name] for k, v in output["adaptive_handoffs"].items()}
                    if task == "PLATFORM":
                        expected["case"] = case
                        if case in fixture.OWNERSHIP_CASES:
                            expected["source_corners"] = output["corner_reports"]["window"][name]
                    files._write(reader/"expected.json", expected)
                    timeout = 900 if task == "PLATFORM" else 480 if rotation else 240
                    data, ms = _stage(Path(bpy.app.binary_path), reader, "import", fmt, 1, timeout,
                                      variant=":".join((task, profile, name, clock)))
                    check(data["build"] == bpy.app.build_hash.decode() and data["name"] == name, "wrong reader")
                    readers.append(dict(name=name, profile=profile, clock=clock, pid=data["pid"], elapsed_ms=ms))
    check(all(not (root/p).exists() for p in outputs) and measure()["snapshot"] == before["snapshot"]
          and scene.frame_current == 4 and scene.frame_subframe == .25, "exchange recovery")
    if task == "PLATFORM" and case in (fixture.EDGE_CASES | fixture.WINDOW_CASES | fixture.RAMP_CASES | fixture.CLOCK_CASES | fixture.CORNER_CASES):
        # 普通恢复快照没有覆盖平台边沿。文件清理后再核对两段所有独立错位读数。
        for clip in CLIPS:
            times = fixture.edge_audit(clip["start"])
            if case in (fixture.WINDOW_CASES | fixture.RAMP_CASES | fixture.CLOCK_CASES | fixture.CORNER_CASES):
                times.update(fixture.window_audit(clip["start"]))
            if case in fixture.CORNER_CASES:
                times.update(fixture.corner_audit(clip["start"]))
            if case in (fixture.CLOCK_CASES | fixture.CORNER_CASES):
                times.update(fixture.clock_audit(clip["start"]))
            prior = outputs["x8"]["measured"][clip["name"]]
            restored = sample.measure(fmt, rig, mesh, times=sorted(times), all_bones=True, precision=True)
            check(restored["snapshot"]["samples"] == [row for row in prior if row["frame"] in times]
                  and scene.frame_current == 4 and scene.frame_subframe == .25, "edge source recovery")
    return dict(case=case, before=before, source=image_id, restored=True, readers=readers, outputs=outputs)


def stage(mode, fmt, root, parts, *, task="FIDELITY"):
    try:
        if mode == "import":
            check(len(parts) == 3, "reader arguments")
            return _read(fmt, root, *parts, task=task)
        if task == "PLATFORM":
            from blender_hint_fixture import PLATFORMS as allowed
        elif task in _SIDES:
            allowed = (_SIDES[task],)
        elif task == "NEAR":
            allowed = ("CLOCKS",)
        elif task == "HINT":
            allowed = ("GUIDED",)
        elif task in _PRECISE:
            from blender_precision import CASES as allowed
        else:
            allowed = ("COMBINED", "TILTED") if task != "FIDELITY" else ("ALL",)
        check(mode == "export" and len(parts) == 1 and parts[0] in allowed, "export arguments")
        source = root/"BT_Color.png"
        with source.open("xb") as f:
            f.write(files.png())
        initial = files.identity(source)
        try:
            return _exercise(fmt, root, source, parts[0] if task != "FIDELITY" else "COMBINED", task)
        finally:
            if source.exists() and files.identity(source) == initial:
                source.unlink()
    except Exception:
        files._write(root/"trace.json", dict(trace=traceback.format_exc()))
        raise
