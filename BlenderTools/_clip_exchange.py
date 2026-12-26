"""独立后台片段交换。源现场立即恢复，文件回执与建模撤销分开管理。"""

from copy import deepcopy
from math import dist
import os
from pathlib import Path

from . import _clip_timing
from ._core import QueryError, check_time, checked, recovery_scope
from ._dense_export import dense_blockers, dense_clock
from ._exchange_bundle import Bundle, BundleError, restore_bundle
from ._exchange_formats import _operator
from ._exchange_plan import plan_clip_exchange as _plan
from ._fcurves import _curves
from ._keyframe_data import snapshot as action_snapshot
from ._mesh_data import snapshot as mesh_snapshot
from ._plans import digest, stack
from ._queries import _host, _invalid, _target, _uid
from ._rig import matrix
from . import _handoff_timing, _source_handoff


def _images(bpy, mesh):
    rows = []
    for slot in checked(mesh.material_slots):
        mat = slot.material
        if mat is None or not mat.node_tree:
            continue
        tree = mat.node_tree
        rows.append((_uid(mat), mat.name, [(l.from_node.name, l.from_socket.identifier,
                                          l.to_node.name, l.to_socket.identifier, l.is_muted)
                                         for l in checked(tree.links)]))
        for node in checked(tree.nodes):
            image = getattr(node, "image", None)
            if image is None:
                continue
            path = bpy.path.abspath(image.filepath, library=image.library)
            info = None
            if not image.packed_file:
                try:
                    f = os.stat(path)
                    info = (f.st_dev, f.st_ino, f.st_size, f.st_mtime_ns)
                except OSError:
                    raise QueryError("TEXTURE_CHANGED", "外部纹理状态已变化") from None
            rows.append((node.name, _uid(image), path, info, image.colorspace_settings.name, image.is_dirty))
    return rows


def _state(bpy, scene, layer, rig, mesh):
    # 不仅比较绑定数量。每个引用动作都检查完整的键、手柄和槽布局。
    actions, bindings = {}, []
    for owner in (rig, mesh.data.shape_keys):
        if not owner or not owner.animation_data:
            continue
        ad = owner.animation_data
        links = [ad]+[s for track in checked(ad.nla_tracks) for s in checked(track.strips)]
        for link in checked(links):
            action = getattr(link, "action", None)
            if action:
                bindings.append((_uid(owner), _uid(action), link.action_slot_handle))
                if _uid(action) not in actions:
                    actions[_uid(action)] = (action.name, action_snapshot(action))
    return digest((
        os.getpid(), bpy.data.filepath, _uid(scene), layer.name, _uid(layer.objects.active),
        sorted(_uid(o) for o in checked(layer.objects) if o.select_get(view_layer=layer)),
        [_uid(o) for o in (rig, rig.data, mesh, mesh.data, mesh.data.shape_keys)],
        [(matrix(o.matrix_world), matrix(o.matrix_basis), matrix(o.matrix_parent_inverse))
         for o in (rig, mesh)],
        [(b.name, b.parent.name if b.parent else None, matrix(b.matrix_local), b.length, b.use_deform)
         for b in checked(rig.data.bones)],
        [(g.name, g.index, g.lock_weight) for g in checked(mesh.vertex_groups)],
        mesh_snapshot(mesh.data).signature(), stack(mesh), _images(bpy, mesh), bindings, actions))


def _objects(scene, layer, plan):
    rig = _target(scene, layer, None, plan["rig_uid"], expected="ARMATURE")
    mesh = _target(scene, layer, None, plan["mesh_uid"])
    return rig, mesh


