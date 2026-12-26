"""工厂后台窄峰。保持场景关键帧位置和高度，分别改变反向条带缩放与接收时钟。"""

from importlib.util import module_from_spec, spec_from_file_location
from math import radians
from pathlib import Path


_spec = spec_from_file_location("hint_axes", Path(__file__).with_name("blender_interval_axes.py"))
axes = module_from_spec(_spec)
_spec.loader.exec_module(axes)
_spec = spec_from_file_location("hint_curvature", Path(__file__).with_name("blender_curvature.py"))
curvature = module_from_spec(_spec)
_spec.loader.exec_module(curvature)
check = axes._check

# 相同的四个格外源键。深度 3 在每个小区间的三个子段各增加三个候选。
PROTECT_CASES = {f"P{code}_{fps}": (scale, fps)
                 for code, scale in (("H", .5), ("1", 1.), ("2", 2.)) for fps in (30, 60, 120, 240)}
SELECT_CASES = {"Q"+case[1:]: timing for case, timing in PROTECT_CASES.items()}
EDGE_CASES = {"R"+case[1:]: timing for case, timing in PROTECT_CASES.items()}
WINDOW_CASES = {"S"+case[1:]: timing for case, timing in PROTECT_CASES.items()}
RAMP_CASES = {"T"+case[1:]: timing for case, timing in PROTECT_CASES.items()}
CLOCK_CASES = {"U"+case[1:]: timing for case, timing in PROTECT_CASES.items()}
COMPONENT_CASES = {p+case[1:]: timing for p in "XY" for case, timing in PROTECT_CASES.items()}
CHAIN_CASES = {"N2_60", "F2_60"}
CURVE_CASES = {"K2_60", "B2_60"} | CHAIN_CASES
COUPLED_CASES = {p+"2_60": (2., 60) for p in "JZMKBNF"}
COMPONENT_CASES.update(COUPLED_CASES)
OWNERSHIP_CASES = {"W"+case[1:]: timing for case, timing in PROTECT_CASES.items()} | COMPONENT_CASES
# 每片上限为 W 系列相同接收时钟和倍率的实测值，独立复核点不参与选键。
COMPONENT_LIMITS = {"H_60": (26, 16), "1_60": (26, 27), "2_30": (15, 10),
                    "2_60": (26, 19), "2_120": (29, 22), "2_240": (28, 23)}
CORNER_CASES = {"V"+case[1:]: timing for case, timing in PROTECT_CASES.items()} | OWNERSHIP_CASES
PLATFORMS = {**PROTECT_CASES, **SELECT_CASES, **EDGE_CASES, **WINDOW_CASES, **RAMP_CASES, **CLOCK_CASES, **CORNER_CASES}
CASES = {"BLIND": (0, 2049), "KEYS": (1, 2057), "GUIDED": (3, 2093), "CLOCKS": (3, 2093),
         "REDUCE": (3, 3456), "PROTECT": (3, 3456),
         **{case: (3, 3584 if case in EDGE_CASES or case in (WINDOW_CASES | RAMP_CASES | CLOCK_CASES | CORNER_CASES) else 3456) for case in PLATFORMS}}
WIDTH = 7/4096


def side_profile(case):
    if case in (WINDOW_CASES | RAMP_CASES | CLOCK_CASES | CORNER_CASES):
        return "WINDOW"
    if case in EDGE_CASES:
        return "EDGE"
    if case in SELECT_CASES:
        return "SELECT"
    return "PROTECT" if case in PLATFORMS else case


def platform_rate(case, source_base):
    # 30 档按 RNA 回读基数完全匹配源端。导入仍统一用 60，校时副本才使用目标帧率。
    _, fps = PLATFORMS[case]
    return fps, source_base if fps == 30 or case == "F2_60" else 1.


def windows(start):
    # 姿势与形态分开，防止骨架映射错误被形态提示遮住。
    return (start+3., start+3.5)


def audit_times(start, end):
    """不随被测策略改变。两个已知窄峰另按 1/32768 帧密集复读。"""
    times = {start+i/256 for i in range((end-start)*256+1)}
    for left in windows(start):
        times.update(left+j/32768 for j in range(257))
    return sorted(times)


def edge_audit(start):
    """双峰的六个固定拐点各错开八分步复读 64 次，独立于补采中心与接收时钟。"""
    return {left+n*WIDTH+j/262144 for left in windows(start) for n in range(3) for j in range(-63, 64, 2)}


def window_audit(start):
    """在三种平台半径附近双向错开 1/32 步，独立于选点和原验收时刻。"""
    return {left+n*WIDTH+sign*(base+j)/1048576 for left in windows(start) for n in range(3)
            for sign in (-1, 1) for base in (52, 104, 208) for j in range(-7, 8, 2)}


