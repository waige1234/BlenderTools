"""独立后台片段交换。源现场立即恢复，文件回执与建模撤销分开管理。"""

from copy import deepcopy
import os
from pathlib import Path

from ._core import QueryError, check_time, checked, recovery_scope
from ._exchange_bundle import Bundle, BundleError, restore_bundle
from ._exchange_formats import _operator
from ._exchange_plan import plan_clip_exchange as _plan
from ._keyframe_data import snapshot as action_snapshot
from ._mesh_data import snapshot as mesh_snapshot
from ._plans import digest, stack
from ._queries import _host, _invalid, _target, _uid
from ._rig import matrix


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


def plan_clip_exchange(*, format, clips, axis_forward=None, axis_up=None, gltf_native_axes=False):
    """预检可恢复的单角色分片交换。按整帧场景时间指定 clips，每项含 name、start、end。

    选择本地骨架和直接子蒙皮网格。1 至 16 个片段，英文名，闭区间不能重叠或共用端点。
    校正前轴由 axis_forward、axis_up 或 gltf_native_axes 指定。检查外部纹理文件状态，
    不切帧、不写文件。receiver 提供配套 Blender 复读选项。可行时将完整 data 传给 export_clips，
    写入限独立后台副本。
    """
    request = dict(format=format, clips=deepcopy(clips), axis_forward=axis_forward, axis_up=axis_up,
                   gltf_native_axes=gltf_native_axes)
    prepare = _plan(**request)

    def read():
        result = prepare()
        bpy, scene, layer = _host()
        reader = _receiver(bpy, format)
        result.update(request=request, guard=None, background=bpy.app.background, receiver=reader)
        if not reader["registered"] or reader["missing"] or reader["incompatible"]:
            result["blockers"].append("IMPORT_OPTIONS")
            result["status"] = "BLOCKED"
        if not result["blockers"]:
            result["guard"] = _state(bpy, scene, layer, *_objects(scene, layer, result))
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
        for clip in plan["clips"]:
            check_time()
            start, end = clip["scene_range"]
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
            bundle.seal_clip(clip["name"], plan["format"])
            if ((scene.frame_start, scene.frame_end) != expected_range or
                    values() != (tuple(changed) or original)):
                raise QueryError("RESTORE_CONFLICT", "导出期间临时变换或范围已变化")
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
    keep=True 才保留，使用同一进程的 restore_exchange(receipt=...) 清理。仅用于可信样本。
    """
    if type(keep) is not bool or type(output) is not str or not output or not Path(output).is_absolute():
        _invalid("output", "output 须为新绝对路径，keep 须为布尔值")
    recheck = _validate(deepcopy(plan))

    def run():
        bpy, _, layer = _host()
        if not bpy.app.background or bpy.data.filepath or bpy.data.is_saved:
            raise QueryError("ISOLATED_BACKGROUND_REQUIRED", "仅允许尚未保存的独立后台副本")
        layer.update()
        current = recheck()
        check_time()
        try:
            bundle = Bundle(Path(output))
        except BundleError as exc:
            raise _bundle_failure(exc) from None
        try:
            _write_clips(bundle, current)
            with recovery_scope():
                try:
                    recheck()
                except QueryError as exc:
                    raise QueryError("RESTORE_CONFLICT", "源场景未通过导出后复核", reason=exc.code) from exc
            check_time()
            info = dict(format=current["format"], clips=current["clips"], correction=current["correction"],
                        receiver=current["receiver"],
                        source_restored=True, kept=keep)
            if keep:
                info["receipt"] = bundle.finish()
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
