"""动画 ID、动作及槽的只读索引。只认显式绑定，不按名称、列表位置或 UI 活动状态猜测。"""

from collections import Counter, defaultdict
from itertools import islice

from ._core import QueryError, checked
from ._plans import _validate_uid
from ._queries import _host, _invalid, _options, _ordered, _page, _ref, _target, _text
from ._shape_drivers import _slot


OWNER_KINDS = ("OBJECT", "DATA", "SHAPE_KEYS")
ACTION_DEFAULT_FIELDS = {
    "animation": ("object", "owner", "owner_kind", "frame", "subframe", "fps", "fps_base",
                  "action", "slot", "slot_status", "bag_total", "curve_total", "action_blend_type",
                  "action_extrapolation", "action_influence", "use_nla", "use_tweak_mode",
                  "track_total", "strip_total", "driver_total", "drivers", "drivers_truncated"),
    "actions": ("name", "uid", "library_uid", "users", "slot_total", "layer_total", "strip_total",
                "bag_total", "curve_total", "frame_range", "owner_total", "binding_total"),
    "action_slots": ("index", "handle", "identifier", "target_id_type", "bag_total", "curve_total",
                     "owner_total", "binding_total"),
    "action_bindings": ("owner", "kind", "slot", "slot_status", "track_index", "track", "path",
                        "strip", "track_mute", "strip_mute", "use_nla", "use_tweak_mode"),
}
ACTION_FIELDS = {
    "animation": ACTION_DEFAULT_FIELDS["animation"] + (
        "owner_users", "slot_handle", "last_slot_identifier", "action_tweak_storage",
        "action_slot_handle_tweak_storage"),
    "actions": ACTION_DEFAULT_FIELDS["actions"] + (
        "curve_frame_range", "use_frame_range", "use_cyclic", "use_fake_user", "active_total", "nla_total"),
    "action_slots": ACTION_DEFAULT_FIELDS["action_slots"] + (
        "name_display", "active", "select", "active_total", "nla_total"),
    "action_bindings": ACTION_DEFAULT_FIELDS["action_bindings"] + (
        "slot_handle", "last_slot_identifier", "track_solo"),
}
_COUNTS = {"owner_total", "binding_total", "active_total", "nla_total"}


def validate_owner(name, uid, owner):
    _text("name", name)
    if uid is not None:
        _validate_uid("uid", uid)
    if type(owner) is not str or owner not in OWNER_KINDS:
        _invalid("owner", "owner 须为 OBJECT、DATA 或 SHAPE_KEYS")


def resolve_owner(name, uid, owner):
    bpy, scene, layer = _host()
    obj = _target(scene, layer, name, uid, expected=None)
    block = obj if owner == "OBJECT" else obj.data
    if owner == "SHAPE_KEYS":
        block = getattr(block, "shape_keys", None)
    return bpy, scene, layer, obj, block


def validate_handle(value):
    if type(value) is not int or not -(2 ** 31) <= value < 2 ** 31:
        _invalid("slot_handle", "槽句柄须为有符号 32 位整数")


def resolve_action(action_uid):
    bpy, _, _ = _host()
    for action in checked(bpy.data.actions):
        if action.session_uid == action_uid:
            return action
    raise QueryError("ACTION_NOT_FOUND", "当前文件中没有指定动作", action_uid=action_uid)


def require_slot(action, slot_handle):
    for slot in checked(action.slots):
        if slot.handle == slot_handle:
            return slot
    raise QueryError("SLOT_NOT_FOUND", "此动作中没有指定槽", action_uid=action.session_uid,
                     slot_handle=slot_handle)


def _owner_ref(block):
    return dict(_ref(block), id_type=block.id_type) if block is not None else None


def _binding_status(block, link, slot):
    if block is None:
        return "NO_OWNER"
    if link is None:
        return "NO_ANIMATION"
    if link.action is None:
        return "NO_ACTION"
    return "BOUND" if slot else "UNASSIGNED"


def owner_info(scene, obj, block, owner):
    ad = block.animation_data if block is not None else None
    slot = _slot(ad) if ad is not None else None
    return dict(object=_ref(obj), owner=_owner_ref(block), owner_kind=owner,
                frame=scene.frame_current, subframe=scene.frame_subframe,
                fps=scene.render.fps, fps_base=scene.render.fps_base,
                action=_ref(ad.action) if ad is not None else None,
                slot=slot, slot_status=_binding_status(block, ad, slot),
                use_nla=ad.use_nla if ad is not None else None,
                use_tweak_mode=ad.use_tweak_mode if ad is not None else None)


