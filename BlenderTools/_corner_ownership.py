"""只检查实际绑定的源曲线。把原键及线性段映射到场景时间，不切帧。"""

from math import isfinite

from ._core import QueryError, checked
from ._fcurves import _curves
from ._plans import digest
from ._queries import _ref
from ._shape_drivers import _slot
from ._source_hints import _scene_time, _strip


def _scan(binding, row, paths, start, end, strip, *, curved=False, pose=False):
    if _ref(binding.action) != row["action"] or _slot(binding) != row["slot"]:
        raise QueryError("STALE_PLAN", "源动作或绑定槽已变化")
    channels, seen = [], set()
    low, high = sorted(row["action_range"]) if strip else (start, end)
    for identity, curve in _curves(binding.action, row["slot"]["handle"], None, None):
        key = curve.data_path, curve.array_index
        if (key in seen or curve.data_path not in paths or curve.mute or not curve.is_valid
                or curve.modifiers or curve.sampled_points or len(channels) >= 64):
            raise QueryError("UNSUPPORTED_SOURCE", "逐通道归属要求唯一有效的骨骼或形态键曲线", path=key[0])
        seen.add(key)
        keys, previous, segments = [], None, []
        for p in checked(curve.keyframe_points):
            t, value = p.co
            if (not isfinite(t) or not isfinite(value) or previous is not None and t <= previous.co[0]
                    or p.interpolation != "LINEAR" and not (curved and p.interpolation == "BEZIER")):
                raise QueryError("UNSUPPORTED_SOURCE", "拐点归属只接受按时间严格递增的线性源键", path=key[0])
            if previous is not None and previous.interpolation == "BEZIER" and previous.co[0] < high and t > low:
                from ._component_corners import bezier
                if previous.co[0] <= low or t >= high or len(segments) >= 8:
                    raise QueryError("UNSUPPORTED_SOURCE", "仅支持最多八个完全位于片段内部的贝塞尔段")
                if pose:
                    from ._coupled_corners import mapped
                    segments.append(mapped(previous, p, strip))
                else:
                    segments.append(bezier(previous, p))
            previous = p
            if low <= t <= high:
                scene = _scene_time(strip, t) if strip else t
                keys.append((scene, t, value))
                if len(keys) > 256:
                    raise QueryError("SOURCE_SAMPLE_LIMIT", "每条源曲线最多核对 256 个片内键")
        keys.sort()
        channels.append(dict(bone=paths[key[0]], path=key[0], index=key[1],
                             layer=identity["layer_index"], strip=identity["strip_index"],
                             keys=[[x, t] for x, t, _ in keys],
                             pulses=[b for (a, u, y), (b, v, z), (c, w, q) in zip(keys, keys[1:], keys[2:])
                                     if b-a == c-b == .125 and b*8 % 1 == 0 and (z-y)*(q-z) < 0]))
        if pose:
            channels[-1]["values"] = [y for _, _, y in keys]
        if segments:
            channels[-1]["bezier"] = segments
    return dict(action=row["action"], slot=row["slot"], channels=channels)


def _classify(channels, start, end):
    # 真实短段中的额外八倍采样点可能产生伪平台。整段小于一个步长时由窄峰方案处理。
    times = [{t for t, _ in c["keys"]} for c in channels]
    grid = {start+i/8 for i in range(1, (end-start)*8)}
    candidates, reserved = set(), set()
    pulses = sorted({p for c in channels for p in c["pulses"]})
    for center in pulses:
        reserved.update((center-.125, center, center+.125))
    for frames in times:
        ordered = sorted(frames)
        for a, b in zip(ordered, ordered[1:]):
            if b-a <= 1/256:
                reserved.update((a, b))
            if .125 < b-a <= .25:
                candidates.update(t for t in grid if a <= t <= b)
    focus = sorted(candidates-reserved)
    groups, conflicts = {}, []
    for c, frames in zip(channels, times):
        # 只根据相邻真实键作线性判定，片段外推和缺失的键不能当成连续段。
        c["holds"] = sorted(frames.intersection(focus))
        c["linear"] = [t for t in focus if frames and min(frames) < t < max(frames) and t not in frames]
        groups.setdefault(c["bone"], []).append(c)
    entries = []
    for bone, curves in groups.items():
        entry = dict(bone=bone, holds=[], linear=[])
        for t in focus:
            kinds = {"holds" if t in c["holds"] else "linear" if t in c["linear"] else "unknown" for c in curves}
            if len(kinds) > 1:
                conflicts.append(dict(bone=bone, frame=t))
            elif "unknown" not in kinds:
                entry[next(iter(kinds))].append(t)
        if entry["holds"] or entry["linear"]:
            entries.append(entry)
    return dict(pulse_centers=pulses, corner_frames=entries, conflicts=conflicts, focus=focus)