def clock_audit(start):
    """宽峰的三处边界两侧各留 64 个独立点，最晚一段也能用场景浮点帧表示。"""
    return {start+5+i/8+j/524288 for i in range(3) for j in range(-127, 128, 2)}


def corner_frames(name):
    holds, linear = ([4.25], [4.125]) if name == "First" else ([14.75, 15.], [14.875])
    return [dict(bone=bone, holds=holds, linear=linear) for bone in ("Root", "Tip", None)]


def corner_audit(start):
    centers = (4.125, 4.25, 5.) if start == 1 else (14.75, 14.875, 15.)
    return {t+j/524288 for t in centers for j in range(-127, 128, 2)}


def chain_audit(start):
    """独立于目标帧率和选键。在源平台跳变内外各读两个可表示时刻。"""
    centers = (4.125, 4.25, 4.375) if start == 1 else (14.75, 14.875, 15., 15.125)
    tick = 2.**(-21 if start == 1 else -20)
    steps = int((.0001 if start == 1 else .0002)/tick)
    return {t+sign*(steps+j)*tick for t in centers for sign in (-1, 1) for j in (-1, 0, 1, 2)}


def side_times(start, end, handoffs, *, clock=False, corners=False):
    """所有方案在同一组原键和新增键附近复读，删掉的旧补采键仍保留作比较。"""
    from exchange_side_metrics import audit_times as side_audit

    centers = {start+i/8 for i in range(8*(end-start)+1)}
    for handoff in handoffs.values():
        centers.update(row["frame"] for row in handoff["meta"]["adaptive"]["samples"])
    times = side_audit(start, end, sorted(centers))
    if "protect" not in handoffs:
        return times
    # 在两端都重读全部桥接点。不能仅检查最终选中并写入的时刻。
    from bisect import bisect_left
    from exchange_local_metrics import times as local_times
    stats = handoffs["protect"]["meta"]["adaptive"]["stats"]
    midpoints = local_times(start, end, **stats["local"], hints=stats["hints"]["frames"])[1::2]
    extra = set()
    for t in [start+i/8 for i in range(8*(end-start)+1)] + stats["neighbors"]["seed"]:
        i = bisect_left(midpoints, t)
        for m in midpoints[max(0, i-1):i+1]:
            if abs(m-t) <= 10/32768:
                extra.add(t+(m-t)*.75)
    if "select" in handoffs:
        # 两端在新档所有实测候选上检查每一档，保留未入选的时刻作对照。
        from exchange_side_residual import selection_times
        extra.update(selection_times(start, end, handoffs["select"]["meta"]["adaptive"]))
    if "edge" in handoffs:
        from exchange_side_residual import edge_times
        probes = edge_times(start, end, handoffs["edge"]["meta"]["adaptive"])
        unseen = edge_audit(start)
        check(len(unseen) == 384 and unseen.isdisjoint(centers | extra | probes)
              and not any(t*65536 % 2 == 1 for t in probes), "edge probes overlap independent grid")
        extra.update(probes, unseen)
    if "window" in handoffs:
        fine = window_audit(start)
        check(len(fine) == 288 and fine.isdisjoint(set(times) | extra), "window holdout overlaps")
        extra.update(fine)
    if clock or corners:
        points = clock_audit(start)
        check(len(points) == 384 and points.isdisjoint(set(times) | extra), "clock grid overlap")
        extra.update(points)
    if corners:
        points = corner_audit(start)
        check(len(points) == 384 and points.isdisjoint(set(times) | extra), "corner grid overlap")
        extra.update(points)
        if handoffs["window"]["meta"]["parents"].get("Side") == "Tip":
            extra.update(chain_audit(start))
    return sorted(set(times) | extra)


def _rewrite(curve, extra, reverse_scale=None):
    # 只在刚创建的合成曲线上批量填入时间，避免普通 insert 合并近邻。
    points = curve.keyframe_points
    values = {p.co.x: p.co.y for p in points}
    check(len(values) == len(points) and all(p.interpolation == "LINEAR" for p in points), "fixture keys")
    values.update(extra)
    ordered = sorted(((1+(9-t)/reverse_scale if reverse_scale else t), v) for t, v in values.items())
    if len(ordered) > len(points):
        points.add(len(ordered)-len(points))
    for point, pair in zip(points, ordered, strict=True):
        point.co = pair
        point.interpolation = "LINEAR"
    points.sort()
    check(all(p.co.x == t and abs(p.co.y-v) < 1e-6 for p, (t, v) in zip(points, ordered)), "key storage")


