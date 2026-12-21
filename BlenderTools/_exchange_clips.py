"""按动画 ID 检查场景导出时的动作、NLA 和形态键通道，不生成独立片段。"""

from math import isfinite

from ._core import QueryError, checked
from ._exchange_formats import profile, validate_format
from ._fcurves import _curves
from ._nla import _track_strips
from ._plans import _validate_uid
from ._queries import _host, _invalid, _page, _ref, _target
from ._shape_drivers import _key, _paths, _slot
from ._shape_keys import relations


def _shape(obj, keys, warnings, blockers):
    result = dict(total=len(keys.key_blocks) if keys else 0, relative=None, basis=None,
                  curves=0, keys=0, drivers=0, masked=0, muted=0, chained=0,
                  target_total=0, targets=[], examples=[], driver_examples=[])
    if not keys or not hasattr(keys, "use_relative"):
        return result, {}
    basis = keys.reference_key
    result.update(relative=keys.use_relative, basis=basis.name if basis else None)
    if not keys.use_relative:
        warnings.add("ABSOLUTE_SHAPE_KEYS")
    rows = relations(keys)
    for key in checked(keys.key_blocks):
        row = rows[key.name]
        if row["status"] != "OK":
            blockers.add("INVALID_SHAPE_RELATION")
        if key == basis:
            continue
        if key.vertex_group:
            result["masked"] += 1
            warnings.add("SHAPE_MASK")
            if obj.vertex_groups.get(key.vertex_group) is None:
                warnings.add("MISSING_SHAPE_MASK")
        if key.mute:
            result["muted"] += 1
            warnings.add("MUTED_SHAPE")
        if (row["depth"] or 0) > 1:
            result["chained"] += 1
            warnings.add("CHAINED_SHAPE_KEYS")
        if len(result["examples"]) < 5:
            result["examples"].append(dict(name=key.name, relative_key=row["relative_key"],
                                           status=row["status"], mask=key.vertex_group, mute=key.mute))
    return result, _paths(keys)


def _shape_channel(curve, paths, targets, warnings):
    path = curve.data_path
    name = _key(paths, path)
    value = path.endswith(".value") and path[:-6] in paths and curve.array_index == 0
    if value:
        targets.add(name)
    elif path != "eval_time" or curve.array_index != 0:
        warnings.add("CHECK_SHAPE_PATH")
    return dict(data_path=path, key=name, mute=curve.mute, is_value=value)


def _channels(action, slot, shape, paths, targets, warnings):
    result = dict(curves=0, keys=0, sampled=0, muted=0, key_range=None,
                  shape_curves=0, shape_keys=0, shape_examples=[])
    if not slot:
        warnings.add("UNASSIGNED_SLOT")
        return result
    first = last = None
    for _, curve in _curves(action, slot["handle"], None, None):
        points = curve.keyframe_points
        result["curves"] += 1
        result["keys"] += len(points)
        result["sampled"] += len(curve.sampled_points)
        if curve.mute or (curve.group and curve.group.mute):
            result["muted"] += 1
        if curve.modifiers or curve.sampled_points or result["muted"]:
            warnings.add("EVALUATED_ANIMATION")
        for point in checked(points):
            co = point.co
            time = co.x if hasattr(co, "x") else co[0]
            if not isfinite(time):
                raise QueryError("INVALID_RESULT", "曲线的帧坐标不是有限数")
            first = time if first is None else min(first, time)
            last = time if last is None else max(last, time)
        if shape is not None:
            channel = _shape_channel(curve, paths, targets, warnings)
            if channel["is_value"] or (curve.data_path == "eval_time" and curve.array_index == 0):
                result["shape_curves"] += 1
                result["shape_keys"] += len(points)
            if len(result["shape_examples"]) < 5:
                result["shape_examples"].append(channel)
    if shape is not None:
        shape["curves"] += result["shape_curves"]
        shape["keys"] += result["shape_keys"]
    if first is not None:
        result["key_range"] = [first, last]
    if not result["curves"]:
        warnings.add("EMPTY_ACTION_SLOT")
    return result


def _links(ad, warnings):
    # disabled 只表示明确的开关状态。条带影响、外推、活动动作覆盖等需要另查求值。
    solo = any(getattr(t, "is_solo", False) for t in checked(ad.nla_tracks))
    if ad.action:
        yield ad, dict(kind="ACTIVE", track=None, strip=None, disabled=False,
                       influence=ad.action_influence, blend=ad.action_blend_type)
    for index, track in enumerate(checked(ad.nla_tracks)):
        if not hasattr(track, "strips"):
            warnings.add("CHECK_NLA_TRACK")
            continue
        parents = []
        for path, strip in _track_strips(track):
            del parents[len(path)-1:]
            if strip.type == "META":
                parents.append(strip.mute)
            if strip.type != "CLIP":
                warnings.add("COMPLEX_NLA")
                continue
            if not strip.action:
                warnings.add("EMPTY_NLA_STRIP")
                continue
            excluded = solo and not track.is_solo
            disabled = not ad.use_nla or track.mute or excluded or strip.mute or any(parents)
            if disabled:
                warnings.add("NLA_DISABLED")
            yield strip, dict(kind="NLA", track=track.name, track_index=index, path=path,
                              strip=strip.name, track_mute=track.mute, track_solo=track.is_solo,
                              other_solo=excluded, parent_mute=any(parents), strip_mute=strip.mute,
                              disabled=disabled, blend=strip.blend_type, influence=strip.influence,
                              animated_influence=strip.use_animated_influence, animated_time=strip.use_animated_time,
                              strip_range=[strip.frame_start, strip.frame_end],
                              action_window=[strip.action_frame_start, strip.action_frame_end],
                              scale=strip.scale, repeat=strip.repeat, reverse=strip.use_reverse)