def inspect(rig, mesh, plan, clip, *, components=False, coupled=False, curvature=False):
    ad = rig.animation_data
    strip = _strip(ad, clip)
    a, b = clip["scene_range"]
    if b-a > 128:
        raise QueryError("SOURCE_SAMPLE_LIMIT", "逐通道归属单片最长 128 帧")
    paths = {p.path_from_id(prop): p.name for p in checked(rig.pose.bones)
             for prop in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle")}
    pose = _scan(strip if strip else ad, clip, paths, a, b, strip, curved=coupled, pose=coupled)
    channels = list(pose["channels"])
    shape = None
    if plan["shape"]["action"]:
        keys = mesh.data.shape_keys
        shape = _scan(keys.animation_data, plan["shape"], {p.path_from_id("value"): None for p in keys.key_blocks},
                      a, b, None, curved=components)
        channels.extend(shape["channels"])
    detail = _classify(channels, a, b)
    if components:
        from ._source_conform import _rest
        roots = [p for p in rig.pose.bones if p.parent is None]
        if len(roots) != 1:
            raise QueryError("UNSUPPORTED_SOURCE", "分量模式需要唯一根骨")
        root = roots[0]
        parts = sorted((c for c in channels if c["bone"] == root.name), key=lambda c: c["index"])
        if ([c["index"] for c in parts] != [0, 1, 2] or not root.bone.use_local_location
                or any(c["path"] != root.path_from_id("location") for c in parts)
                or not coupled and any(c["bone"] != root.name for c in detail["conflicts"])):
            raise QueryError("UNSUPPORTED_SOURCE", "分量模式需要完整根平移，不能混合异步旋转")
        entries = []
        for c in parts:
            if any(t not in c["holds"]+c["linear"] for t in detail["focus"]):
                raise QueryError("UNSUPPORTED_SOURCE", "根平移缺少夹住候选时刻的源键")
            entries.append(dict(bone=root.name, holds=c["holds"], linear=c["linear"]))
        segments = [p for c in channels if c["bone"] is None for p in c.get("bezier", [])]
        if segments and len(shape["channels"]) != 1:
            raise QueryError("UNSUPPORTED_SOURCE", "形态贝塞尔只支持单一活动形态通道")
        for seg in segments:
            x, y = seg[0][0], seg[-1][0]
            if any(x-.001 <= t+.125 and t-.125 <= y+.001 for t in detail["pulse_centers"]):
                raise QueryError("UNSUPPORTED_SOURCE", "宽峰和形态贝塞尔区间重叠")
            for entry in [*channels, *detail["corner_frames"]]:
                if entry["bone"] is None:
                    entry["linear"] = [t for t in entry["linear"] if not x < t < y]
        detail["components"] = dict(root=root.name, axes=[list(v) for v in _rest(rig, root)[0]],
                                    entries=entries, bezier=segments, separated=detail["conflicts"])
        if coupled:
            from ._coupled_corners import capture
            detail["components"]["coupled"] = capture(rig, pose["channels"], detail, a, b, curvature=curvature)
        detail["conflicts"] = []
    return dict(name=clip["name"], scene_range=[a, b], kind=clip["kind"], reverse=clip.get("reverse", False),
                scale=clip.get("scale", 1.), action_range=clip["action_range"], pose=pose, shape=shape,
                **detail)


def bind(report, handoff):
    return dict(report=report, handoff=handoff["digest"], digest=digest((report, handoff["digest"])))


def resolve(record, handoff):
    from . import _clip_corners, _pulse_clock
    try:
        report = record["report"]
        meta = handoff["meta"]
        ok = (record == bind(report, handoff) and report["name"] == meta["name"]
              and report["scene_range"] == [meta["start"], meta["end"]]
              and meta["adaptive"]["options"]["neighbors"] == "WINDOW"
              and not report["conflicts"] and report["scale"] in (.5, 1., 2.)
              and _pulse_clock.valid(report["pulse_centers"]) and _clip_corners.valid(report["corner_frames"]))
        if ok and "components" in report:
            from ._component_corners import valid_segments
            info = report["components"]
            source = sorted((c for c in report["pose"]["channels"] if c["bone"] == info["root"]),
                            key=lambda c: c["index"])
            ok = (info["root"] == meta["adaptive"]["root"] and len(info["entries"]) == 3
                  and [c["index"] for c in source] == [0, 1, 2]
                  and info["entries"] == [{k: c[k] for k in ("bone", "holds", "linear")} for c in source]
                  and all(e["bone"] == info["root"] and _clip_corners.valid([e]) for e in info["entries"])
                  and len(info["axes"]) == 3 and all(len(v) == 3 and all(map(isfinite, v)) for v in info["axes"])
                  and valid_segments(info["bezier"], meta)
                  and info["bezier"] == [s for c in (report["shape"] or {"channels": []})["channels"]
                                         for s in c.get("bezier", [])])
            if ok and "coupled" in info:
                from ._coupled_corners import validate
                ok = validate(report, meta)
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, RecursionError, OverflowError):
        ok = False
    if not ok:
        raise QueryError("INVALID_HANDOFF", "拐点归属不完整、存在冲突或与 WINDOW 交接不匹配")
    return report["scale"], report["pulse_centers"], report["corner_frames"]