def _receiver(bpy, fmt):
    if fmt in ("GLTF", "GLB"):
        name = "import_scene.gltf"
        options = dict(disable_bone_shape=True, import_pack_images=True, bone_heuristic="TEMPERANCE")
    elif fmt == "FBX":
        name = "import_scene.fbx"
        options = dict(use_anim=True, use_image_search=False, anim_offset=0.)
    else:
        name = "wm.usd_import"
        options = dict(import_skeletons=True, import_materials=True, import_blendshapes=True,
                       import_textures_mode="IMPORT_PACK", apply_unit_conversion_scale=True)
    return dict(_operator(bpy, name, options), options=options)


def _sample_risks(action, handle, scene_range, action_range, divisions, timing=None):
    """检查已核准的线性时间映射。键是否落在网格上，与区间内运动是否线性分别统计。"""
    start, end = scene_range
    first, last = action_range
    low, high = sorted(action_range)
    def scene_time(frame):
        return start + (frame-first)*(end-start)/(last-first)

    count, examples = 0, []
    nonlinear, segments, euler = 0, [], {}
    for _, curve in _curves(action, handle, None, None):
        path = curve.data_path
        prev = None
        for point in checked(curve.keyframe_points):
            frame = point.co[0]
            # 两个键都在片段外也可能夹住整段。反向 NLA 仍使用动作时间左键的插值。
            if prev is not None and max(low, prev.co[0]) < min(high, frame):
                # 等值贝塞尔端点之间仍可能出现变化。只排除已知平坦的段。
                if timing is not None and (prev.co[1] != point.co[1] or prev.interpolation not in ("LINEAR", "CONSTANT")):
                    timing.observe(path, curve.array_index, prev.co[0], frame, scene_time)
                if prev.interpolation != "LINEAR":
                    nonlinear += 1
                    if len(segments) < 4:
                        span = (max(low, prev.co[0]), min(high, frame))
                        segments.append(dict(path=path, index=curve.array_index, interpolation=prev.interpolation,
                                             scene_range=sorted(map(scene_time, span))))
                if (path == "rotation_euler" or path.endswith(".rotation_euler")) and prev.co[1] != point.co[1]:
                    euler.setdefault(path, set()).add(curve.array_index)
            prev = point
            if low <= frame <= high:
                scene_frame = scene_time(frame)
                if abs(scene_frame*divisions-round(scene_frame*divisions)) > 1e-6:
                    count += 1
                    if len(examples) < 4:
                        examples.append(dict(path=curve.data_path, index=curve.array_index,
                                             action_frame=frame, scene_frame=scene_frame))
    multi = [dict(path=path, axes=sorted(axes)) for path, axes in checked(euler.items()) if len(axes) > 1]
    return (dict(count=count, examples=examples),
            dict(nonlinear_segments=nonlinear, examples=segments, multi_axis_count=len(multi), euler=multi[:4]))


