"""读取 Key 自身驱动及外部曲线对 Key 的直接引用，分开报告槽位和 NLA 归属。"""

from itertools import chain, islice
import re

from ._bindings import binding_info, resolve_mesh
from ._core import QueryError, check_time, checked
from ._queries import _mesh_options, _ordered, _page, _ref, _text, _uid


DRIVER_DEFAULT_FIELDS = (
    "direction", "owner", "index", "key", "keys", "key_total", "keys_truncated",
    "data_path", "array_index", "driver_type", "mute", "is_valid", "curve_valid",
    "variables", "variable_total", "variables_truncated", "missing_targets",
)
DRIVER_FIELDS = DRIVER_DEFAULT_FIELDS + ("expression", "use_self")
_BLOCK_PATH = re.compile(r'key_blocks\[(?:"(?:\\.|[^"\\])*"|[0-9]+)\](?=$|[.\[])')


def _paths(keys):
    paths = {}
    if keys is not None:
        for index, block in enumerate(checked(keys.key_blocks)):
            # 让宿主处理引号、反斜线及非 ASCII 名称，另接受显式索引路径。
            paths[block.path_from_id()] = paths[f"key_blocks[{index}]"] = block.name
    return paths


def _key(paths, path):
    prefix = _BLOCK_PATH.match(path)
    return paths.get(prefix.group()) if prefix else None


def _sources(driver, keys):
    for variable in checked(driver.variables):
        if variable.type != "CONTEXT_PROP":
            for target in checked(variable.targets):
                if target.id == keys:
                    yield target.data_path


def _curves(bpy, keys, *, users=None):
    if keys is None:
        return
    if users is None:
        users = bpy.data.user_map(subset=[keys])[keys]
    for owner in chain((keys,), _ordered(u for u in checked(users) if u != keys)):
        ad = getattr(owner, "animation_data", None)
        if ad is None:
            continue
        for index, curve in enumerate(checked(ad.drivers)):
            if owner == keys:
                yield "INCOMING", owner, index, curve
            elif next(_sources(curve.driver, keys), None) is not None:
                # 不按变量数重复计数。路径为空或失效的直接引用也需要保护。
                yield "OUTGOING", owner, index, curve


def driver_dependencies(bpy, keys, *, users=None):
    """计入静音、无效及无法归到单键的曲线。users 可复用本次同一 Key 的完整使用者集合。"""
    counts = dict(incoming=0, outgoing=0)
    for direction, _, _, _ in _curves(bpy, keys, users=users):
        counts[direction.lower()] += 1
    return counts


def _slot(owner):
    slot = owner.action_slot
    if slot is not None:
        return dict(identifier=slot.identifier, handle=slot.handle, target_id_type=slot.target_id_type)


def _animation(keys, paths, limit):
    ad = keys.animation_data if keys is not None else None
    result = dict(present=ad is not None, action=None, slot=None, channels=[], channel_total=0,
                  channels_truncated=False, use_nla=False, nla_tracks=0, strips=[],
                  strip_total=0, strips_truncated=False)
    if ad is None:
        return result
    result.update(action=_ref(ad.action), slot=_slot(ad), use_nla=ad.use_nla, nla_tracks=len(ad.nla_tracks))
    if ad.action and ad.action_slot:
        for layer in checked(ad.action.layers):
            for strip in checked(layer.strips):
                for bag in checked(strip.channelbags):
                    if bag.slot_handle != ad.action_slot.handle:
                        continue
                    result["channel_total"] += len(bag.fcurves)
                    for curve in islice(checked(bag.fcurves), limit - len(result["channels"])):
                        result["channels"].append(dict(layer=layer.name, data_path=curve.data_path,
                                                       key=_key(paths, curve.data_path),
                                                       array_index=curve.array_index, mute=curve.mute))
    for track in checked(ad.nla_tracks):
        stack = list(checked(track.strips))[::-1]
        while stack:
            check_time()
            strip = stack.pop()
            result["strip_total"] += 1
            if len(result["strips"]) < limit:
                result["strips"].append(dict(track=track.name, track_mute=track.mute,
                                             name=strip.name, type=strip.type, mute=strip.mute,
                                             action=_ref(strip.action), slot=_slot(strip)))
            if strip.type == "META":
                stack.extend(list(checked(strip.strips))[::-1])
    result.update(channels_truncated=result["channel_total"] > limit,
                  strips_truncated=result["strip_total"] > limit)
    return result


