"""在独立后台源场景中按原时钟探测实际姿势和蒙皮。仅临时切帧。"""

from math import dist, hypot, isfinite

from ._core import QueryError, checked, check_time, recovery_scope
from ._exchange_plan import _local
from ._keyframe_values import _single
from ._leaf_conform import _selection
from ._queries import _uid


def _require(ok, message, **details):
    if not ok:
        raise QueryError("UNSUPPORTED_SOURCE", message, **details)


def _budget(count, bones, vertices):
    if count > 32769 or (vertices+3*bones)*count > 1_000_000:
        raise QueryError("SOURCE_SAMPLE_LIMIT", "源探测超出单片段预算，请缩短片段或减少几何",
                         samples=count, vertices=vertices, bones=bones)


def _grid(scene, clip, stride, bones, vertices):
    start, end = (clip.get("start"), clip.get("end")) if type(clip) is dict else (None, None)
    if (type(stride) is not int or stride not in (1, 2, 4, 8, 16, 32, 64)
            or type(start) is not int or type(end) is not int
            or not max(0, scene.frame_start) <= start < end <= min(1048574, scene.frame_end)):
        raise QueryError("INVALID_ARGUMENT", "源探测须在场景范围内使用整数端点和二进制细分")
    ticks = 8*stride
    _budget((end-start)*ticks+1, bones, vertices)
    # Blender 求值时钟用单精度。超过此界相邻子帧会落在同一个浮点数上。
    _require(end*ticks <= 2**24 and scene.render.frame_map_old == scene.render.frame_map_new,
             "源时钟无法精确区分所需的子帧或启用了时间重映射")
    return range(start*ticks, end*ticks+1), ticks


def _extra_grid(scene, clip, frames, prior_count, bones, vertices, *, irregular=False):
    base, _ = _grid(scene, clip, 16, bones, vertices)
    if type(prior_count) is not int or prior_count < len(base) or type(frames) is not list or not frames:
        raise QueryError("INVALID_ARGUMENT", "须包含原 1/128 帧探测计数及非空的新增时刻列表")
    _budget(prior_count+len(frames), bones, vertices)
    previous, end = clip["start"], clip["end"]
    indices = []
    for t in checked(frames):
        if (type(t) is not float or not previous < t < end or not irregular and not (t*2048).is_integer()
                or (t*128).is_integer()):
            raise QueryError("INVALID_ARGUMENT", "新增时刻须在片段内递增且不与粗格重叠，常规探测限 1/2048 帧网格")
        # 不同区间密度不同。只对本次实际请求的时刻检查单精度可表示性。
        if _single(t) != t:
            raise QueryError("FRAME_PRECISION", "场景单精度时钟不能精确表示新增时刻", frame=t)
        indices.append(t if irregular else int(t*2048))
        previous = t
    return indices, None if irregular else 2048


def _point(world, value, scale):
    result = [x*scale for x in world @ value]
    _require(all(map(isfinite, result)), "世界坐标存在非有限值")
    return result


def _weights(mesh, bones):
    groups = [g.name for g in checked(mesh.vertex_groups)]
    rows = []
    for vertex in checked(mesh.data.vertices):
        weights = {}
        for entry in checked(vertex.groups):
            _require(0 <= entry.group < len(groups) and 0 <= entry.weight <= 1, "顶点组索引或权重异常")
            if entry.weight:
                weights[groups[entry.group]] = entry.weight
        _require(weights.keys() <= bones.keys() and abs(sum(weights.values())-1) < 1e-6,
                 "须使用已归一化的变形骨权重", vertex=vertex.index)
        rows.append(weights)
    return rows