def clip_report(scene, obj, format, *, offset=0, limit=20):
    options = profile(format)["options"]
    settings = {k: options[k] for k in (
        "bake_anim", "bake_anim_use_all_actions", "bake_anim_use_nla_strips", "export_animation_mode",
        "export_force_sampling", "export_morph", "export_morph_animation",
        "export_anim_scene_split_object", "export_animation", "export_shapekeys") if k in options}
    warnings, blockers, targets = set(), set(), set()
    keys = getattr(obj.data, "shape_keys", None)
    shape, paths = _shape(obj, keys, warnings, blockers)
    actions, slots, page, owners = set(), set(), [], []
    total = active = disabled = drivers = 0
    for kind, owner in (("OBJECT", obj), ("DATA", obj.data), ("SHAPE_KEYS", keys)):
        ad = getattr(owner, "animation_data", None)
        if ad is None:
            continue
        if ad.drivers or ad.nla_tracks:
            warnings.add("EVALUATED_ANIMATION")
        if ad.use_tweak_mode:
            warnings.add("NLA_TWEAK_MODE")
        drivers += len(ad.drivers)
        if kind == "SHAPE_KEYS":
            shape["drivers"] = len(ad.drivers)
            for curve in checked(ad.drivers):
                channel = _shape_channel(curve, paths, targets, warnings)
                if len(shape["driver_examples"]) < 5:
                    shape["driver_examples"].append(channel)
        # 同一所有者多次引用同一槽时，曲线只遍历和汇总一次。
        cache = {}
        before = total
        for link, binding in _links(ad, warnings):
            action, slot = link.action, _slot(link)
            actions.add(action.session_uid)
            pair = action.session_uid, slot["handle"] if slot else None
            if slot:
                slots.add(pair)
            if len(action.slots) > 1:
                warnings.add("MULTI_SLOT_ACTION")
            if pair not in cache:
                cache[pair] = _channels(action, slot, shape if kind == "SHAPE_KEYS" else None,
                                        paths, targets, warnings)
            channels = cache[pair]
            bounds = binding.get("strip_range", channels["key_range"])
            if bounds and (bounds[0] < scene.frame_start or bounds[1] > scene.frame_end):
                warnings.add("CHECK_ANIMATION_RANGE")
            if offset <= total < offset+limit:
                page.append(dict(owner_kind=kind, owner=_ref(owner), action=_ref(action), slot=slot,
                                 action_range=list(action.frame_range), use_nla=ad.use_nla,
                                 **binding, **channels))
            active += binding["kind"] == "ACTIVE"
            disabled += binding["disabled"]
            total += 1
        owners.append(dict(owner_kind=kind, owner=_ref(owner), total=total-before,
                           use_nla=ad.use_nla, tweak=ad.use_tweak_mode,
                           tracks=len(ad.nla_tracks), drivers=len(ad.drivers)))
    if len(actions) > 1:
        warnings.add("MULTIPLE_ACTIONS")
    if shape["curves"] or shape["drivers"]:
        warnings.add("SHAPE_ANIMATION")
    shape.update(target_total=len(targets), targets=sorted(targets)[:5])
    return dict(object=_ref(obj), format=format, policy="SCENE", options=settings,
                scene_range=[scene.frame_start, scene.frame_end], owners=owners,
                action_total=len(actions), slot_total=len(slots), active_total=active,
                nla_total=total-active, disabled_total=disabled, driver_total=drivers, shape=shape,
                status="BLOCKED" if blockers else "REVIEW" if warnings else "CLEAR",
                blockers=sorted(blockers), warnings=sorted(warnings),
                **_page(range(total), offset, limit, lambda i: page[i-offset]))


def plan_animation_export(*, object_uid, format, offset=0, limit=20):
    """只读预检 FBX、GLTF、GLB 或 USD 场景动画导出。object_uid 为场景对象的 UID。

    逐对象、数据和形态键 ID 查当前动作与 NLA 绑定，含静音。total 计绑定次数，action_total
    按 UID 去重，slot_total 按动作和绑定槽去重。shape.total 含基形，曲线统计按形态键绑定槽
    去重，示例各至多 5 项。key_range 为槽的原键动作时间，strip_range 为条带场景范围。
    disabled 只核对 NLA 开关，不推算最终贡献。不含未绑定动作、约束引用和微调暂存。
    本库按场景导出，不保证独立片段。分页不影响风险统计。不切帧、不修改绑定或读写文件。
    """
    _validate_uid("object_uid", object_uid)
    validate_format(format)
    if type(offset) is not int or offset < 0:
        _invalid("offset", "offset 须为非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 至 100 的整数")

    def read():
        _, scene, layer = _host()
        obj = _target(scene, layer, None, object_uid, expected=None)
        return clip_report(scene, obj, format, offset=offset, limit=limit)

    return read