def setup(source, case):
    import bpy
    check(case in CASES and bpy.app.background and not bpy.data.filepath and not bpy.data.is_saved,
          "hint fixture requires isolated source")
    rig, mesh = axes.setup(source, "TILTED")
    if case in CHAIN_CASES:
        from mathutils import Vector
        with axes._edit(bpy, rig) as bones:
            tip, side = bones["Tip"], bones["Side"]
            tip.tail = tip.head + Vector(axes._tilt("TILTED", "Tip", (0., 1.25, 0.)))
            side.use_connect = False
            side.parent = tip
            side.head = tip.tail
            side.tail = tip.tail + Vector(axes._tilt("TILTED", "Side", axes._REST["Side"]))
            side.align_roll(Vector(axes._tilt("TILTED", "Side", (0., 0., 1.))))
            side.use_connect = True
        rig = bpy.context.active_object
        mesh, = [o for o in bpy.context.selected_objects if o.type == "MESH"]
    ad = rig.animation_data
    strip = ad.nla_tracks[0].strips[0]
    shape = mesh.data.shape_keys.animation_data.action
    morph, = shape.layers[0].strips[0].channelbags[0].fcurves
    paths = {rig.pose.bones["Root"].path_from_id("location"), rig.pose.bones["Tip"].path_from_id("rotation_euler")}
    scale = PLATFORMS[case][0] if case in PLATFORMS else 2.
    action_end = 1+8/scale
    strip.use_sync_length = False
    strip.action_frame_end = action_end
    strip.scale = scale
    strip.use_reverse = True
    check((strip.frame_start, strip.frame_end, strip.action_frame_start, strip.action_frame_end,
           strip.scale, strip.use_reverse) == (11, 19, 1, action_end, scale, True), "NLA range")
    morph_keys = {}
    for i, action in enumerate((ad.action, strip.action)):
        sign = -.5 if i else 1.
        for curve in action.layers[0].strips[0].channelbags[0].fcurves:
            extra = {}
            if curve.data_path in paths:
                gain = curve.evaluate(5)/sign
                extra = {4+WIDTH: curve.evaluate(4+WIDTH)+(.5 if not i else -.5)*gain,
                         4+2*WIDTH: curve.evaluate(4+2*WIDTH)}
            if case[0] in "YJZMKBNF" and curve.data_path.endswith(".location") and curve.array_index == 0:
                center = 4.875 if i else 4.125
                extra[center] = curve.evaluate(center)
            _rewrite(curve, extra, scale if i else None)
        if case[0] in "ZMKBNF":
            from blender_animation import add_curve
            bag = action.layers[0].strips[0].channelbags[0]
            path = rig.pose.bones["Tip"].path_from_id("rotation_euler")
            center = 4.875 if i else 4.125
            rows = [(1., 0.), (center, 0.), (center+.125, .0024), (6., 0.), (9., 0.)]
            pairs = sorted((1+(9-t)/scale if i else t, v, "LINEAR") for t, v in rows)
            add_curve(bag, path, 0, pairs, "CONSTANT")
            x, = [f for f in bag.fcurves if f.data_path == path and f.array_index == 0]
            u, v = x.keyframe_points[1:3] if not i else x.keyframe_points[2:4]
            u.interpolation = "BEZIER"
            for p in (u, v):
                p.handle_left_type = p.handle_right_type = "FREE"
            u.handle_right = ((2*u.co.x+v.co.x)/3, (2*u.co.y+v.co.y)/3+.00012)
            v.handle_left = ((u.co.x+2*v.co.x)/3, (u.co.y+2*v.co.y)/3+.00012)
            check(abs(x.evaluate((u.co.x+v.co.x)/2)-.00129) < 2e-7, "XYZ controls")
            if case == "B2_60" or case in CHAIN_CASES:
                curvature.setup(bag, rig, (u, v), bool(i), scale, chain=case in CHAIN_CASES)
        action.update_tag()
        left = windows(1+10*i)[1]
        for j in range(3):
            t = left+j*WIDTH
            morph_keys[t] = morph.evaluate(t)-(.4 if j == 1 else 0.)
    _rewrite(morph, morph_keys)
    if case[0] in "YJZMKBNF":
        keys = {p.co.x: p for p in morph.keyframe_points}
        for t in (4., 14.75):
            a, b = keys[t], keys[t+.25]
            a.interpolation = "BEZIER"
            for point in (a, b):
                point.handle_left_type = point.handle_right_type = "FREE"
            a.handle_right = (t+1/12, (2*a.co.y+b.co.y)/3+.00072)
            b.handle_left = (t+1/6, (a.co.y+2*b.co.y)/3+.00072)
        check(all(abs(morph.evaluate(t+.125)-.5*(keys[t].co.y+keys[t+.25].co.y)-.00054) < 2e-6
                  for t in (4., 14.75)), "bezier handles changed")
    shape.update_tag()
    bpy.context.view_layer.update()
    bpy.context.scene.frame_set(1)
    return rig, mesh