def _review(rig, mesh, plan):
    grid = plan["original"]["sampling"]
    warnings = set(plan["warnings"])
    bones = rig.data.bones
    children = {}
    offsets = []
    different = 0
    for bone in checked(bones):
        if bone.parent:
            name = bone.parent.name
            children[name] = children.get(name, 0)+1
            if abs(bone.length-bone.parent.length) > 1e-6*max(bone.length, bone.parent.length):
                different += 1
        elif any(bone.head_local):
            offsets.append(bone.name)
    branches = [name for name, count in children.items() if count > 1]
    if different or branches:
        warnings.add("CHECK_BONE_TAILS")
    if offsets or any(rig.matrix_world.translation):
        warnings.add("CHECK_ROOT_OFFSET")
    if abs(grid["fps_effective"]-round(grid["fps_effective"])) > 1e-6:
        warnings.add("CHECK_RECEIVER_FPS")
    anim = rig.animation_data
    divisions = plan.get("subdivisions", 1)
    for clip in plan["clips"]:
        if clip["kind"] == "ACTIVE":
            action = anim.action
        else:
            action = anim.nla_tracks[clip["track_index"]].strips[clip["path"][0]].action
        span = clip["scene_range"]
        pose_time, shape_time = _clip_timing.prepare(plan, clip, warnings)
        pose, motion = _sample_risks(action, clip["slot"]["handle"], span, clip["action_range"], divisions, pose_time)
        shape = dict(count=0, examples=[])
        morph = dict(nonlinear_segments=0, examples=[], multi_axis_count=0, euler=[])
        if plan["shape"]["action"]:
            keys = mesh.data.shape_keys
            shape, morph = _sample_risks(keys.animation_data.action, plan["shape"]["slot"]["handle"],
                                         span, span, divisions, shape_time)
        clip["off_grid"] = dict(pose=pose, shape=shape)
        clip["sampling_risk"] = dict(pose=motion, shape=morph)
        if motion["multi_axis_count"]:
            warnings.add("MULTI_AXIS_EULER")
        if motion["nonlinear_segments"] or morph["nonlinear_segments"]:
            warnings.add("NONLINEAR_INTERPOLATION")
        if pose["count"] or shape["count"]:
            warnings.add("CLIP_KEYS_OFF_GRID")
    plan["review"] = dict(fps=grid["fps"], fps_base=grid["fps_base"], fps_effective=grid["fps_effective"],
                          object_origin=list(rig.matrix_world.translation), offset_root_count=len(offsets),
                          offset_roots=offsets[:8], branch_count=len(branches), branches=branches[:8],
                          unequal_pairs=different)
    plan.update(warnings=sorted(warnings), status="REVIEW" if warnings else "CLEAR")


def _reference(rig, plan):
    world = rig.matrix_world
    scale = plan["correction"]["source_scale"]
    parents, heads, tails = {}, {}, {}
    for bone in checked(rig.data.bones):
        parents[bone.name] = bone.parent.name if bone.parent else None
        head = world @ bone.head_local
        heads[bone.name] = [v*scale for v in head]
        tails[bone.name] = [v*scale for v in world @ bone.tail_local]
    for name in parents.values():
        tails.pop(name, None)
    lengths = {name: dist(heads[name], tail) for name, tail in tails.items()}
    return dict(parents=parents, heads=heads, tails=tails, lengths=lengths,
                shape_animated=bool(plan["shape"]["action"]))


def _handoff(plan, clip, sealed):
    name = clip["name"]
    files = {key.split("/", 1)[1]: record["sha256"] for key, record in sealed["files"].items()}
    meta = dict(plan["reference"], name=name, format=plan["format"], files=files,
                start=clip["start"], end=clip["end"], subdivisions=plan["subdivisions"],
                fps=plan["review"]["fps"], fps_base=plan["review"]["fps_base"])
    return dict(meta=meta, digest=digest(meta))


