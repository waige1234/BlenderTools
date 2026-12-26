"""把源端补采的世界空间读数换算成接收动作的局部通道。只规划新增键。"""

from math import dist, hypot

from ._core import QueryError, checked
from ._handoff_timing import review
from ._keyframe_values import _EPS, _single
from ._plans import digest
from ._retarget_map import _basis, _dot, _vector
from ._rig import matrix
from ._rotation_sampling import _unit
from ._support_keys import _MAX_SAMPLES
from ._transfer_keys import _stored


def _rest(rig, pose):
    world = matrix(rig.matrix_world @ pose.bone.matrix_local)
    scale = hypot(*(row[0] for row in world[:3]))
    if not 0 < scale < float("inf"):
        raise QueryError("ADAPTIVE_RIG", "接收骨架的世界缩放无效", bone=pose.name)
    for row in world[:3]:
        row[:3] = [x/scale for x in row[:3]]
    axes = _basis(world)
    if not axes:
        raise QueryError("ADAPTIVE_RIG", "不支持镜像、剪切或非均匀缩放", bone=pose.name)
    return axes, scale, [row[3] for row in world[:3]]


def _slot(owner, groups):
    ad = owner.animation_data
    group = groups[ad.action.session_uid]
    handle = ad.action_slot_handle
    rows = {(path, i): points for (h, path, i), points in checked(group["changes"].items()) if h == handle}
    return handle, rows, group["additions"]


def _channels(rig, root, rows):
    """仅允许根平移、两层骨旋转及导入器写出的静态变换。"""
    bones = {p.name: p for p in checked(rig.pose.bones)}
    if rig.data.pose_position != "POSE" or root not in bones or len(bones) < 2:
        raise QueryError("ADAPTIVE_RIG", "需要启用姿势的单根及至少一根旋转骨")
    static, targets = {}, {}
    for name, p in checked(bones.items()):
        parent = p.parent.name if p.parent else None
        child = name != root and parent != root
        if ((name == root and parent is not None) or (child and (not p.parent or p.parent.parent != bones[root]
                or not p.bone.use_inherit_rotation or dist(p.bone.head_local, p.parent.bone.tail_local) > 2e-5))
                or not p.bone.use_local_location
                or p.rotation_mode != "QUATERNION" or p.constraints
                or (any(p.lock_location) if name == root else p.lock_rotation_w or any(p.lock_rotation))):
            raise QueryError("ADAPTIVE_RIG", "请检查接收骨架层级、约束、锁定与旋转模式", bone=name)
        prop = "location" if name == root else "rotation_quaternion"
        targets[name] = p.path_from_id(prop)
        for attr, identity in (("scale", (1, 1, 1)), ("location", (0, 0, 0)),
                               ("rotation_quaternion", (1, 0, 0, 0))):
            if attr == prop:
                continue
            for i, value in enumerate(identity):
                if not abs(getattr(p, attr)[i]-value) <= 2e-5:
                    raise QueryError("ADAPTIVE_RIG", "接收骨架存在额外姿势变换", bone=name, channel=attr)
                static[p.path_from_id(attr), i] = value
    # FBX 会额外写入对象自身的静态变换，必须与当前换算基准一致。
    for attr in ("scale", "location", "rotation_euler", "rotation_quaternion"):
        for i, value in enumerate(getattr(rig, attr)):
            static[attr, i] = value
    expected = {(path, i) for name, path in targets.items() for i in range(3 if name == root else 4)}
    if not expected <= rows.keys():
        raise QueryError("ADAPTIVE_CHANNELS", "缺少完整根平移或非根骨四元数通道")
    for key in checked(rows.keys()-expected):
        if key not in static or any(row["interpolation"] not in ("LINEAR", "CONSTANT")
                                    or not abs(row["value"]-static[key]) <= 2e-5 for row in checked(rows[key])):
            raise QueryError("ADAPTIVE_CHANNELS", "活动槽包含额外通道或变换", path=key[0], index=key[1])
    return bones, targets