def _layout(action):
    # 不调用任何 ensure / new。缺失通道包的槽也必须能被列举。
    bags, curves = Counter(), Counter()
    strips = 0
    for layer in checked(action.layers):
        for strip in checked(layer.strips):
            strips += 1
            if strip.type == "KEYFRAME":
                for bag in checked(strip.channelbags):
                    bags[bag.slot_handle] += 1
                    curves[bag.slot_handle] += len(bag.fcurves)
    return strips, bags, curves


def animation(*, name=None, uid=None, owner="OBJECT", limit=10, fields=None):
    """读当前场景对象的动画归属。owner 分别选择对象 OBJECT、数据 DATA 或形态键 SHAPE_KEYS。

    slot_status 区分 NO_OWNER、NO_ANIMATION、NO_ACTION、UNASSIGNED、BOUND。bag_total 和
    curve_total 只计当前绑定槽。strip_total 计所有 NLA 条带。驱动只预览前 limit 项。
    返回当前场景帧，不切帧。检查最终姿势请在同帧另读 pose_bones 的求值结果。
    """
    validate_owner(name, uid, owner)
    keys = _options("animation", limit, fields)
    if "drivers" in keys:
        keys += tuple(k for k in ("driver_total", "drivers_truncated") if k not in keys)

    def read():
        from ._nla import iter_strips

        _, scene, _, obj, block = resolve_owner(name, uid, owner)
        values = owner_info(scene, obj, block, owner)
        ad = block.animation_data if block is not None else None
        drivers = ad.drivers if ad is not None else ()
        values.update(owner_users=block.users if block is not None else 0,
                      bag_total=0, curve_total=0, driver_total=len(drivers),
                      drivers_truncated=len(drivers) > limit, track_total=len(ad.nla_tracks) if ad else 0)
        if values["slot_status"] == "BOUND" and {"bag_total", "curve_total"}.intersection(keys):
            _, bags, curves = _layout(ad.action)
            handle = values["slot"]["handle"]
            values.update(bag_total=bags[handle], curve_total=curves[handle])
        if "strip_total" in keys:
            values["strip_total"] = sum(1 for _ in iter_strips(ad))
        if "drivers" in keys:
            values["drivers"] = [
                dict(data_path=c.data_path, array_index=c.array_index, mute=c.mute, type=c.driver.type,
                     variable_total=len(c.driver.variables)) for c in islice(checked(drivers), limit)]
        for key in keys:
            if key not in values:
                attr = "action_slot_handle" if key == "slot_handle" else key
                value = getattr(ad, attr) if ad is not None else None
                values[key] = _ref(value) if key == "action_tweak_storage" else value
        return {k: values[k] for k in keys}

    return read


def _links(action, users):
    from ._nla import iter_strips

    for block in _ordered(users):
        ad = getattr(block, "animation_data", None)
        if ad is None:
            continue
        if ad.action == action:
            yield block, ad, ad, None, None, None
        for i, track, path, strip in iter_strips(ad):
            if strip.action == action:
                yield block, ad, strip, i, track, path


def _counts(action, users, by_slot=False):
    owners, counts = defaultdict(set), defaultdict(Counter)
    for block, _, link, _, track, _ in _links(action, users):
        handle = None
        if by_slot:
            if link.action_slot is None:
                continue
            handle = link.action_slot.handle
        owners[handle].add(block.session_uid)
        counts[handle]["active_total" if track is None else "nla_total"] += 1
        counts[handle]["binding_total"] += 1
        counts[handle]["owner_total"] = len(owners[handle])
    return counts