def plan_clip_exchange(*, format, clips, axis_forward=None, axis_up=None, gltf_native_axes=False,
                       subdivisions=None, adaptive=None, local_depth=0, require_independent=False,
                       key_depth=0, sample_limit=32769, receiver_fps=None, receiver_fps_base=1.0,
                       inspect_corners=False, component_limits=None):
    """预检可恢复的单角色分片交换。按整帧场景时间指定 clips，每项含 name、start、end。

    选择本地骨架和直接子蒙皮网格。1 至 16 个片段，英文名，闭区间不能重叠或共用端点。
    校正前轴由 axis_forward、axis_up 或 gltf_native_axes 指定。检查外部纹理文件状态，
    不切帧、不写文件。review 提示骨长、分支、根偏移和帧率，clips[].off_grid 按场景采样网格
    统计片段内的骨架与形态通道键。clips[].sampling_risk 提示非线性插值段和多轴欧拉路径，
    即使所有原键落在网格内也需检查键间。receiver 提供 Blender 复读选项。完整 data 传给 export_clips，
    subdivisions 默认为 None，保持原方案。显式指定 1、2、4 或 8 时按秒校正导出时间，
    每帧采样指定次数，另传递叶骨米制长度。写入限独立后台副本。
    仅 8 倍可指定 adaptive，按名称提供 1 至 4 档或完整五档、六档、七档邻键对照。各档包含 angle_rad、position_m、skin_m、shape 和
    max_keys。导出时按 1/128 帧实测姿势与形变，额外时刻通过交接记录应用于接收动作副本。
    配合 adaptive 设置 local_depth=1 至 3，在高曲率区间增加 2、4 或 8 倍候选，并独立复核
    相邻候选的中点。require_independent=True 时任一档复核超限均拒绝导出。默认关闭。
    inspect_corners="CURVATURE" 另核对源四元数和两层旋转骨链，复用逐片补采上限。
    corner_clock 列出近键平台两侧投影重合的通道，distinct_clock 只供重新预检，不更改接收时钟。
    inspect_corners="COUPLED" 支持 XYZ 叶骨分量异步、短段贝塞尔和静止轴换基。
    component_limits 可按片名指定 COMPONENTS、COUPLED 或 CURVATURE 的 WINDOW 补采时刻上限，无法保护中点时拒绝交接。
    inspect_corners="COMPONENTS" 另按根平移分量检查异步键，携带短段形态贝塞尔手柄。
    inspect_corners=True 在 WINDOW 方案中按实际绑定槽和简单 NLA 时间映射生成各片 corner_ownership。
    开启局部探测后，key_depth=1 加入绑定槽在粗格外的源键时刻，2、3 再对这些键的邻段
    二等分、四等分。普通单次 NLA 按实际条带映射，形态按场景时钟。sample_limit 限制每片
    候选加独立中点的总时刻数。预检提供下限，局部曲率加密后的实际预算在写出前复核。
    可设置 receiver_fps 及 receiver_fps_base 预估按秒校时后的 clips[].timing_risk。
    分别检查骨架和形态原键。以源场景帧报告两端近键求值半径、投影舍入和单精度半间距。
    半径按本机构建约 0.0001 动作帧估算，占键距至少 1% 时提示。舍入风险另计。
    这些提示不会切帧、阻止导出或改变接收时钟。交接后仍需按实际接收设置复读形变。
    同时启用 key_depth 和 receiver_fps 时，各 adaptive 档可用相同容限和键数预算指定
    neighbors 为 AUDIT、PRUNE、CORRECT、PROTECT、SELECT、EDGE 或 WINDOW。前四档分别仅检查、削减冗余补采、按接收
    时钟局部修正、保护原中点再修正。SELECT 在保护档基础上补读平台边缘，按峰值和累计误差组合局部方案。
    EDGE 在 SELECT 实际键数内收窄过渡，长平台可让新增键提前采用相邻探测键的实测值。
    WINDOW 在 EDGE 用键数内，用接收动作副本上的局部 LIMITS 时间限制复现短平台。
    PROTECT、SELECT、EDGE 和 WINDOW 逐点约束原中点在连续和目标时钟模型下的误差，
    单独留出三步邻点复核。共用读数和保护档在中点前的额外读数均计入 sample_limit。
    这四档的 clips[].timing_risk.platform 用初始候选网格定位近键平台与中点冲突区间。
    只读预警 PLATFORM_MIDPOINT_RISK 不切帧，后续加密和实测可能改变结论。
    """
    request = dict(format=format, clips=deepcopy(clips), axis_forward=axis_forward, axis_up=axis_up,
                   gltf_native_axes=gltf_native_axes)
    prepare = _plan(**request)

    if subdivisions is not None and (type(subdivisions) is not int or subdivisions not in (1, 2, 4, 8)):
        _invalid("subdivisions", "须为 1、2、4、8 或 None")
    if adaptive is not None:
        request["adaptive"] = _source_handoff.profiles(adaptive, subdivisions)
    if (type(local_depth) is not int or not 0 <= local_depth <= 3 or local_depth and adaptive is None):
        _invalid("local_depth", "局部探测深度须为 0 至 3 的整数，启用时须指定 adaptive")
    if type(require_independent) is not bool or require_independent and not local_depth:
        _invalid("require_independent", "须为布尔值，要求独立复核通过时须开启局部探测")
    if local_depth:
        request.update(local_depth=local_depth, require_independent=require_independent)
    if type(key_depth) is not int or not 0 <= key_depth <= 3 or key_depth and not local_depth:
        _invalid("key_depth", "须为 0 至 3 的整数，源键提示须配合局部探测")
    if (type(sample_limit) is not int or not 1 <= sample_limit <= 32769
            or sample_limit != 32769 and not local_depth):
        _invalid("sample_limit", "自定义每段求值预算须在 1 至 32769 之间并开启局部探测")
    if key_depth or sample_limit != 32769:
        request.update(key_depth=key_depth, sample_limit=sample_limit)
    if receiver_fps is None:
        if type(receiver_fps_base) not in (int, float) or receiver_fps_base != 1.:
            _invalid("receiver_fps_base", "自定义接收基数须指定接收帧率")
    elif not _clip_timing.valid_clock(receiver_fps, receiver_fps_base):
        _invalid("receiver_fps", "请指定有效的接收帧率和基数")
    else:
        request.update(receiver_fps=receiver_fps, receiver_fps_base=receiver_fps_base)
    if any("neighbors" in p for p in request.get("adaptive", {}).values()) and (not key_depth or receiver_fps is None):
        _invalid("adaptive", "邻键复核须同时启用 key_depth 并指定 receiver_fps")

    if (type(inspect_corners) is not bool and inspect_corners not in ("COMPONENTS", "COUPLED", "CURVATURE")) or inspect_corners and not any(
            p.get("neighbors") == "WINDOW" for p in request.get("adaptive", {}).values()):
        _invalid("inspect_corners", "逐通道拐点检查须配合 WINDOW 交接")
    if inspect_corners:
        request["inspect_corners"] = inspect_corners
    if component_limits is not None:
        if (inspect_corners not in ("COMPONENTS", "COUPLED", "CURVATURE") or type(component_limits) is not dict
                or component_limits.keys() != {c["name"] for c in clips}
                or any(type(x) is not int or not 0 <= x <= 256 for x in component_limits.values())):
            _invalid("component_limits", "需要分量模式及按片名提供的 0 至 256 个补采时刻上限")
        request["component_limits"] = dict(component_limits)

    def read():
        result = prepare()
        bpy, scene, layer = _host()
        reader = _receiver(bpy, format)
        result.update(request=request, guard=None, background=bpy.app.background, receiver=reader)
        if adaptive is not None:
            result["adaptive"] = deepcopy(request["adaptive"])
        if local_depth:
            result.update(local_depth=local_depth, require_independent=require_independent)
        if "key_depth" in request:
            result.update(key_depth=key_depth, sample_limit=sample_limit)
        if subdivisions is not None:
            request["subdivisions"] = result["subdivisions"] = subdivisions
            result["blockers"] = sorted(set(result["blockers"] + dense_blockers(scene, result)))
            if result["blockers"]:
                result["status"] = "BLOCKED"
        if not reader["registered"] or reader["missing"] or reader["incompatible"]:
            result["blockers"].append("IMPORT_OPTIONS")
            result["status"] = "BLOCKED"
        if not result["blockers"]:
            rig, mesh = _objects(scene, layer, result)
            _review(rig, mesh, result)
            if subdivisions is not None:
                result["reference"] = _reference(rig, result)
                for clip in result["clips"]:
                    clip["file_range"] = [v*subdivisions for v in clip["scene_range"]]
                    clip["sample_count"] = (clip["end"]-clip["start"])*subdivisions+1
                    clip["seconds"] = [v/result["review"]["fps_effective"] for v in clip["scene_range"]]
            if "key_depth" in request:
                _source_handoff.review_budget(rig, mesh, result)
                if result["blockers"]:
                    result["status"] = "BLOCKED"
                    return result
            if inspect_corners:
                from . import _corner_ownership
                for clip in result["clips"]:
                    clip["corner_ownership"] = _corner_ownership.inspect(
                        rig, mesh, result, clip, components=inspect_corners in ("COMPONENTS", "COUPLED", "CURVATURE"),
                        coupled=inspect_corners in ("COUPLED", "CURVATURE"),
                        curvature=inspect_corners == "CURVATURE")
                    if inspect_corners == "CURVATURE":
                        from . import _corner_clock
                        clip["corner_clock"] = _corner_clock.inspect(
                            clip["corner_ownership"], scene.render.fps, scene.render.fps_base,
                            clip["timing_risk"]["target_rate"])
            result["guard"] = _state(bpy, scene, layer, rig, mesh)
        return result
    return read