def roll_receiver(rig, mesh):
    """仅对刚复读的独立样例等价换基，改动前后另测世界空间骨尾和网格。"""
    import bpy
    from mathutils import Vector
    from blender_adaptive import _curves

    scene = bpy.context.scene
    ids = rig.session_uid, mesh.session_uid
    ad, morph = rig.animation_data, mesh.data.shape_keys.animation_data
    original = ad.action
    handles = ad.action_slot_handle, morph.action_slot_handle
    check(bpy.app.background and not bpy.data.filepath and rig.data.users == 1
          and original == morph.action and handles[0] != handles[1], "expected two active GLB slots")
    # glTF 可有额外导入引用。只在本次创建并验证实际用户的动作副本上改换基键。
    action = original.copy()
    action.use_fake_user = False
    for owner, handle in zip((ad, morph), handles):
        owner.action = action
        owner.action_slot_handle = handle
    check(bpy.data.user_map(subset=[action])[action] == {rig, mesh.data.shape_keys}
          and handles == (ad.action_slot_handle, morph.action_slot_handle), "private receiver action")

    def shape_keys():
        return [(c.data_path, c.array_index, [tuple(p.co) for p in c.keyframe_points])
                for h, c in _curves(rig, mesh) if h == morph.action_slot_handle]

    protected = shape_keys()
    check(len(protected) == 1, "unexpected shape slot")
    first = next(c for h, c in _curves(rig, mesh) if h == ad.action_slot_handle)
    frames = [p.co.x for p in first.keyframe_points]
    check(len(frames) == 65, "unexpected GLB grid")
    paths = {"Root": rig.pose.bones["Root"].path_from_id("location"),
             "Tip": rig.pose.bones["Tip"].path_from_id("rotation_quaternion")}

    def read():
        rows = []
        for f in frames:
            scene.frame_set(int(f), subframe=f-int(f))
            graph = bpy.context.evaluated_depsgraph_get()
            obj, skin = rig.evaluated_get(graph), mesh.evaluated_get(graph)
            rows.extend(obj.matrix_world @ p.tail for p in obj.pose.bones)
            rows.extend(skin.matrix_world @ v.co for v in skin.data.vertices)
        return rows

    before = read()
    prior = {n: rig.data.bones[n].matrix_local.to_3x3() for n in paths}
    with axes._edit(bpy, rig) as bones:
        for n in paths:
            bones[n].roll += .61
    check((rig.session_uid, mesh.session_uid) == ids, "receiver identity")
    for n, path in paths.items():
        transform = rig.data.bones[n].matrix_local.to_3x3().transposed() @ prior[n]
        curves = {c.array_index: c for h, c in _curves(rig, mesh)
                  if h == ad.action_slot_handle and c.data_path == path}
        columns = [curves[i].keyframe_points for i in range(int(n != "Root"), len(curves))]
        for row in zip(*columns, strict=True):
            check(len({p.co.x for p in row}) == 1 and all(p.interpolation == "LINEAR" for p in row),
                  "unexpected import channels")
            values = transform @ Vector([p.co.y for p in row])
            for p, y in zip(row, values):
                p.co.y = y
        for c in curves.values():
            c.update()
    rig.animation_data.action.update_tag()
    errors = [(a-b).length for a, b in zip(before, read(), strict=True)]
    check(protected == shape_keys(), "changed shape slot")
    check(max(errors)*scene.unit_settings.scale_length < 1e-6, "roll changed motion")
    return dict(points=len(errors), max_m=max(errors)*scene.unit_settings.scale_length, radians=.61,
                original_users=original.users+2, slots=list(handles))


def _motion(t, nla_scale=2.):
    # 本机构建对接近原键的求值会返回该键值。先换到动作时间判定，
    # NLA 缩放只影响骨架，形态键沿场景时间。Side 没有这些窄峰键。
    def channel(left, scale, index, gain):
        frame = next((v for v in (left, left+WIDTH, left+2*WIDTH)
                      if abs(t-v)/scale <= .0001), t)
        return axes._motion(frame)[index] + gain*max(0., 1-abs(frame-left-WIDTH)/WIDTH)
    a, b = windows(1 if t < 10 else 11)
    angles = axes._motion(t)[2]
    factor = channel(a, 1 if t < 10 else nla_scale, 0, .5 if t < 10 else -.5)
    # 原形态曲线在 4 和 14 帧也有键，恰与新增姿势峰的左边界重合。
    shape = axes._motion(a)[1] if abs(t-a) <= .0001 else channel(b, 1, 1, -.4)
    angles["Tip"] = radians(60*factor)
    return factor, shape, angles