def actions(*, name=None, uid=None, offset=0, limit=10, fields=None):
    """分页列出当前文件动作，包括空动作和未使用的动作。name 和 uid 对动作本身作精确筛选。

    users 为 Blender 用户数。owner_total 按直接引用此动作的动画 ID 去重，binding_total 计
    AnimData.action 和所有 NLA 条带引用（包括静音），不含约束和微调暂存。strip_total 计
    动作层内的条带。frame_range 为动作范围，curve_frame_range 为曲线范围。
    """
    _text("name", name)
    if uid is not None:
        _validate_uid("uid", uid)
    keys = _options("actions", limit, fields, offset)

    def read():
        bpy, _, _ = _host()
        ordered = _ordered(a for a in checked(bpy.data.actions)
                           if (name is None or a.name == name) and (uid is None or a.session_uid == uid))
        subset = ordered[offset:offset + limit]
        users = bpy.data.user_map(subset=subset) if subset and _COUNTS.intersection(keys) else {}

        def describe(action):
            values = dict(_ref(action), slot_total=len(action.slots), layer_total=len(action.layers))
            if {"strip_total", "bag_total", "curve_total"}.intersection(keys):
                strips, bags, curves = _layout(action)
                values.update(strip_total=strips, bag_total=sum(bags.values()), curve_total=sum(curves.values()))
            if _COUNTS.intersection(keys):
                counts = _counts(action, users.get(action, ()))[None]
                values.update({k: counts[k] for k in _COUNTS})
            for key in keys:
                if key not in values:
                    value = getattr(action, key)
                    values[key] = list(value) if key in ("frame_range", "curve_frame_range") else value
            return {k: values[k] for k in keys}

        return _page(ordered, offset, limit, describe)

    return read


def action_slots(*, action_uid, offset=0, limit=10, fields=None):
    """按存储顺序列出动作槽和各槽曲线、直接绑定数，包含空槽。index 从零开始。

    handle 只在此动作内有效。active 是界面状态。owner_total 按动画 ID 去重，
    binding_total 计活动动作和 NLA 引用，详情用 action_bindings。查询不创建槽或通道包。
    """
    _validate_uid("action_uid", action_uid)
    keys = _options("action_slots", limit, fields, offset)

    def read():
        action = resolve_action(action_uid)
        counts = None
        if _COUNTS.intersection(keys):
            bpy, _, _ = _host()
            counts = _counts(action, bpy.data.user_map(subset=[action]).get(action, ()), True)
        if {"bag_total", "curve_total"}.intersection(keys):
            _, bags, curves = _layout(action)

        def describe(i):
            slot = action.slots[i]
            values = {"index": i}
            if counts is not None:
                values.update({k: counts[slot.handle][k] for k in _COUNTS})
            if {"bag_total", "curve_total"}.intersection(keys):
                values.update(bag_total=bags[slot.handle], curve_total=curves[slot.handle])
            return {k: values[k] if k in values else getattr(slot, k) for k in keys}

        return dict(action=_ref(action), action_uid=action_uid,
                    **_page(range(len(action.slots)), offset, limit, describe))

    return read


def action_bindings(*, action_uid, slot_handle=None, offset=0, limit=10, fields=None):
    """反查当前文件中动作的直接绑定，可按该动作的槽句柄筛选。返回实际 ID，保留重复引用。

    按 ID 名称、UID、活动动作 ACTIVE、轨道和条带顺序分页。NLA 包含静音和嵌套条带。
    只计 AnimData.action 和 NLA 条带，不含动作约束或微调暂存。引用不代表当前求值有贡献。
    """
    _validate_uid("action_uid", action_uid)
    if slot_handle is not None:
        validate_handle(slot_handle)
    keys = _options("action_bindings", limit, fields, offset)

    def read():
        action = resolve_action(action_uid)
        if slot_handle is not None:
            require_slot(action, slot_handle)
        bpy, _, _ = _host()
        users = bpy.data.user_map(subset=[action]).get(action, ())
        page, total = [], 0
        for block, ad, link, i, track, path in _links(action, users):
            slot = _slot(link)
            if slot_handle is not None and (slot is None or slot["handle"] != slot_handle):
                continue
            if offset <= total < offset + limit:
                row = dict(owner=_owner_ref(block), kind="ACTIVE" if track is None else "NLA",
                           slot=slot, slot_status=_binding_status(block, link, slot),
                           track_index=i, path=path, track=track.name if track else None,
                           track_mute=track.mute if track else None, track_solo=track.is_solo if track else None,
                           strip=link.name if track else None, strip_mute=link.mute if track else None,
                           use_nla=ad.use_nla, use_tweak_mode=ad.use_tweak_mode)
                if "slot_handle" in keys:
                    row["slot_handle"] = link.action_slot_handle
                if "last_slot_identifier" in keys:
                    row["last_slot_identifier"] = link.last_slot_identifier
                page.append({k: row[k] for k in keys})
            total += 1
        return dict(action=_ref(action), action_uid=action_uid, slot_handle=slot_handle,
                    **_page(range(total), offset, limit, lambda i: page[i - offset]))

    return read
