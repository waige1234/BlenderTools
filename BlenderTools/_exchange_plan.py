"""单角色场景片段的只读交换预检。场景时间和动作时间各自记录。"""

from math import isfinite

from ._core import checked
from ._exchange import plan_export
from ._exchange_clips import clip_report
from ._exchange_formats import inspect_format, profile
from ._fcurves import _curves
from ._nla_time import map_time
from ._queries import _host, _invalid, _target, _uid


def _requests(clips):
    from ._exchange_bundle import valid_name

    if type(clips) is not list or not 1 <= len(clips) <= 16:
        _invalid("clips", "须为 1 到 16 个片段组成的列表")
    result, names = [], set()
    for clip in clips:
        if type(clip) is not dict or clip.keys() != {"name", "start", "end"}:
            _invalid("clips", "每项仅含 name、start 和 end")
        name, start, end = clip["name"], clip["start"], clip["end"]
        if not valid_name(name) or name.lower() in names:
            _invalid("clips", "片段目录须为安全英文名，忽略大小写后不得重名")
        names.add(name.lower())
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1048574:
            _invalid("clips", "片段起止帧须为递增的非负整数")
        if any(start <= c["end"] and end >= c["start"] for c in result):
            _invalid("clips", "片段闭区间不得重叠或共用端点")
        result.append(dict(name=name, start=start, end=end))
    return result


def _correct(bpy, original):
    raw = original["profile"]
    fmt = raw["format"]
    target = profile(fmt, forward="-Z", up="Y")
    if fmt == "FBX" and "use_mesh_modifiers" in raw["options"]:
        target["options"]["use_mesh_modifiers"] = raw["options"]["use_mesh_modifiers"]
    scale = original["units"]["scale_length"]
    # FBX 已用场景比例换算。其他三种格式临时在世界原点等比缩放整棵角色树。
    correction = dict(source_scale=scale, scene_scale=scale if fmt == "FBX" else 1.,
                      world_factor=1. if fmt == "FBX" else scale,
                      original_axes=[raw["forward"], raw["up"]], target_axes=["-Z", "Y"])
    return inspect_format(bpy, target), correction


def _local(block):
    return block.library is None and block.override_library is None and block.is_editable


def _pair(scene, layer, original, blockers):
    if original["types"] != {"ARMATURE": 1, "MESH": 1}:
        blockers.add("CHARACTER_SELECTION")
        return None, None
    objects = {row["type"]: _target(scene, layer, None, row["uid"], expected=row["type"])
               for row in original["items"]}
    rig, mesh = objects["ARMATURE"], objects["MESH"]
    if rig.parent or mesh.parent != rig or mesh.parent_type != "OBJECT":
        blockers.add("CHARACTER_PARENT")
    if any(child != mesh for child in checked(rig.children)) or mesh.children:
        blockers.add("UNSELECTED_CHILD")
    if not all(_local(b) for b in (scene, rig, rig.data, mesh, mesh.data)):
        blockers.add("NOT_LOCAL_EDITABLE")
    ad = scene.animation_data
    if ad and (ad.action or ad.nla_tracks or ad.drivers):
        blockers.add("SCENE_ANIMATION")
    if any(row["transform_issue"] for row in original["items"]):
        blockers.add("UNSUPPORTED_TRANSFORM")
    if len(mesh.modifiers) != 1 or mesh.modifiers[0].type != "ARMATURE":
        blockers.add("SKIN_MODIFIERS")
    else:
        mod = mesh.modifiers[0]
        if (mod.object != rig or not mod.use_vertex_groups or mod.use_bone_envelopes
                or mod.use_deform_preserve_volume or mod.vertex_group):
            blockers.add("SKIN_BINDING")
    if not mesh.data.vertices or not mesh.data.polygons or not mesh.vertex_groups:
        blockers.add("EMPTY_SKIN")
    for slot in checked(mesh.material_slots):
        mat = slot.material
        if not mat:
            continue
        tree = mat.node_tree
        if not _local(mat) or mat.animation_data or tree and tree.animation_data:
            blockers.add("MATERIAL_DEPENDENCY")
        if tree:
            for node in checked(tree.nodes):
                image = getattr(node, "image", None)
                if node.type == "GROUP" or image and not _local(image):
                    blockers.add("MATERIAL_DEPENDENCY")
    return rig, mesh


