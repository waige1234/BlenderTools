"""从两个已核准的活动槽提取局部变换，规划整条目标曲线。只保留值。"""

from ._core import checked
from ._keyframe_data import points
from ._keyframe_state import _channel_guard, _targets
from ._retarget import _rest
from ._rig import pose_bone
from ._transfer_keys import build, grid
from ._transfer_math import local_rest, transform


def _channels(obj, mapping, names, root, writing, issues, *, writable=None):
    targets = _targets(obj)
    result = {}
    for (path, i), curve in checked(mapping.items()):
        target = targets.get(path)
        if not target or target[1] is None:
            issues.append("UNSUPPORTED_CHANNEL")
            continue
        _, bone, prop = target
        if bone not in names:
            continue
        if (prop != "rotation_euler" and (prop != "location" or bone != root)) or not 0 <= i < 3:
            issues.append("UNSUPPORTED_CHANNEL")
            continue
        for reason in _channel_guard(target, curve, i):
            if (writing and (writable is None or (bone, prop, i) in writable)
                    or reason not in ("LOCKED_CHANNEL", "LOCKED_CURVE")):
                issues.append(reason)
        if curve.extrapolation != "CONSTANT":
            issues.append("CURVE_EXTRAPOLATION")
        result[bone, prop, i] = points(curve)
    for name in checked(names):
        p = pose_bone(obj, name)
        if p.rotation_mode != "XYZ":
            issues.append("ROTATION_MODE")
        if not p.bone.use_inherit_rotation or not p.bone.use_local_location or p.bone.inherit_scale != "FULL":
            issues.append("BONE_INHERITANCE")
        if any(v != 1 for v in p.scale):
            issues.append("BONE_SCALE")
        for prop in ("location", "rotation_euler"):
            if any((name, prop, i) not in result and v != 0 for i, v in enumerate(getattr(p, prop))):
                issues.append("STATIC_COMPONENT")
    return result


def _vectors(keys, bone, prop, count):
    columns = [keys.get((bone, prop, i)) for i in range(3)]
    return [[column[j]["value"] if column else 0.0 for column in columns] for j in checked(range(count))]


def arrange(pair, source, target, source_curves, target_curves, scale, compensate):
    """按映射骨的向量组规划，补偿可能使原本为零的分量产生变化，缺少必要曲线时整批阻止。"""
    issues = []
    left = {row["source"] for row in pair["items"]}
    right = {row["target"] for row in pair["items"]}
    inputs = _channels(source, source_curves, left, pair["root"], False, issues)
    outputs = _channels(target, target_curves, right, pair["target_root"], True, issues)
    frames, reasons = grid(list(inputs.values()))
    issues.extend(reasons)
    source_channels = [dict(data_path=pose_bone(source, name).path_from_id(prop), array_index=i)
                       for name, prop, i in checked(inputs)]
    changes, summaries = {}, []
    if not frames:
        return frames, source_channels, summaries, changes, issues
    a, b = _rest(source), _rest(target)
    for row in checked(pair["items"]):
        src, dst = row["source"], row["target"]
        for prop in ("location", "rotation_euler"):
            location = prop == "location"
            if location and src != pair["root"]:
                continue
            # 无源轨且无需补偿时不把目标独有动画误清为零。
            animated = any((src, prop, i) in inputs for i in range(3))
            correction = not location and compensate and row["rest_angle_deg"] > 0.001
            if not animated and not correction:
                if any((dst, prop, i) in outputs for i in range(3)):
                    issues.append("TARGET_ONLY_CHANNEL")
                continue
            values = _vectors(inputs, src, prop, len(frames))
            rows, reasons = transform(local_rest(a, src), local_rest(b, dst), values,
                                      location=location, scale=scale, compensate_rest=compensate)
            issues.extend(reasons)
            path = pose_bone(target, dst).path_from_id(prop)
            for i in range(3):
                column = [v[i] for v in checked(rows)]
                original = outputs.get((dst, prop, i))
                if original is None:
                    if any(abs(v) > 1e-7 for v in column):
                        issues.append("MISSING_TARGET_CHANNEL")
                        summaries.append(dict(source=src, target=dst, data_path=path, array_index=i,
                                              missing=True, changed=False))
                    continue
                planned, reasons = build(frames, column, original)
                issues.extend(reasons)
                changed = bool(planned and original != planned)
                if changed:
                    changes[path, i] = planned
                summaries.append(dict(source=src, target=dst, data_path=path, array_index=i,
                                      missing=False, changed=changed, original_count=len(original),
                                      original_range=[original[0]["frame"], original[-1]["frame"]] if original else None,
                                      planned_count=len(planned), first=column[0], last=column[-1],
                                      minimum=min(column), maximum=max(column)))
    return frames, source_channels, summaries, changes, list(dict.fromkeys(issues))