def _times(meta, grid, samples):
    origin, step = grid["target_range"][0], grid["target_step"]
    previous, times = origin, []
    hints = set(meta["adaptive"].get("stats", {}).get("hints", {}).get("frames", ()))
    sides = meta["adaptive"].get("stats", {}).get("neighbors")
    if sides:
        if sides["target_rate"] != grid["target_rate"]:
            raise QueryError("FRAME_PRECISION", "邻键方案须使用预检时的目标有效帧率")
        hints.update(sides["added"])
    if len(samples) > _MAX_SAMPLES:
        raise QueryError("ADAPTIVE_SAMPLES", "补采时刻数超过上限")
    for point in checked(samples):
        source = point["frame"]
        if type(source) not in (int, float) or not meta["start"] < source < meta["end"]:
            raise QueryError("ADAPTIVE_SAMPLES", "补采时刻必须在片段内部")
        index = (source-meta["start"])*meta["subdivisions"]
        left = int(index)
        frame = source/(meta["fps"]/meta["fps_base"])*grid["target_rate"]
        stored = _single(frame)
        if (index == left or (source not in hints and not (index*meta["adaptive"]["stride"]).is_integer())
                or abs(frame-stored) > _EPS
                or stored-max(previous, _single(origin+left*step)) <= _EPS
                or _single(origin+(left+1)*step)-stored <= _EPS):
            raise QueryError("FRAME_PRECISION", "补采时刻须递增、位于探测网格且远离已有键", frame=source)
        times.append((stored, left))
        previous = stored
    return times


def _columns(rows, path, size, count):
    columns = [rows[path, i] for i in range(size)]
    if any(len(c) != count or any(r["interpolation"] != "LINEAR" for r in checked(c)) for c in columns):
        raise QueryError("ADAPTIVE_CHANNELS", "补采通道必须覆盖完整线性网格", path=path)
    return columns


def _rotations(samples, times, name, axes, columns, parent=None):
    # 以接收端静止旋转 B 将世界增量换基为 B⁻¹ q B，标量不变，向量投影到静止轴。
    original = [_unit([r["value"] for r in row])[0] for row in checked(zip(*columns))]
    if any(_dot(a, b) <= 1e-6 for a, b in checked(zip(original, original[1:]))):
        raise QueryError("ADAPTIVE_ROTATION", "相邻保留键的四元数符号不连续或旋转接近半圈", bone=name)
    result = []
    for point, (frame, left) in checked(zip(samples, times)):
        q, _ = _unit(point["rotations"][name])
        if parent is not None:
            from ._chain_rotation import relative
            q = relative(point["rotations"][parent], q)
        local = (q[0], *(_dot(axis, q[1:]) for axis in axes))
        if _dot(original[left], local) < 0:
            local = tuple(-x for x in local)
        previous = result[-1] if result and times[len(result)-1][1] == left else original[left]
        if min(_dot(previous, local), _dot(local, original[left+1])) <= 1e-6:
            raise QueryError("ADAPTIVE_ROTATION", "无法与两侧保留键保持四元数符号连续", bone=name, frame=frame)
        result.append(local)
    return result


