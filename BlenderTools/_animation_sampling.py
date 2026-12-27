"""按绑定遍历曲线。只反算普通顶层条带，不将原始键时刻解释为最终求值。"""

from collections import Counter
from hashlib import sha256
from math import floor, isfinite

from ._core import QueryError, checked
from ._exchange_formats import on_grid
from ._fcurves import _curves, _key
from ._nla_time import _inverse, _layout_error
from ._plans import digest


_FIELDS = ("frame", "value", "interpolation", "handle_left", "handle_right",
           "handle_left_type", "handle_right_type", "easing", "amplitude", "back", "period")


def mapping(link, binding):
    if binding["kind"] == "ACTIVE":
        return "DIRECT", None
    if len(binding["path"]) != 1:
        return "UNKNOWN", "NESTED_STRIP"
    reason = _layout_error(link)
    if reason or link.use_animated_time:
        return "UNKNOWN", reason or "ANIMATED_TIME"
    return "LINEAR", None


def _times(link, mode, frame):
    if mode == "DIRECT":
        yield frame
        return
    offset = 0
    while True:
        page = _inverse(link, frame, offset, 128)
        yield from checked(page["items"])
        offset = page["next_offset"]
        if offset is None:
            return


def _event(frame, grid, receiver_fps, seen):
    if not grid["start"] <= frame <= grid["end"]:
        return None, None, ["outside"]
    issues = [] if on_grid(frame, grid) else ["off_grid"]
    relative = (frame-grid["start"])*receiver_fps/grid["fps_effective"]
    nearest = floor(relative+.5)
    if abs(relative-nearest) > 1e-5:
        issues.append("receiver_off_grid")
    previous = seen.setdefault(nearest, frame)
    conflict = previous if previous != frame else None
    if conflict is not None:
        issues.append("receiver_collisions")
    return relative, conflict, issues


def _path_valid(owner, curve):
    try:
        value = owner.path_resolve(curve.data_path)
    except (ValueError, AttributeError):
        return False
    try:
        size = len(value)
    except TypeError:
        size = 1
    return 0 <= curve.array_index < size


def scan(owner, link, binding, slot, grid, receiver_fps, limit, unsupported):
    mode, reason = ("UNKNOWN", unsupported) if unsupported else mapping(link, binding)
    counts = Counter()
    counts["unknown_mapping"] = int(reason is not None)
    curves, examples = [], []
    risk_events = 0
    signature = sha256()
    if slot is not None:
        for identity, curve in _curves(link.action, slot["handle"], None, None):
            muted = curve.mute or bool(curve.group and curve.group.mute)
            valid = curve.is_valid and _path_valid(owner, curve)
            counts.update(dict(curves=1, muted_curves=int(muted), invalid_curves=int(not valid),
                               empty_curves=int(curve.is_empty), modified_curves=int(bool(curve.modifiers)),
                               sampled_curves=int(bool(curve.sampled_points))))
            summary = dict(identity, muted=muted, valid=valid, keys=len(curve.keyframe_points),
                           samples=len(curve.sampled_points), extrapolation=curve.extrapolation,
                           modifiers=[m.type for m in checked(curve.modifiers)])
            if len(curves) < limit:
                curves.append(summary)
            signature.update(digest(summary).encode())
            for point in checked(curve.sampled_points):
                signature.update(digest(list(point.co)).encode())
            seen = {}
            previous = None
            for i, point in enumerate(checked(curve.keyframe_points)):
                key = _key(i, point, _FIELDS)
                frame = key["frame"]
                if not all(map(isfinite, (frame, key["value"], *key["handle_left"], *key["handle_right"]))):
                    raise QueryError("INVALID_RESULT", "非有限关键帧或手柄坐标", index=i)
                signature.update(digest(key).encode())
                counts["keys"] += 1
                counts["unordered_keys"] += previous is not None and frame <= previous
                counts["nonlinear_keys"] += key["interpolation"] != "LINEAR"
                previous = frame
                if reason or binding["disabled"] or muted or not valid:
                    counts["skipped_keys"] += 1
                    continue
                reached = False
                for scene_frame in _times(link, mode, frame):
                    reached = True
                    receiver, conflict, issues = _event(scene_frame, grid, receiver_fps, seen)
                    counts["events"] += 1
                    counts["in_range"] += receiver is not None
                    counts.update(issues)
                    risk_events += bool(issues)
                    if len(examples) < limit and issues:
                        examples.append(dict(channel=identity, key_index=i, action_frame=frame,
                                             scene_frame=scene_frame, receiver_offset=receiver,
                                             conflicts_with_scene_frame=conflict, issues=issues))
                if not reached:
                    counts["unreached_keys"] += 1
        counts["empty_slots"] = int(not counts["curves"])
    return dict(mapping=mode, reason=reason, counts=dict(counts), examples=examples,
                risk_events=risk_events, examples_truncated=risk_events > limit,
                curves=curves, curves_truncated=counts["curves"] > limit, channels_digest=signature.hexdigest())
