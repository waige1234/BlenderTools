"""后台接收端。校准已导入的单片段，按回执恢复接收时的绑定与场景时钟。"""

from copy import deepcopy
from math import atan2, dist, hypot, isclose, isfinite, pi
from pathlib import Path
from secrets import token_hex

from . import _exchange_bundle as bundle
from . import _source_handoff
from ._action_conform import ActionCopies, action_plan
from ._changes import _exclusive
from ._clip_exchange import _objects, _state
from ._clip_timing import valid_clock
from ._core import QueryError, checked, check_time, recovery_scope
from ._dense_export import MIN_BASE
from ._exchange_formats import _SUFFIX
from ._leaf_conform import LeafCopy, leaf_plan
from ._plans import digest
from ._queries import _host, _invalid, _uid
from ._retarget_map import _cross, _dot
from ._rig import matrix


_pending = {}
_REST_TOLERANCE_M = 2e-5


def _clock(scene):
    r = scene.render
    return (r.fps, r.fps_base, r.frame_map_old, r.frame_map_new)


def _position(scene):
    return scene.frame_current, scene.frame_subframe


def _positive(value):
    return type(value) in (int, float) and 0 < value <= 1e30 and isfinite(value)


def _metadata(handoff):
    try:
        meta = handoff["meta"]
        valid = (type(meta) is dict and handoff["digest"] == digest(meta) and
                 bundle.valid_name(meta["name"]) and meta["format"] in _SUFFIX and
                 type(meta["subdivisions"]) is int and meta["subdivisions"] in (1, 2, 4, 8) and
                 type(meta["start"]) is type(meta["end"]) is int and
                 0 <= meta["start"] < meta["end"] <= 1048574//meta["subdivisions"] and
                 type(meta["fps"]) is int and 1 <= meta["fps"] <= 32767//meta["subdivisions"] and
                 _positive(meta["fps_base"]) and MIN_BASE <= meta["fps_base"] <= 1e6 and
                 type(meta["shape_animated"]) is bool and
                 all(type(meta[k]) is dict and meta[k] for k in ("parents", "heads", "tails", "lengths", "files")) and
                 meta["parents"].keys() == meta["heads"].keys() and
                 meta["lengths"].keys() == meta["tails"].keys() <= meta["heads"].keys() and
                 all(type(p) is list and len(p) == 3 and
                     all(type(x) in (int, float) and isfinite(x) for x in p)
                     for key in ("heads", "tails") for p in meta[key].values()) and
                 all(_positive(length) and isclose(dist(meta["heads"][name], meta["tails"][name]), length)
                     for name, length in meta["lengths"].items())
                 and ("adaptive" not in meta or _source_handoff.valid(meta)))
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        valid = False
    if not valid:
        raise QueryError("INVALID_HANDOFF", "请传入加密导出时保留的完整单片段交接记录")
    return meta


def _files(filepath, meta):
    path = Path(filepath)
    if (not path.is_absolute() or path.drive.startswith("\\") or ".." in path.parts or
            path.name != "sample"+_SUFFIX[meta["format"]] or path.parent.name != meta["name"]):
        raise QueryError("CLIP_FILE", "路径应指向对应片段目录内的主文件")
    try:
        with bundle._errors(path.parent):
            bundle._ancestors(path)
            main, refs = bundle._file(path, meta["format"])
            manifest = {path.name: main}
            for key in checked(refs):
                asset = path.parent/key
                bundle._directory(asset.parent)
                manifest[key] = bundle._file(asset)[0]
            if {name: row["sha256"] for name, row in manifest.items()} != meta["files"]:
                raise QueryError("CLIP_FILE", "主文件或其依赖与源片段指纹不符")
            return digest(manifest)
    except bundle.BundleError as exc:
        raise QueryError("CLIP_FILE", "无法确认片段文件与引用", reason=exc.code) from None


def _axis_errors(name, head, tail, meta):
    """用两端各自的静止头尾算夹角，保留接收端骨头偏移对预计骨尾的影响。"""
    length = dist(head, tail)
    if not _positive(length):
        raise QueryError("CLIP_RIG", "接收叶骨长度异常", bone=name)
    target = meta["tails"][name]
    source = [t-h for t, h in zip(target, meta["heads"][name], strict=True)]
    axis = [t-h for t, h in zip(tail, head, strict=True)]
    ratio = meta["lengths"][name]/length
    projected = [h+v*ratio for h, v in zip(head, axis, strict=True)]
    return dict(angle_rad=atan2(hypot(*_cross(source, axis)), _dot(source, axis)),
                tail_error_m=dist(tail, target), projected_error_m=dist(projected, target))