def source_plan(rig, mesh, meta, grid, groups, ramp_scale=None, pulses=None):
    """在已校时的活动槽内规划同一批时刻，原键与非目标槽保持不动。"""
    adaptive = meta["adaptive"]
    root, samples = adaptive["root"], adaptive["samples"]
    times = _times(meta, grid, samples)
    handle, rows, additions = _slot(rig, groups)
    bones, targets = _channels(rig, root, rows)
    leaves = bones.keys()-{root}
    for point in checked(samples):
        if not _vector(point["root"], 3) or point["rotations"].keys() != leaves:
            raise QueryError("ADAPTIVE_SAMPLES", "根位置或补采旋转骨集合无效")

    schedule = []

    info = adaptive.get("stats", {}).get("neighbors", {})
    spans = []
    if info.get("mode") == "WINDOW":
        from ._source_window import schedule as window_schedule
        spans = window_schedule(info, meta["fps"]/meta["fps_base"], grid["target_rate"])

    ramps, full = [], []
    corners, local_count = {}, 0
    envelope = bool(pulses and pulses[3])
    components = pulses[4] if envelope else None
    coupled = components and components.get("coupled")
    bases = {}
    if ramp_scale is not None:
        from . import _clip_ramps
        context = _clip_ramps.intervals(meta, grid, times, ramp_scale)
        ratio = grid["target_rate"]/(meta["fps"]/meta["fps_base"])
        if pulses:
            from . import _pulse_clock
            clock = _pulse_clock.prepare(context, pulses[0], ratio)
            if pulses[2]:
                from . import _clip_corners
                channels = set(bones)
                if adaptive["shape"]:
                    channels.add(None)
                corners = _clip_corners.prepare(pulses[2], context, clock, channels)
                if components:
                    from . import _component_corners
                    for entry in components["entries"]:
                        _clip_corners.prepare([entry], context, clock, channels)
                    axes = _rest(rig, bones[root])[0]
                    try:
                        indices = _component_corners.mapping(components, root, axes)
                    except QueryError:
                        # 旧档拒绝混轴。联合档只有根骨身份相同才可转到向量方案。
                        if not coupled or components["root"] != root:
                            raise
                        indices = None

    def add(dest, slot, path, values, size, *, width, metric, factor=1., bone=None, basis=None, original=None):
        nonlocal local_count
        vectors = []
        if coupled and bone in coupled["regions"] and (bone != root or indices is None or
                any(c.get("bezier") for c in components["channels"] if c["bone"] == root)):
            from ._coupled_corners import build
            bases[bone], vectors = build(components, bone, basis, factor, original, context, clock, width, ratio)
        for i in range(size):
            extra = {t: _stored(v[i]) for (t, _), v in checked(zip(times, values, strict=True))}
            if any(value is None for value in extra.values()):
                raise QueryError("ADAPTIVE_SAMPLES", "补采值无法以单精度存储", path=path)
            active = spans
            if ramp_scale is not None:
                threshold = 5*adaptive["options"][metric]/factor
                if pulses:
                    active = _pulse_clock.schedule(context, clock, rows[path, i], extra, ratio, width, threshold,
                                                   compact=bool(corners) and not envelope,
                                                   sample_limit=1e-5 if metric == "position_m" else 1e-6)
                    if corners:
                        entry = corners.get(bone)
                        if components and bone == root and indices is not None:
                            entry = components["entries"][indices[i]]
                        local = _clip_corners.local(entry, rows[path, i], extra, ratio, width, context[1], threshold)
                        active.extend(local)
                        local_count += len(local)
                    if envelope:
                        from ._clip_envelopes import pack
                        active = pack(active)
                        if components:
                            active = _component_corners.fuse(active)
                            if bone == root and indices is not None:
                                active.extend(_component_corners.shared_edges(
                                    entry, rows[path, i], extra, context[1], width, ratio))
                            if bone is None:
                                active.extend(_component_corners.shapes(
                                    components["bezier"], rows[path, i], extra, context[1], ratio,
                                    (block.slider_min, block.slider_max), adaptive["options"]["shape"]/20))
                            if coupled:
                                from ._coupled_corners import compact
                                for span in vectors:
                                    active.append([span[0][0], span[-1][0], [[t, v[i]] for t, v in span]])
                                active = compact(active)
                                if "quaternion" in coupled:
                                    from ._envelope_ranges import schedule as envelope_schedule
                                    active = envelope_schedule(active, shape=bone is None)
                    if active:
                        full.append((slot, path, i, active))
                    if pulses[1]:
                        active = _pulse_clock.integer_spans(active)
                else:
                    active = _clip_ramps.schedule(context, rows[path, i], extra, ratio, width, threshold)
                if active:
                    ramps.append((slot, path, i, active))
            if active:
                group = next(g for g in groups.values() if g["additions"] is dest)
                group["ramp"] = ramp_scale is not None
                group["envelope"] = envelope
                group.setdefault("windows", {})[slot, path, i] = active
            if extra:
                schedule.append((slot, path, i, list(extra.items())))
                dest[slot, path, i] = extra

    unit = rig.users_scene[0].unit_settings.scale_length
    for name in checked(sorted(bones)):
        axes, scale, origin = _rest(rig, bones[name])
        path = targets[name]
        size = 3 if name == root else 4
        columns = _columns(rows, path, size, grid["count"])
        if name == root:
            values = []
            for point in checked(samples):
                delta = [v/unit-o for v, o in zip(point["root"], origin)]
                values.append([_dot(axis, delta)/scale for axis in axes])
        else:
            parent = bones[name].parent.name
            values = _rotations(samples, times, name, axes, columns, None if parent == root else parent)
        add(additions, handle, path, values, size, width=ramp_scale, bone=name, basis=axes, original=columns,
            metric="position_m" if name == root else "angle_rad", factor=unit*scale if name == root else 1.)

    if adaptive["shape"] != meta["shape_animated"]:
        raise QueryError("ADAPTIVE_CHANNELS", "片段与补采形态绑定不符")
    if adaptive["shape"]:
        keys = mesh.data.shape_keys
        handle, rows, additions = _slot(keys, groups)
        if not keys.use_relative or len(keys.key_blocks) != 2 or mesh.show_only_shape_key:
            raise QueryError("ADAPTIVE_CHANNELS", "仅支持单一相对形态动画")
        block = keys.key_blocks[1]
        path = block.path_from_id("value")
        if (keys.reference_key != keys.key_blocks[0] or block.relative_key != keys.reference_key
                or block.vertex_group or block.lock_shape or block.mute or rows.keys() != {(path, 0)}
                or any(type(p["shape"]) not in (float, int) or not block.slider_min <= p["shape"] <= block.slider_max
                       for p in checked(samples))):
            raise QueryError("ADAPTIVE_CHANNELS", "请检查形态通道、参考键、遮罩、锁定、静音及数值范围")
        _columns(rows, path, 1, grid["count"])
        add(additions, handle, path, [(p["shape"],) for p in samples], 1, width=1.,
            metric="shape")
    risk = review(meta["start"], meta["fps"]/meta["fps_base"], grid["target_rate"], samples)
    limits = dict(windows=spans) if info.get("mode") == "WINDOW" else {}
    if ramp_scale is not None:
        count = sum(len(r[-1]) for r in ramps)
        if pulses:
            total = sum(len(r[-1]) for r in full)
            if not 0 < total <= 384:
                raise QueryError("ADAPTIVE_CHANNELS", "时钟修正的完整修改器数量须为 1 至 384", count=total)
        elif not 0 < count <= 256:
            raise QueryError("ADAPTIVE_CHANNELS", "有效斜坡修改器数量须为 1 至 256", count=count)
        limits = dict(ramp=dict(modifiers=count, channels=len(ramps), digest=digest(ramps),
                                intervals=context[0], window_modifiers=len(spans)*len(schedule)))
        if pulses:
            limits["clock"] = dict(intervals=clock[0], transitions=sum(map(len, clock[1].values())),
                                   collisions=clock[2], integer_preview=pulses[1], full_modifiers=total,
                                   full_digest=digest(full))
            if corners:
                if envelope:
                    if components:
                        limits["clock"].update(root_indices=indices, bezier_segments=len(components["bezier"]))
                    if coupled:
                        limits["clock"]["basis_changes"] = bases
                    limits["clock"].update(envelope=True, control_points=sum(
                        len(points) for *_, spans in full for _, _, points in spans))
                else:
                    limits["clock"]["corner_modifiers"] = local_count
    return dict(**limits, inserted=len(times), scalar_keys=len(times)*len(schedule), digest=digest(schedule), timing_risk=risk)