def _channels(action, row, pose_paths, blockers):
    if not _local(action):
        blockers.add("NOT_LOCAL_EDITABLE")
    slot = row["slot"]
    if not slot or slot["target_id_type"] != ("KEY" if pose_paths is None else "OBJECT"):
        blockers.add("INVALID_SLOT")
        return
    if row["muted"] or row["sampled"] or not row["keys"]:
        blockers.add("INACTIVE_CHANNEL")
    for _, curve in _curves(action, slot["handle"], None, None):
        if curve.modifiers or not curve.is_valid:
            blockers.add("UNSUPPORTED_CURVE")
        if pose_paths is not None:
            path, _, prop = curve.data_path.rpartition(".")
            if path not in pose_paths:
                blockers.add("RIG_OBJECT_ANIMATION")
            elif prop not in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"):
                blockers.add("UNSUPPORTED_POSE_CHANNEL")


def _sources(scene, rig, fmt, count, blockers):
    ad = rig.animation_data
    if not ad:
        return []
    if any(track.is_solo for track in checked(ad.nla_tracks)):
        blockers.add("NLA_SOLO")
    paths = {p.path_from_id() for p in checked(rig.pose.bones)}
    rows = clip_report(scene, rig, fmt, limit=max(1, count))["items"]
    sources = []
    for row in checked(rows):
        if row["owner_kind"] != "OBJECT":
            blockers.add("DATA_ANIMATION")
            continue
        strip = None
        if row["kind"] == "ACTIVE":
            bounds, hold = row["action_range"], ad.action_extrapolation
            if row["influence"] != 1.:
                blockers.add("ACTION_INFLUENCE")
            action = ad.action
        else:
            if len(row["path"]) != 1:
                blockers.add("COMPLEX_NLA")
                continue
            strip = ad.nla_tracks[row["track_index"]].strips[row["path"][0]]
            bounds, hold = row["strip_range"], strip.extrapolation
            # 未启用影响曲线时 RNA 的影响值可以为零，实际权重由淡入淡出决定。
            if (row["animated_time"] or row["animated_influence"] or row["repeat"] != 1
                    or strip.blend_in or strip.blend_out or strip.use_auto_blend or strip.modifiers):
                blockers.add("COMPLEX_NLA")
                continue
            action = strip.action
        if row["blend"] != "REPLACE":
            blockers.add("CLIP_BLEND")
        _channels(action, row, paths, blockers)
        sources.append((row, bounds, hold, strip))
    return sources


def _clip(clip, sources, scene_range, suffix):
    start, end = clip["start"], clip["end"]
    out = dict(clip, scene_range=[start, end], file=clip["name"]+"/sample"+suffix,
               action=None, slot=None, kind=None, track=None, strip=None, action_range=None)
    reasons, matches = set(), []
    if start < scene_range[0] or end > scene_range[1]:
        reasons.add("CLIP_OUTSIDE_SCENE")
    for row, bounds, hold, strip in checked(sources):
        lo, hi = bounds
        overlap = start <= hi and end >= lo
        if row["disabled"]:
            if overlap:
                reasons.add("CLIP_DISABLED")
            continue
        if overlap or hold == "HOLD" or (hold == "HOLD_FORWARD" and start > hi):
            matches.append((row, bounds, hold, strip))
    if len(matches) != 1:
        reasons.add("AMBIGUOUS_CLIP" if matches else "NO_CLIP")
    else:
        row, (lo, hi), hold, strip = matches[0]
        if start < lo or end > hi:
            reasons.add("CLIP_NOT_COVERED")
        else:
            out.update({k: row[k] for k in ("action", "slot", "kind", "track", "strip")})
            out.update(source_scene_range=[lo, hi], slot_key_range=row["key_range"],
                       extrapolation=hold)
            times = [start, end]
            if strip is not None:
                out.update({k: row[k] for k in ("track_index", "path", "action_window", "scale", "reverse")})
                times = [map_time(strip, t)["action_frame"] for t in times]
            keys = row["key_range"]
            if None in times or not keys or min(times) < keys[0] or max(times) > keys[1]:
                reasons.add("CLIP_OUTSIDE_SLOT")
            else:
                out["action_range"] = times
    return dict(out, blockers=sorted(reasons))