def _reference(scene, rig, mesh):
    scale = scene.unit_settings.scale_length
    _require(scene.unit_settings.system != "NONE" and isfinite(scale) and scale > 0, "需要明确的场景单位")
    _require(not rig.parent and mesh.parent == rig and mesh.parent_type == "OBJECT", "需要骨架与直接子蒙皮对象")
    _require(all(_local(b) and not b.is_evaluated for b in (scene, rig, rig.data, mesh, mesh.data))
             and rig.data.users == mesh.data.users == 1 and rig.mode == mesh.mode == "OBJECT",
             "仅支持本地独立的原始骨架和网格")
    _require(len(mesh.modifiers) == 1 and mesh.modifiers[0].type == "ARMATURE", "仅支持单个骨架修改器")
    mod = mesh.modifiers[0]
    _require(mod.object == rig and mod.show_viewport and mod.show_render and mod.use_vertex_groups
             and not (mod.use_bone_envelopes or mod.use_deform_preserve_volume or mod.vertex_group
                      or mod.use_multi_modifier) and len(mesh.data.vertices), "仅支持顶点组线性混合蒙皮")
    world = rig.matrix_world
    size = world.to_scale()
    _require(world.to_3x3().is_orthogonal_axis_vectors and world.determinant() > 0
             and max(size)-min(size) <= 1e-6*max(size), "骨架世界变换须保持方向且等比缩放")
    roots = [b.name for b in checked(rig.data.bones) if not b.parent]
    _require(len(roots) == 1 and len(rig.data.bones) > 1 and rig.data.pose_position == "POSE",
             "须有唯一根骨、至少一个叶骨并启用姿势")
    bones = {}
    for bone in checked(rig.data.bones):
        child = bone.parent and bone.parent.name != roots[0]
        _require((not child or (bone.parent.parent.name == roots[0] and bone.use_connect
                 and bone.use_inherit_rotation and len(bone.parent.children) == 1)) and bone.use_deform
                 and bone.bbone_segments == 1 and bone.length > 0, "只支持两层旋转骨，第二层须独占父骨末端并继承旋转", bone=bone.name)
        bones[bone.name] = dict(head=_point(world, bone.head_local, scale),
                                tail=_point(world, bone.tail_local, scale))
        if child:
            bones[bone.name]["joint"] = bone.parent.name
    keys = mesh.data.shape_keys
    basis = morph = mesh.data.vertices
    if keys:
        _require(_local(keys) and keys.users == 1 and keys.use_relative and len(keys.key_blocks) == 2
                 and not mesh.show_only_shape_key, "仅支持基形和一个相对形态键")
        base, key = keys.key_blocks
        _require(keys.reference_key == base and key.relative_key == base and not key.vertex_group
                 and not key.mute and len(base.data) == len(key.data) == len(mesh.data.vertices),
                 "形态键须以基形为参考且不带遮罩或静音")
        basis, morph = base.data, key.data
    world = mesh.matrix_world
    return dict(root=roots[0], bones=bones, weights=_weights(mesh, bones),
                vertices=[_point(world, p.co, scale) for p in checked(basis)],
                morph=[_point(world, p.co, scale) for p in checked(morph)])


def _sample(bpy, rig, mesh, ref, scale, frame):
    graph = bpy.context.evaluated_depsgraph_get()
    owner, skin = rig.evaluated_get(graph), mesh.evaluated_get(graph)
    _require(owner.original == rig and skin.original == mesh and owner.is_evaluated and skin.is_evaluated
             and owner.data.original == rig.data
             and len(skin.data.vertices) == len(ref["vertices"]), "求值对象或网格点数不符", frame=frame)
    world, pose = owner.matrix_world, owner.pose.bones
    root = ref["root"]
    _require(set(pose.keys()) == ref["bones"].keys(), "求值骨骼集合已变化", frame=frame)
    head = _point(world, pose[root].head, scale)
    offset = [x-y for x, y in zip(head, ref["bones"][root]["head"])]
    rotations, tails = {}, {}
    for p in checked(pose):
        expected = [x+y for x, y in zip(ref["bones"][p.name]["head"], offset)]
        if "joint" in ref["bones"][p.name]:
            expected = _point(world, p.parent.tail, scale)
        current = p.matrix.to_3x3()
        _require(current.determinant() > 0 and current.is_orthogonal_axis_vectors
                 and dist(current.to_scale(), (1, 1, 1)) < 2e-6
                 and dist(_point(world, p.head, scale), expected) < 2e-5*scale,
                 "仅支持根平移及叶骨绕自身骨头旋转", frame=frame, bone=p.name)
        rest = (world @ p.bone.matrix_local).to_quaternion()
        rotation = ((world @ p.matrix).to_quaternion() @ rest.inverted()).normalized()
        _require(abs(hypot(*rotation)-1) < 1e-6 and (p.name != root or hypot(*rotation[1:]) < 1e-6),
                 "根骨含旋转或姿势旋转无效", frame=frame, bone=p.name)
        rotations[p.name] = list(rotation)
        tails[p.name] = _point(world, p.tail, scale)
    keys = mesh.data.shape_keys
    shape = keys.evaluated_get(graph).key_blocks[1].value if keys else 0.
    _require(isfinite(shape), "求值形态键出现非有限值", frame=frame)
    return dict(frame=frame, root=head, rotations=rotations, shape=shape, tails=tails,
                vertices=[_point(skin.matrix_world, v.co, scale) for v in checked(skin.data.vertices)])