def _rig_check(rig, scale, meta, *, corrected=False):
    parents = {b.name: b.parent.name if b.parent else None for b in checked(rig.data.bones)}
    if parents != meta["parents"]:
        raise QueryError("CLIP_RIG", "骨架层级或名称与源片段不符")
    bones, maxima = {}, {}
    field = "tail_error_m" if corrected else "projected_error_m"
    for bone in checked(rig.data.bones):
        point = [v*scale for v in rig.matrix_world @ bone.head_local]
        if not dist(point, meta["heads"][bone.name]) <= _REST_TOLERANCE_M:
            raise QueryError("CLIP_RIG", "静止骨头世界位置与源片段不符", bone=bone.name)
        if bone.name in meta["tails"]:
            tail = [v*scale for v in rig.matrix_world @ bone.tail_local]
            errors = _axis_errors(bone.name, point, tail, meta)
            if not errors[field] <= _REST_TOLERANCE_M:
                raise QueryError("CLIP_RIG", "沿接收骨轴无法保留源静止叶骨端点", bone=bone.name,
                                 tolerance_m=_REST_TOLERANCE_M, **errors)
            bones[bone.name] = errors
            for key, value in errors.items():
                if key not in maxima or value > maxima[key]["value"]:
                    maxima[key] = dict(bone=bone.name, value=value)
    return dict(tolerance_m=_REST_TOLERANCE_M, bones=bones, maxima=maxima)


def _scope(bpy, scene, layer, rig, mesh):
    if (bpy.context.mode != "OBJECT" or scene.render.frame_map_old != scene.render.frame_map_new or
            scene.unit_settings.system == "NONE" or not _positive(scene.unit_settings.scale_length)):
        raise QueryError("CLIP_CONTEXT", "需要对象模式、明确单位和无时间重映射的接收场景")
    keys = mesh.data.shape_keys
    for obj in (rig, mesh):
        if (obj.library or obj.override_library or not obj.is_editable or obj.data.library or
                obj.data.override_library or not obj.data.is_editable or obj.data.users != 1 or
                len(obj.users_scene) != 1 or obj.constraints or not obj.visible_get(view_layer=layer)):
            raise QueryError("CLIP_SCOPE", "仅支持可见、独占、本地且无对象约束的接收角色")
    mods = [m for m in mesh.modifiers if m.type == "ARMATURE"]
    if (len(mods) != 1 or mods[0].object != rig or not mods[0].show_viewport or
            any(p.constraints for p in checked(rig.pose.bones)) or
            any(m.type == "ARMATURE" and m.object == rig for other in checked(bpy.data.objects)
                if other != mesh for m in other.modifiers)):
        raise QueryError("CLIP_SCOPE", "需要仅绑定目标网格的无约束骨架")
    # 改变场景速率会影响其他播放内容，限定为独立接收场景。
    if (scene.sequence_editor and scene.sequence_editor.strips) or scene.animation_data or any(
            getattr(obj, "animation_data", None) for obj in checked(scene.objects) if obj != rig):
        raise QueryError("CLIP_SCOPE", "接收场景包含其他时间依赖")
    for obj in checked(scene.objects):
        data = obj.data
        shape = getattr(data, "shape_keys", None)
        if getattr(data, "animation_data", None) or (shape and shape != keys and shape.animation_data):
            raise QueryError("CLIP_SCOPE", "数据块含额外动画")
    for child in rig.children:
        # glTF 可把网格节点拆成静态空对象和绑定网格。
        if child != mesh and (child.type != "EMPTY" or child.parent_type != "OBJECT" or
                              child.constraints or child.instance_type != "NONE" or
                              any(obj != mesh for obj in child.children)):
            raise QueryError("CLIP_SCOPE", "接收骨架包含额外子对象")


def _guard(bpy, scene, layer, rig, mesh):
    return digest((_state(bpy, scene, layer, rig, mesh), _clock(scene), _position(scene),
                   scene.frame_start, scene.frame_end, scene.unit_settings.system, scene.unit_settings.scale_length,
                   [(p.name, p.rotation_mode, matrix(p.matrix_basis)) for p in checked(rig.pose.bones)],
                   [(o.name, _uid(o.parent), _uid(o.data), o.data.users) for o in (rig, mesh)]))