def _validate(plan):
    if type(plan) is not dict or plan.get("policy") != "SCENE_CLIP_FILES" or type(plan.get("request")) is not dict:
        _invalid("plan", "须传入 plan_clip_exchange 的完整 data")
    if plan.get("blockers") or not plan.get("guard"):
        raise QueryError("PLAN_BLOCKED", "片段交换预检未通过")
    try:
        query = plan_clip_exchange(**plan["request"])
        expected = digest(plan)
    except (ValueError, TypeError, OverflowError):
        _invalid("plan", "计划字段不完整或无法序列化")

    def recheck():
        current = query()
        if digest(current) != expected:
            raise QueryError("STALE_PLAN", "场景、源数据、片段或导出选项已变化，请重新预检")
        return current
    return recheck


def _set_range(scene, start, end):
    # 避免宿主对两个不相交的范围做端点钳制。
    if start > scene.frame_end:
        scene.frame_end = end
    scene.frame_start = start
    scene.frame_end = end


def _dispatch(bpy, plan, path):
    area, name = plan["profile"]["exporter"]["name"].split(".")
    op = getattr(getattr(bpy.ops, area), name)
    if not op.poll() or any(path.parent.iterdir()):
        raise QueryError("EXPORT_CONTEXT", "导出上下文或目标目录已变化")
    check_time()
    if op(filepath=str(path), **plan["profile"]["options"]) != {"FINISHED"}:
        raise QueryError("EXPORT_CANCELLED", "格式算子未完成导出")