def _verify(context, scene, layer, expected):
    if (context.scene != scene or context.view_layer != layer
            or (scene.frame_current, scene.frame_subframe) != expected):
        raise QueryError("RESTORE_CONFLICT", "场景、视图层或时间已切换，保留外部变化")


def _scope(bpy, scene, layer, rig, mesh):
    if not bpy.app.background or bpy.data.filepath or bpy.data.is_saved:
        raise QueryError("ISOLATED_BACKGROUND_REQUIRED", "源探测仅允许尚未保存的独立后台副本")
    context = bpy.context
    _require(context.scene == scene and context.view_layer == layer and context.mode == "OBJECT"
             and rig.type == "ARMATURE" and mesh.type == "MESH"
             and layer.objects.get(rig.name) == rig and layer.objects.get(mesh.name) == mesh,
             "请核对源场景、视图层及选中对象")
    return len(rig.data.bones), len(mesh.data.vertices)


def _probe(bpy, scene, layer, rig, mesh, indices, ticks, ref):
    context = bpy.context
    original = scene.frame_current, scene.frame_subframe
    original_time = scene.frame_current_final
    selected, active = _selection(layer), _uid(layer.objects.active)
    _require(selected == {_uid(rig), _uid(mesh)}, "仅可选中源骨架和蒙皮")
    scale = scene.unit_settings.scale_length
    samples = []
    last = None
    try:
        for tick in checked(indices):
            _verify(context, scene, layer, last or original)
            target = tick if ticks is None else tick/ticks
            whole = int(target)
            desired = whole, target-whole
            try:
                scene.frame_set(whole, subframe=desired[1])
            finally:
                # frame_set 可能在已设置时间后抛错。仅接管确实为本次设置的时间。
                if (scene.frame_current, scene.frame_subframe) == desired:
                    last = desired
            _verify(context, scene, layer, desired)
            _require(scene.frame_current_final == target, "场景求值时刻与请求不符", frame=target)
            samples.append(_sample(bpy, rig, mesh, ref, scale, target))
        check_time()
        return samples
    finally:
        with recovery_scope():
            try:
                _verify(context, scene, layer, last or original)
                if last is not None:
                    scene.frame_set(original[0], subframe=original[1])
                    layer.update()
                _verify(context, scene, layer, original)
                if (scene.frame_current_final != original_time or context.mode != "OBJECT"
                        or _selection(layer) != selected
                        or _uid(layer.objects.active) != active):
                    raise QueryError("RESTORE_CONFLICT", "源探测后的上下文未通过复核")
            except (RuntimeError, AttributeError, TypeError, ValueError, ReferenceError) as exc:
                raise QueryError("RESTORE_CONFLICT", "源探测后无法恢复或核准现场") from exc


def capture(bpy, scene, layer, rig, mesh, clip, stride):
    """在已复核交换计划的原始源时钟上探测一个闭区间。返回米制静止数据和逐点求值。"""
    indices, ticks = _grid(scene, clip, stride, *_scope(bpy, scene, layer, rig, mesh))
    ref = _reference(scene, rig, mesh)
    return ref, _probe(bpy, scene, layer, rig, mesh, indices, ticks, ref)


def capture_extra(bpy, scene, layer, rig, mesh, clip, frames, ref, prior_count, *, irregular=False):
    """按局部密度补读实际姿势与顶点。原探测、补读与独立复核共享同一片段预算。"""
    sizes = _scope(bpy, scene, layer, rig, mesh)
    indices, ticks = _extra_grid(scene, clip, frames, prior_count, *sizes, irregular=irregular)
    if _reference(scene, rig, mesh) != ref:
        raise QueryError("STALE_PLAN", "源端静止姿势、形态或权重已改变")
    samples = _probe(bpy, scene, layer, rig, mesh, indices, ticks, ref)
    if _reference(scene, rig, mesh) != ref:
        raise QueryError("RESTORE_CONFLICT", "局部探测后源端参考数据发生变化")
    return samples