def _shape(scene, mesh, fmt, count, blockers):
    report = clip_report(scene, mesh, fmt, limit=max(1, count))
    keys = mesh.data.shape_keys
    if keys and not _local(keys):
        blockers.add("NOT_LOCAL_EDITABLE")
    if keys and mesh.show_only_shape_key:
        blockers.add("SHAPE_PINNED")
    shape = dict(report["shape"], action=None, slot=None)
    for row in checked(report["items"]):
        if row["owner_kind"] != "SHAPE_KEYS" or row["kind"] != "ACTIVE":
            blockers.add("MESH_ANIMATION")
            continue
        if row["influence"] != 1. or row["blend"] != "REPLACE" or row["curves"] != row["shape_curves"]:
            blockers.add("SHAPE_CHANNEL")
        _channels(keys.animation_data.action, row, None, blockers)
        shape.update(action=row["action"], slot=row["slot"], slot_key_range=row["key_range"],
                     extrapolation=keys.animation_data.action_extrapolation)
    return shape


def plan_clip_exchange(*, format, clips, axis_forward=None, axis_up=None, gltf_native_axes=False):
    """按场景时间预检独立片段文件。仅读取当前选区和外部纹理文件状态，不切帧、不写文件。

    选一个本地骨架和直接子蒙皮网格。clips 为 1 至 16 个含 name、start、end 的字典，
    片段名以英文字母开头，仅含英文、数字、下划线或短横线，最多 64 字符，排除设备名。
    闭区间须由唯一活动动作槽或普通 NLA 条带覆盖。按场景整帧烘焙，连同形态动画分文件保留。
    axis_forward、axis_up、gltf_native_axes 描述校正前选项。校正方案统一为 −Z 前、Y 上。
    """
    requests = _requests(clips)
    query = plan_export(format=format, axis_forward=axis_forward, axis_up=axis_up,
                        gltf_native_axes=gltf_native_axes, check_files=True)

    def read():
        original = query()
        bpy, scene, layer = _host()
        target, correction = _correct(bpy, original)
        blockers = set(original["blockers"]) | set(target["blockers"])
        warnings = set(original["warnings"])
        blockers.update(warnings & {
            "LINKED_DATA", "SHARED_DATA", "VISIBILITY", "CONSTRAINTS", "MODIFIER_VISIBILITY",
            "SCENE_FRAME_STEP", "PREVIEW_RANGE", "COMPLEX_NLA", "EMPTY_NLA_STRIP", "NLA_TWEAK_MODE",
            "UNASSIGNED_SLOT", "EMPTY_ACTION_SLOT", "ABSOLUTE_SHAPE_KEYS", "CHAINED_SHAPE_KEYS",
            "MUTED_SHAPE", "SHAPE_MASK", "CHECK_SHAPE_PATH", "UNRESOLVED_TEXTURE", "MISSING_TEXTURE",
            "DIRTY_IMAGE", "TEXTURE_NAME_COLLISION", "CHECK_IMAGE_SOURCE", "MISSING_NODE_GROUP",
            "CHECK_TEXTURE_PATH", "EMPTY_TEXTURE_NODE", "FBX_PACKED_COPY_RISK",
        })
        scale = correction["source_scale"]
        if original["units"]["system"] == "NONE" or not isfinite(scale) or scale <= 0:
            blockers.add("UNKNOWN_UNITS")
        if original["channel_counts"].get("drivers", 0):
            blockers.add("DRIVERS")
        rig, mesh = _pair(scene, layer, original, blockers)
        sources, shape = [], None
        if rig is not None:
            if correction["world_factor"] != 1.:
                if any(rig.delta_location):
                    blockers.add("RIG_DELTA_LOCATION")
                if any(rig.lock_location) or any(rig.lock_scale):
                    blockers.add("RIG_TRANSFORM_LOCKED")
            counts = {v["type"]: v["clips"]["total"] for v in original["items"]}
            sources = _sources(scene, rig, format, counts["ARMATURE"], blockers)
            shape = _shape(scene, mesh, format, counts["MESH"], blockers)
        rows = [_clip(c, sources, original["scene_range"], target["extension"]) for c in requests]
        for row in rows:
            blockers.update(row["blockers"])
        return dict(format=format, policy="SCENE_CLIP_FILES", original=original, profile=target,
                    rig_uid=_uid(rig), mesh_uid=_uid(mesh), correction=correction, clips=rows, shape=shape,
                    blockers=sorted(blockers), warnings=sorted(warnings-blockers),
                    status="BLOCKED" if blockers else "REVIEW" if warnings else "CLEAR")
    return read