def _write_clips(bundle, plan):
    bpy, scene, layer = _host()
    rig, mesh = _objects(scene, layer, plan)
    original = (tuple(rig.location), tuple(rig.scale), scene.unit_settings.scale_length)
    frame, subframe = scene.frame_current, scene.frame_subframe
    bounds = scene.frame_start, scene.frame_end
    factor = plan["correction"]["world_factor"]
    intended = plan["correction"]["scene_scale"]
    changed = []
    transforms = ((rig, "location"), (rig, "scale"), (scene.unit_settings, "scale_length"))

    def values():
        return (tuple(rig.location), tuple(rig.scale), scene.unit_settings.scale_length)

    expected_range = bounds
    try:
        if factor != 1:
            for i, (owner, key) in enumerate(transforms):
                setattr(owner, key, [v*factor for v in original[i]] if i < 2 else intended)
                changed.append(values()[i])
        handoffs = {}
        with dense_clock(bpy, scene, layer, rig, mesh, plan) as multiplier:
            for clip in plan["clips"]:
                check_time()
                start, end = (f*multiplier for f in clip["scene_range"])
                try:
                    _set_range(scene, start, end)
                finally:
                    expected_range = (scene.frame_start, scene.frame_end)
                if expected_range != (start, end):
                    raise QueryError("CLIP_RANGE", "临时场景范围与请求不符")
                scene.frame_set(start)
                layer.update()
                folder = bundle.new_clip(clip["name"])
                _dispatch(bpy, plan, folder/("sample"+plan["profile"]["extension"]))
                sealed = bundle.seal_clip(clip["name"], plan["format"])
                if "subdivisions" in plan:
                    handoffs[clip["name"]] = _handoff(plan, clip, sealed)
                if ((scene.frame_start, scene.frame_end) != expected_range or
                        values() != (tuple(changed) or original)):
                    raise QueryError("RESTORE_CONFLICT", "导出期间临时变换或范围已变化")
        return handoffs
    finally:
        with recovery_scope():
            # 恢复自己设置且未被外部改变的字段，绝不让超时截断补偿。
            conflict = []
            if bpy.context.scene != scene or bpy.context.view_layer != layer:
                raise QueryError("RESTORE_CONFLICT", "导出期间活动场景或视图层已切换")
            for i, expected in enumerate(changed):
                owner, key = transforms[i]
                if values()[i] == expected:
                    try:
                        setattr(owner, key, original[i])
                    except (RuntimeError, AttributeError, TypeError):
                        conflict.append(key)
                else:
                    conflict.append(key)
            if (scene.frame_start, scene.frame_end) == expected_range:
                _set_range(scene, *bounds)
            else:
                conflict.append("frame_range")
            scene.frame_set(frame, subframe=subframe)
            layer.update()
            if conflict:
                raise QueryError("RESTORE_CONFLICT", "外部改动已保留", fields=conflict)