def _pulses(request):
    if "source_corners" in request:
        report = request["source_corners"]["report"]
        info = report.get("components")
        if info and "coupled" in info:
            info = dict(info, channels=report["pose"]["channels"])
        return report["pulse_centers"], request["integer_preview"], report["corner_frames"], True, info
    if "pulse_centers" in request:
        return request["pulse_centers"], request["integer_preview"], request.get("corner_frames"), False


def _rotation(request):
    tolerance = request.get("rotation_tolerance")
    if tolerance is None:
        return None
    return dict(tolerance=tolerance, max_keys=request["rotation_max_keys"], max_depth=request["rotation_max_depth"])


def plan_clip_conform(*, rig_uid, mesh_uid, handoff, filepath, fps, fps_base=1.,
                      rotation_tolerance=None, rotation_max_keys=4096, rotation_max_depth=8, ramp_scale=None,
                      pulse_centers=None, integer_preview=False, corner_frames=None, source_corners=None):
    """只读检查同一文件的已导入角色与校时目标。传入 export_clips 的单项 handoff 和主文件绝对路径。

    核对文件、层级、沿接收骨轴可达的静止叶骨端点和活动槽采样网格。fps 与 fps_base 指定接收端最终帧率。
    leaf.axes 按叶骨报告世界静止轴夹角（弧度）、当前骨尾误差与沿轴恢复源长度后的预计误差（米），
    以及各项最大值和骨名。夹角仅比较骨头到骨尾的方向，无法检测绕骨轴的旋转。
    rotation_tolerance 默认关闭。确认相邻姿势键应走匀速短弧后，传入 1e-6 至 π 弧度开启补偿。
    使用 adaptive_handoffs 中的补采记录时须关闭 rotation_tolerance，检查 timing.adaptive。
    timing.adaptive.timing_risk 按本次接收时钟复核实际新增键附近的求值与舍入风险。
    ramp_scale 可为 0.5、1 或 2，须与源姿势条带缩放一致，活动动作填 1。仅限 WINDOW 窄峰。
    pulse_centers 可指定 1 至 4 个八倍网格源峰顶，恢复两侧各 1/8 帧斜坡并补偿窄峰时间舍入。
    source_corners 接受同一 WINDOW 片段的 corner_reports 单项，自动使用源时钟及拐点并合并包络。
    CURVATURE 交接在动作副本中细分弯曲的 XYZ 及源四元数段，并精简完整子帧包络。
    COUPLED 交接将 XYZ 叶骨姿势转换到接收静止基，按向量处理异步拐点。
    COMPONENTS 交接按静止轴分配根平移平台，并在副本上重建短段形态贝塞尔及单精度平台边界。
    不能同时指定手动 ramp_scale、pulse_centers 或 corner_frames。
    corner_frames 为逐通道的 bone、holds、linear 记录列表，须先确认源拐点及连续段。仅压缩修改器分段。
    integer_preview=True 只保证整数接收帧，禁止用于子帧交付。缺省保留完整求值。
    WINDOW 的 timing.adaptive.windows 列出接收帧 [起点, 终点, 锁定时刻]，仅在动作副本中生效。
    仅在活动槽同步的线性四元数通道间插键。rotation_max_keys 为所有骨骼合计的新增四元数上限
    （0 至 4096，每个含四个标量键），rotation_max_depth 为每段二分深度上限（0 至 16）。
    timing.rotation 估算校时后局部旋转相对 SLERP 的插值误差，不保证源动画、世界骨尾或蒙皮误差。
    仅面向本库配套 Blender 导入选项，文件指纹不能代替对导入对象来源的确认。
    """
    if (type(rig_uid) is not int or type(mesh_uid) is not int or min(rig_uid, mesh_uid) <= 0 or rig_uid == mesh_uid):
        _invalid("rig_uid", "请指定两个不同的对象 UID")
    if not valid_clock(fps, fps_base):
        _invalid("fps", "请指定有效的目标帧率和基数")
    if type(handoff) is not dict or type(filepath) is not str or not filepath:
        _invalid("handoff", "需要交接记录及对应的绝对路径")
    if rotation_tolerance is not None and not (_positive(rotation_tolerance) and 1e-6 <= rotation_tolerance <= pi):
        _invalid("rotation_tolerance", "旋转误差容限须为 1e-6 至 π 弧度，或使用 None 关闭")
    if type(rotation_max_keys) is not int or not 0 <= rotation_max_keys <= 4096:
        _invalid("rotation_max_keys", "新增四元数预算须为 0 至 4096 的整数")
    if type(rotation_max_depth) is not int or not 0 <= rotation_max_depth <= 16:
        _invalid("rotation_max_depth", "最大二分深度须为 0 至 16 的整数")
    request = dict(rig_uid=rig_uid, mesh_uid=mesh_uid, handoff=deepcopy(handoff),
                   filepath=filepath, fps=fps, fps_base=fps_base)
    if source_corners is not None:
        if any(x is not None for x in (ramp_scale, pulse_centers, corner_frames)):
            _invalid("source_corners", "源归属与手工拐点参数互斥")
        from ._corner_ownership import resolve
        ramp_scale, _, _ = resolve(source_corners, handoff)
        request.update(source_corners=deepcopy(source_corners), integer_preview=integer_preview)
    elif ramp_scale is not None:
        if type(ramp_scale) not in (int, float) or ramp_scale not in (.5, 1., 2.):
            _invalid("ramp_scale", "请提供 0.5、1 或 2 倍的源姿势时钟")
        request["ramp_scale"] = float(ramp_scale)
    from ._pulse_clock import valid
    if type(integer_preview) is not bool or integer_preview and pulse_centers is None and source_corners is None:
        _invalid("integer_preview", "整数预览需要明确宽峰中心")
    if pulse_centers is not None:
        if ramp_scale is None or not valid(pulse_centers):
            _invalid("pulse_centers", "请同时提供源姿势缩放及有序、分离的八倍网格峰顶列表")
        request.update(pulse_centers=list(pulse_centers), integer_preview=integer_preview)
    if corner_frames is not None:
        from . import _clip_corners
        if pulse_centers is None or not _clip_corners.valid(corner_frames):
            _invalid("corner_frames", "须提供宽峰及有序、互斥的原拐点和连续段采样帧")
        request["corner_frames"] = deepcopy(corner_frames)
    if rotation_tolerance is not None:
        request.update(rotation_tolerance=rotation_tolerance, rotation_max_keys=rotation_max_keys,
                       rotation_max_depth=rotation_max_depth)

    def read():
        bpy, scene, layer = _host()
        meta = _metadata(request["handoff"])
        if ramp_scale is not None and meta.get("adaptive", {}).get("options", {}).get("neighbors") != "WINDOW":
            _invalid("ramp_scale", "需要 WINDOW 交接")
        rig, mesh = _objects(scene, layer, request)
        _scope(bpy, scene, layer, rig, mesh)
        scale = scene.unit_settings.scale_length
        axes = _rig_check(rig, scale, meta)
        return dict(policy="CONFORM_CLIP", request=request, files=_files(filepath, meta),
                    clock=list(_clock(scene)), scale=scale, background=bpy.app.background,
                    leaf=dict(leaf_plan(rig, scale, meta["lengths"]), axes=axes),
                    timing=action_plan(rig, mesh, meta, fps/fps_base, rotation=_rotation(request), ramp_scale=ramp_scale,
                                       pulses=_pulses(request)),
                    guard=_guard(bpy, scene, layer, rig, mesh))
    return read