def validate_source(case, snapshot, *, sample_times=None):
    check(case in CASES, "unknown hint case")
    scale = PLATFORMS[case][0] if case in PLATFORMS else 2.
    def motion(t):
        factor, shape, angles = _motion(t, scale)
        if case[0] in "YJZMKBNF":
            u = (t-(4. if t < 10 else 14.75))*4
            if 0 < u < 1:
                shape += .00072*3*u*(1-u)
        return factor, shape, angles

    # 解析对照独立计算源 X 角，再施加原 Z 角。
    def coupled_motion(t):
        factor, shape, angles = motion(t)
        a = 4.125 if t < 10 else 14.875
        u = (t-a)*8
        x = 0.
        if 0 < u < 1:
            x = .0024*u+.00036*u*(1-u)
        elif u >= 1:
            x = .0024*max(0., (int(a)+2-t)/(int(a)+2-a-.125))
        angles["Tip"] = x, angles["Tip"]
        if case == "B2_60" or case in CHAIN_CASES:
            curvature.expected(t, angles, scale, chain=case in CHAIN_CASES)
        return factor, shape, angles

    def rotate(case, name, vector, angle):
        from math import cos, sin
        if name == "Tip":
            tilt, angle = angle
            x, y, z = vector
            vector = (x, cos(tilt)*y-sin(tilt)*z, sin(tilt)*y+cos(tilt)*z)
        if name == "Side" and isinstance(angle, tuple):
            return curvature.turn(vector, angle)
        return axes._rotate(case, name, vector, angle)

    args = dict(motion=coupled_motion, rotate=rotate) if case[0] in "ZMKBNF" else dict(motion=motion)
    axes.validate_source("TILTED", snapshot, ticks=256, sample_times=sample_times, chain=case in CHAIN_CASES, **args)


def prepare(params, case, root):
    import BlenderTools as bt
    from blender_phase_one import success
    from blender_adaptive import LOCAL
    from blender_clip_exchange import _error

    depth, limit = CASES[case]
    params.update(adaptive={"fine": LOCAL["fine"]}, local_depth=3, require_independent=True,
                  key_depth=depth, sample_limit=limit)
    args = dict(params, subdivisions=8)
    plan = success(bt.plan_clip_exchange(**args))
    check(not plan["blockers"] and plan["guard"], plan["blockers"])
    for clip in plan["clips"]:
        info = clip["key_hints"]
        check((info["pose"], info["shape"], info["minimum_samples"]) ==
              ((2, 2, limit) if depth else (0, 0, limit)), info)
    short = success(bt.plan_clip_exchange(**dict(args, sample_limit=limit-1)))
    path = root/"over-limit"
    check(short["blockers"] == ["SOURCE_SAMPLE_LIMIT"] and not short["guard"], "budget")
    _error(bt.export_clips(plan=short, output=str(path), keep=True), "PLAN_BLOCKED")
    check(not path.exists() and success(bt.plan_clip_exchange(**args)) == plan, "budget recovery")
    return dict(limit=limit-1, blockers=short["blockers"], written=False)


def controls(output, rig, mesh, root):
    """复用同一个八倍文件。用相同的采集、封装函数生成两种对照，保留完整预检和实际源恢复检查。"""
    import bpy
    import BlenderTools as bt
    from BlenderTools import _source_handoff
    from BlenderTools._core import time_budget
    from blender_phase_one import success

    context = bpy.context
    output["controls"] = {}
    for case in ("BLIND", "KEYS"):
        args = dict(output["plan"]["request"])
        refusal = prepare(args, case, root)
        plan = success(bt.plan_clip_exchange(**args))
        check(plan["guard"] == output["plan"]["guard"], "source changed before control")
        with time_budget(180):
            extra = _source_handoff.collect(bpy, context.scene, context.view_layer, rig, mesh, plan)
            records = _source_handoff.attach(output["handoffs"], extra)
        label = case.lower()
        output["adaptive_handoffs"][label] = records["fine"]
        output["adaptive"][label] = {k: v["stats"] for k, v in extra["fine"].items()}
        check(success(bt.plan_clip_exchange(**args)) == plan, "control capture changed source")
        output["controls"][label] = dict(plan=plan, refusal=refusal)