def _bundle_failure(exc):
    return QueryError(exc.code, "请核对交换目录和原始回执，禁止覆盖或自动重试", root=str(exc.root))


def export_clips(*, plan, output, keep=False):
    """在独立未保存的 Blender 后台副本中分片导出。强制新建绝对路径 output，父目录须已存在。

    操作会临时改变范围、时间、根对象位置与比例及场景单位，随后还原并复查。默认核验后清理文件。
    keep=True 才保留，使用同一进程的 restore_exchange(receipt=...) 清理。启用 subdivisions 时，
    将 handoffs 中对应片段的记录与文件一起交给接收端 plan_clip_conform。仅用于可信样本。
    启用 inspect_corners 时，keep=True 另返回与 WINDOW 逐片绑定的 corner_reports[档名][片段名]。
    开启源端补采时查看 adaptive 各档误差，保留时可改用 adaptive_handoffs[档名][片段名]。
    local_depth 非零时查看每档每段的 local.regions 与 independent.peak、frames、within。
    同时指定 receiver_fps 时，handoff_risks 按档名和片段名提示实选补采的目标键距与舍入风险。
    启用 neighbors 后查看 adaptive 各档的 neighbors，含初选、削减数、局部新增时刻、实际预算、
    按目标时钟估算的峰值和均方根。PROTECT、SELECT、EDGE 和 WINDOW 的 guard.before、after 和 holdout 分别给出
    原中点初选与修正结果、独立邻点结果。此档 independent 仅表示原中点的连续插值误差。
    require_independent 开启时以上修正后两类中点及独立邻点都须达标。接收形变需要另测。
    SELECT 不超过保护档实际键数，额外候选计入 sample_limit，独立复核点不参与选择。
    EDGE 的 limit 为 SELECT 实际键数，shifts 按 [写入时刻, 实测时刻] 记录新增键提前取值，
    写入时刻本身也计入邻域偏差。交接后仍需独立复读奇半步及更细时刻。
    条带缩短使姿势平台半径不足 2.25/32768 源帧时，保留保护档选点并在扩展网格复核。
    WINDOW 的 limit 为 EDGE 实际补采数，windows 按 [中心源帧, 带方向的半径倍率] 记录，
    接收副本会增加限时生效的曲线修改器，原交换文件保持不变。
    四档另查 platform_risks[片段名]，按 PROTECT、SELECT、EDGE、WINDOW 的顺序取首个已请求档作对照。在写文件前比较普通修正和保护档的目标时钟模型，
    定位普通修正引入或加重超差的中点。CORRECTION_MIDPOINT_RISK 只作预警。
    补采不改变原文件的均匀采样。仅支持纯平移单根、最多两级旋转骨、线性蒙皮和至多一个相对形态。
    """
    if type(keep) is not bool or type(output) is not str or not output or not Path(output).is_absolute():
        _invalid("output", "output 须为新绝对路径，keep 须为布尔值")
    recheck = _validate(deepcopy(plan))

    def run():
        bpy, scene, layer = _host()
        if not bpy.app.background or bpy.data.filepath or bpy.data.is_saved:
            raise QueryError("ISOLATED_BACKGROUND_REQUIRED", "仅允许尚未保存的独立后台副本")
        layer.update()
        current = recheck()
        extra = risks = None
        platform_risks = {}
        if "adaptive" in current:
            rig, mesh = _objects(scene, layer, current)
            try:
                extra = _source_handoff.collect(bpy, scene, layer, rig, mesh, current, platform_risks=platform_risks)
            finally:
                with recovery_scope():
                    try:
                        recheck()
                    except QueryError as exc:
                        raise QueryError("RESTORE_CONFLICT", "源探测后场景复核失败", reason=exc.code) from exc
            if "receiver_fps" in current["request"]:
                risks = {}
                for label, records in checked(extra.items()):
                    risks[label] = {}
                    for clip in current["clips"]:
                        clock = clip["timing_risk"]
                        name = clip["name"]
                        risks[label][name] = _handoff_timing.review(
                            clip["start"], clock["source_rate"], clock["target_rate"], records[name]["samples"])
        check_time()
        try:
            bundle = Bundle(Path(output))
        except BundleError as exc:
            raise _bundle_failure(exc) from None
        try:
            handoffs = _write_clips(bundle, current)
            with recovery_scope():
                try:
                    recheck()
                except QueryError as exc:
                    raise QueryError("RESTORE_CONFLICT", "源场景未通过导出后复核", reason=exc.code) from exc
            check_time()
            info = dict(format=current["format"], clips=current["clips"], correction=current["correction"],
                        receiver=current["receiver"],
                        source_restored=True, kept=keep)
            if extra:
                enriched = _source_handoff.attach(handoffs, extra)
                info["adaptive"] = {label: {k: v["stats"] for k, v in rows.items()}
                                    for label, rows in extra.items()}
                if risks is not None:
                    info["handoff_risks"] = risks
                if platform_risks:
                    info["platform_risks"] = platform_risks
                if keep:
                    info["adaptive_handoffs"] = enriched
                    if current["request"].get("inspect_corners"):
                        from ._corner_ownership import bind
                        info["corner_reports"] = {
                            key: {c["name"]: bind(c["corner_ownership"], enriched[key][c["name"]])
                                  for c in current["clips"]}
                            for key, opts in current["adaptive"].items() if opts.get("neighbors") == "WINDOW"}
                check_time()
            if keep:
                info["receipt"] = bundle.finish()
                if handoffs:
                    info["handoffs"] = handoffs
            else:
                info["cleanup"] = bundle.abort()
            return info
        except BaseException as exc:
            with recovery_scope():
                try:
                    bundle.abort()
                except BundleError as abort:
                    raise QueryError(abort.code, "交换中断，输出保留待核查", root=output,
                                     reason=getattr(exc, "code", type(exc).__name__)) from abort
            if isinstance(exc, BundleError):
                raise _bundle_failure(exc) from None
            raise
    return run


def restore_exchange(*, receipt):
    """清理同一进程 export_clips 保留的整包文件。只接受完整回执，清单或身份改变时拒绝清理。"""
    if not isinstance(receipt, dict):
        _invalid("receipt", "须提供保留输出的 receipt")
    value = deepcopy(receipt)

    def run():
        try:
            return restore_bundle(value)
        except BundleError as exc:
            raise _bundle_failure(exc) from None
    return run