def _require(condition):
    if not condition:
        raise QueryError("RESTORE_CONFLICT", "接收场景、时钟、角色或校正副本已变化，未继续恢复")


def _isolated(bpy):
    if not bpy.app.background or bpy.data.filepath or bpy.data.is_saved:
        raise QueryError("ISOLATED_BACKGROUND_REQUIRED", "校正仅限独立、未保存的 Blender 后台副本")


class _Transaction:
    def __init__(self, bpy, scene, layer, plan):
        self.request = plan["request"]
        self.original = plan["guard"]
        self.clock = _clock(scene)
        self.expected = self.clock
        self.position = _position(scene)
        self.context = (_uid(scene), layer.name)
        self.after = None
        rig, mesh = _objects(scene, layer, self.request)
        meta = self.request["handoff"]["meta"]
        self.leaf = LeafCopy(bpy, rig, plan["scale"], meta["lengths"])
        self.actions = ActionCopies(bpy, rig, mesh, meta, plan["timing"]["target_rate"],
                                    rotation=_rotation(self.request), ramp_scale=(self.request["source_corners"]["report"]["scale"]
                                                if "source_corners" in self.request else self.request.get("ramp_scale")),
                                    pulses=_pulses(self.request))
        if self.actions.plan != plan["timing"]:
            raise QueryError("STALE_PLAN", "动作校时或旋转插键方案已变化")

    def _current(self):
        bpy, scene, layer = _host()
        _isolated(bpy)
        _require((_uid(scene), layer.name) == self.context and bpy.context.mode == "OBJECT")
        rig, mesh = _objects(scene, layer, self.request)
        _scope(bpy, scene, layer, rig, mesh)
        return bpy, scene, layer, rig, mesh

    def apply(self):
        bpy, scene, layer, rig, mesh = self._current()
        self.leaf.apply()
        self.actions.apply()
        try:
            scene.render.fps = self.request["fps"]
            scene.render.fps_base = self.request["fps_base"]
        finally:
            self.expected = _clock(scene)
        if self.expected[0] != self.request["fps"] or abs(self.expected[1]/self.request["fps_base"]-1) > 1e-7:
            raise QueryError("CLIP_RATE", "接收帧率超出宿主精度")
        scene.frame_set(self.position[0], subframe=self.position[1])
        layer.update()
        self.leaf.verify()
        self.actions.verify()
        current = self._current()
        _, _, _, rig, _ = current
        _rig_check(rig, scene.unit_settings.scale_length, self.request["handoff"]["meta"], corrected=True)
        self.after = _guard(*current)

    def restore(self):
        with recovery_scope():
            current = self._current()
            bpy, scene, layer, rig, mesh = current
            _require(_clock(scene) == self.expected and _position(scene) == self.position)
            if self.after is not None:
                _require(_guard(*current) == self.after)
            self.leaf.verify()
            if self.actions.applied:
                self.actions.verify()
            self.actions.restore()
            self.leaf.restore()
            scene.render.fps, scene.render.fps_base = self.clock[:2]
            scene.frame_set(self.position[0], subframe=self.position[1])
            layer.update()
            _require(_guard(*self._current()) == self.original)