def _target(target, kind, keys, paths):
    context = kind == "CONTEXT_PROP"
    prop = kind in ("SINGLE_PROP", "CONTEXT_PROP")
    block = None if context else target.id
    missing = not context and (block is None or block.is_missing)
    bone = target.bone_target if not prop else None
    if bone and not missing:
        pose = getattr(block, "pose", None)
        missing = pose is None or pose.bones.get(bone) is None
    path = target.data_path if prop else None
    return dict(id=_ref(block), id_type=None if context else target.id_type,
                context_property=target.context_property if context else None, data_path=path,
                key=_key(paths, path) if path and block == keys else None, bone_target=bone,
                transform_space=None if prop else target.transform_space,
                transform_type=target.transform_type if kind == "TRANSFORMS" else None,
                fallback_used=target.is_fallback_used if prop else None, missing=missing)


def _variables(driver, keys, paths, limit):
    rows, missing = [], 0
    for variable in checked(driver.variables):
        targets = []
        for target in checked(variable.targets):
            item = _target(target, variable.type, keys, paths)
            missing += int(item["missing"])
            if len(targets) < limit:
                targets.append(item)
        if len(rows) < limit:
            rows.append(dict(name=variable.name, type=variable.type, targets=targets,
                             target_total=len(variable.targets), targets_truncated=len(variable.targets) > limit))
    return rows, missing


def _describe(item, fields, keys, paths, limit):
    direction, owner, index, curve, primary, names = item
    driver = curve.driver
    result = dict(direction=direction, index=index, owner=dict(_ref(owner), id_type=owner.id_type),
                  key=primary, keys=names[:limit], key_total=len(names), keys_truncated=len(names) > limit,
                  data_path=curve.data_path, array_index=curve.array_index, driver_type=driver.type,
                  mute=curve.mute, is_valid=driver.is_valid, curve_valid=curve.is_valid,
                  variable_total=len(driver.variables), variables_truncated=len(driver.variables) > limit,
                  use_self=driver.use_self)
    if "expression" in fields:
        result["expression"] = driver.expression if driver.type == "SCRIPTED" else None
    if "variables" in fields or "missing_targets" in fields:
        result["variables"], result["missing_targets"] = _variables(driver, keys, paths, limit)
    return {k: result[k] for k in fields}


def shape_drivers(*, name=None, uid=None, key=None, offset=0, limit=10, fields=None):
    """检查原始网格的形态键驱动、当前动作槽及 NLA 条带。仅读取，不执行表达式或切换帧。

    INCOMING 是 Key 自身的驱动，OUTGOING 是其他数据块的驱动变量直接引用这个 Key。
    incoming 和 outgoing 按全体曲线计数，含静音及无效项，自引用只计一次。key 按形态键名
    精确筛选驱动的写入或直接读取路径，索引及转义名称均按原始 Key 解析。动画摘要不随筛选变化。
    is_valid 和 curve_valid 是宿主记录的驱动及曲线标记，missing_targets 仅查缺失 ID 或骨骼。
    不验证任意属性路径，不追踪脚本或间接引用。fields 可选 expression，limit 也限制嵌套样例。
    """
    _text("key", key)
    fields = _mesh_options("shape_drivers", name, uid, "ORIGINAL", limit, fields, offset)
    for group, extra in (("keys", ("key_total", "keys_truncated")),
                         ("variables", ("variable_total", "variables_truncated"))):
        if group in fields:
            fields += tuple(k for k in extra if k not in fields)

    def read():
        bpy, scene, _, obj = resolve_mesh(name, uid)
        keys = obj.data.shape_keys
        paths = _paths(keys)
        if key is not None and key not in paths.values():
            raise QueryError("SHAPE_KEY_NOT_FOUND", "指定的形态键不存在")
        counts = dict(incoming=0, outgoing=0)
        selected = []
        for direction, owner, index, curve in _curves(bpy, keys):
            counts[direction.lower()] += 1
            primary = _key(paths, curve.data_path) if owner == keys else None
            sources = (_key(paths, p) for p in _sources(curve.driver, keys))
            names = list(dict.fromkeys(k for k in chain((primary,), sources) if k is not None))
            if key is not None and key not in names:
                continue
            if direction == "OUTGOING" and len(names) == 1:
                primary = names[0]
            selected.append((direction, owner, index, curve, primary, names))
        page = _page(selected, offset, limit, lambda item: _describe(item, fields, keys, paths, limit))
        return dict(binding_info(bpy, scene, obj, limit), key_uid=_uid(keys),
                    animation=_animation(keys, paths, limit), **counts, **page)

    return read