def conform_clip(*, plan, keep=False):
    """在未保存的独立后台副本内校时并恢复叶骨长度。重新核对完整计划。默认试写后恢复。

    WINDOW 会在补采目标通道的副本上添加局部时间限制，恢复时随副本移除。修改器被编辑时拒绝覆盖。
    ramp_scale 方案在接收副本上局部使用常量生成器淡入，保留原键与补采键。
    source_corners 在接收副本使用受限包络，修改包络控制点后恢复会报告冲突。
    corner_frames 仅调整副本的近键求值和修改器数量。pulse_centers 保留实际存键，integer_preview 方案只供整数帧播放。
    开启 rotation_tolerance 时一并在动作副本上补偿四元数插值。原始文件和导入动作保持不变。
    keep=True 保留独立动作、必要的骨架数据副本及场景帧率，返回同一进程使用的 token。
    """
    if type(keep) is not bool or type(plan) is not dict or plan.get("policy") != "CONFORM_CLIP":
        _invalid("plan", "需要 plan_clip_conform 的完整 data 与布尔 keep")
    try:
        query = plan_clip_conform(**plan["request"])
        expected = digest(plan)
    except (KeyError, TypeError, ValueError, OverflowError):
        _invalid("plan", "校正计划字段不完整")

    def run():
        with _exclusive():
            bpy, scene, layer = _host()
            _isolated(bpy)
            layer.update()
            current = query()
            if digest(current) != expected:
                raise QueryError("STALE_PLAN", "接收端或交换文件已变化，请重新预检")
            tx = _Transaction(bpy, scene, layer, current)
            check_time()
            try:
                tx.apply()
                check_time()
                info = dict(kept=keep, restored=not keep, timing=current["timing"], leaf=current["leaf"],
                            clock=list(tx.expected))
                if keep:
                    token = token_hex(24)
                    _pending[token] = tx
                    info["token"] = token
                    return info
            except BaseException:
                tx.restore()
                raise
            tx.restore()
            return info
    return run


def restore_clip(*, token):
    """按同一后台进程中的一次性 token 恢复接收角色、动作和场景速率。外部变化会阻止恢复。"""
    if type(token) is not str or not token:
        _invalid("token", "需要保留校正时取得的 token")

    def run():
        with _exclusive():
            tx = _pending.get(token)
            if not tx:
                raise QueryError("INVALID_TOKEN", "未找到待恢复的片段校正")
            tx.restore()
            del _pending[token]
            return dict(restored=True)
    return run
