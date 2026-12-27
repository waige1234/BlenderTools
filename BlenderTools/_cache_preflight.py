"""点缓存影响与失效证据。不会调整设置、切帧、烘焙、释放或删除缓存。"""

from copy import deepcopy
import os

from . import _cache_disk, _physics, _simulation_caches
from ._core import QueryError, checked
from ._plans import _geometry_id, digest
from ._queries import _host, _invalid, _ordered, _page, _ref, _uid


def _inventory(bpy, scene, inspect_content):
    objects = _ordered(scene.objects)
    rows, risks = [], []
    omitted = set()
    for obj in checked(objects):
        for mod in checked(obj.modifiers):
            if mod.type in {"FLUID", "DYNAMIC_PAINT"}:
                omitted.add(mod.type)
    seen = set()
    for owner_scene in [scene] + [s for s in _ordered(bpy.data.scenes) if s != scene]:
        foreign = owner_scene != scene
        members = objects if not foreign else _ordered(owner_scene.objects)
        lookup = {obj.session_uid: obj for obj in members}
        for raw in checked(_simulation_caches._rows(owner_scene, members, None)):
            owner, item, slot, active = raw
            obj = lookup[owner["object"]["uid"]] if "object" in owner else None
            if obj and foreign and obj.session_uid in seen:
                continue
            if foreign and (slot is None or not (item.use_disk_cache or item.use_external)):
                continue
            row = _simulation_caches._describe(owner_scene, *raw)
            row.update(scene_uid=owner_scene.session_uid, other_scene=foreign, entry=len(rows))
            flags = set()
            if obj and len(obj.users_scene) > 1:
                flags.add("SHARED_OWNER")
            if owner_scene.library or (obj and (obj.library or obj.override_library)):
                flags.add("LINKED_OWNER")
            if slot is not None:
                for key, risk in (("is_baked", "ALREADY_BAKED"), ("is_baking", "BUSY"),
                                  ("is_frame_skip", "FRAME_SKIPPED"), ("is_outdated", "OUTDATED")):
                    if row[key]:
                        flags.add(risk)
                if not row["in_range"]:
                    flags.add("OUTSIDE_RANGE")
                if owner["kind"] == "RIGID_WORLD" and row["use_disk_cache"]:
                    flags.add("WORLD_DISK_UNSUPPORTED")
            rows.append(row)
            risks.append(flags)
        seen.update(lookup)
    disk = _cache_disk.inspect(bpy.data.filepath, rows, risks, inspect_content=inspect_content)
    for i, row in enumerate(rows):
        row.update(disk=disk.get(i), risks=sorted(risks[i]))
    return rows, objects, sorted(omitted)


def _match(row, uid, modifier, slot):
    if row["other_scene"] or row["model"] != "POINT_CACHE":
        return False
    owner = row["owner"]
    if uid is None:
        selected = owner["kind"] == "RIGID_WORLD"
    else:
        selected = (owner.get("object", {}).get("uid") == uid
                    and owner["modifier"]["persistent_uid"] == modifier)
    return selected and (row["active"] if slot is None else row["slot"] == slot)


def _role(row, selected):
    if row["other_scene"]:
        return "OTHER_SCENE_DISK"
    if row["model"] == "NODE_BAKE":
        return "SEPARATE_NODE_CACHE"
    if selected:
        return "TARGET"
    return "POSSIBLE_COLLATERAL" if row["active"] else "INACTIVE_SLOT"


def _impact(rows, omitted, uid, modifier, slot):
    blockers = {"UNSUPPORTED_SYSTEM"} if omitted else set()
    matches, collateral = [], []
    for row in checked(rows):
        role = row["role"] = _role(row, _match(row, uid, modifier, slot))
        if role == "TARGET":
            matches.append(row["entry"])
            if not row["active"]:
                blockers.add("INACTIVE_TARGET")
            if row["owner"]["kind"] not in ("RIGID_WORLD", "CLOTH"):
                blockers.add("UNSUPPORTED_TARGET")
        if role == "POSSIBLE_COLLATERAL":
            collateral.append(row["entry"])
        if role in ("TARGET", "POSSIBLE_COLLATERAL"):
            blockers.update(row["risks"])
            if not row["owner"].get("modifier", {}).get("show_viewport", True):
                blockers.add("DISABLED_MODIFIER")
        elif "CACHE_PATH_COLLISION" in row["risks"]:
            blockers.add("CACHE_PATH_COLLISION")
    if len(matches) != 1:
        blockers.add("AMBIGUOUS_TARGET" if matches else "NO_TARGET")
    if collateral:
        blockers.add("POSSIBLE_COLLATERAL")
    # 实测方向不对称，求值影响也必须提示。其他组合不外推。
    for row in checked(rows):
        effect = None
        if row["role"] == "POSSIBLE_COLLATERAL" and len(matches) == 1:
            pair = (rows[matches[0]]["owner"]["kind"], row["owner"]["kind"])
            effect = {("RIGID_WORLD", "CLOTH"): "BAKE_RISK",
                      ("CLOTH", "RIGID_WORLD"): "EVALUATION_RISK"}.get(pair, "UNVERIFIED")
        row["potential_effect"] = effect
    return dict(target=matches[0] if len(matches) == 1 else None, collateral_count=len(collateral),
                blockers=sorted(blockers), unsupported=omitted, in_place_allowed=False)


def _options(inspect_content, offset, limit):
    _physics._arguments(None, offset, limit)
    if type(inspect_content) is not bool:
        _invalid("inspect_content", "需要布尔值")


def plan_cache_impact(*, object_uid=None, modifier_uid=None, slot=None, inspect_content=False, offset=0, limit=20):
    """只读估计单项点缓存烘焙可能波及的全部活动槽。默认刚体世界，或同时给对象与修改器 UID。
    可选 slot 为槽序号。默认检查本地命名布料的磁盘清单，可显式读取文件头与 SHA-256。报告不能执行。
    """
    _options(inspect_content, offset, limit)
    _physics._arguments(object_uid, offset, limit)
    if (object_uid is None) != (modifier_uid is None) or (
            modifier_uid is not None and (type(modifier_uid) is not int or modifier_uid <= 0)):
        _invalid("modifier_uid", "对象 UID 和修改器 persistent_uid 须同时提供")
    if slot is not None and (type(slot) is not int or slot < 0):
        _invalid("slot", "需要非负槽序号")

    def read():
        bpy, scene, _ = _host()
        rows, _, omitted = _inventory(bpy, scene, inspect_content)
        return dict(_physics._context(scene), **_impact(rows, omitted, object_uid, modifier_uid, slot),
                    **_page(rows, offset, limit, lambda x: x))
    return read


def _sources(bpy, scene, objects, rows):
    header = _physics._header(bpy, scene)
    clock = [scene.render.fps, scene.render.fps_base, scene.frame_start, scene.frame_end,
             scene.unit_settings.scale_length, scene.use_gravity, list(scene.gravity)]
    systems = [_physics._system(*args) for args in checked(_physics._systems(scene, objects, None))]
    settings, geometry, pins = [], [], []
    unsupported = set()
    for obj in checked(objects):
        cloth = [m for m in checked(obj.modifiers) if m.type == "CLOTH"]
        if not (cloth or obj.rigid_body or any(m.type == "COLLISION" for m in checked(obj.modifiers))):
            continue
        geometry.append([obj.session_uid, _uid(obj.data), list(obj.location), list(obj.scale),
                         list(obj.rotation_euler), list(obj.rotation_quaternion), list(obj.rotation_axis_angle),
                         obj.rotation_mode, _uid(obj.parent)])
        if obj.type != "MESH" or obj.data.is_editmode:
            unsupported.add("UNVERIFIED_GEOMETRY")
            continue
        geometry.append(_geometry_id(obj.data))
        if obj.animation_data or obj.data.animation_data or obj.data.shape_keys or obj.constraints or obj.parent:
            unsupported.add("DYNAMIC_INPUT")
        for mod in cloth:
            settings.append(_physics._cloth(obj, mod))
            name = mod.settings.vertex_group_mass
            group = obj.vertex_groups.get(name) if name else None
            if name and not group:
                unsupported.add("MISSING_PIN_GROUP")
            if group:
                pins.append([obj.session_uid, group.name, digest([
                    (v.index, g.weight) for v in checked(obj.data.vertices) for g in v.groups if g.group == group.index
                ])])
    config, flags, disk = [], [], []
    for row in checked(rows):
        config.append({k: v for k, v in row.items() if k not in {
            "disk", "info", "risks", "is_baked", "is_baking", "is_frame_skip", "is_outdated", "status", "in_range"}})
        flags.append([row.get(k) for k in ("is_baked", "is_baking", "is_frame_skip", "is_outdated")])
        disk.append(row["disk"])
    groups = dict(clock_gravity=clock, world=header["world"], systems=systems,
                  cloth=settings, geometry=geometry, pins=pins, layout=config, flags=flags, disk=disk)
    return {name: digest(value) for name, value in groups.items()}, unsupported


def _baseline(value):
    if value is None:
        return None
    try:
        if (type(value) is dict and set(value) == {"scope", "groups", "digest"}
                and type(value["groups"]) is dict and type(value["scope"]) is str
                and value["digest"] == digest([value["scope"], value["groups"]])):
            return deepcopy(value)
    except (ValueError, TypeError, RecursionError, OverflowError):
        pass
    _invalid("baseline", "需要 plan_cache_invalidation 返回的完整 snapshot")


def plan_cache_invalidation(*, baseline=None, inspect_content=False, offset=0, limit=20):
    """当前缓存风险与分组快照。传同进程、场景、文件及相同检查模式的 snapshot 比较。
    区分输入、标志和磁盘内容变化，不清缓存，不根据无变化断定回放有效。
    """
    _options(inspect_content, offset, limit)
    previous = _baseline(baseline)

    def read():
        bpy, scene, _ = _host()
        scope = digest([os.getpid(), scene.session_uid, bpy.data.filepath, inspect_content])
        if previous and scope != previous["scope"]:
            raise QueryError("BASELINE_MISMATCH", "基线的进程、场景、文件或磁盘检查模式不一致")
        rows, objects, omitted = _inventory(bpy, scene, inspect_content)
        groups, risks = _sources(bpy, scene, objects, rows)
        if previous and groups.keys() != previous["groups"].keys():
            _invalid("baseline", "基线的检查项不一致")
        changed = [k for k, v in groups.items() if previous and previous["groups"][k] != v]
        risks.update(risk for row in rows for risk in row["risks"] if risk not in ("ALREADY_BAKED", "CACHE_FILES_PRESENT"))
        if omitted:
            risks.add("UNSUPPORTED_SYSTEM")
        for key in changed:
            risks.add({"flags": "CACHE_FLAGS_CHANGED", "disk": "CACHE_DISK_CHANGED"}.get(key, "INPUT_CHANGED"))
        snapshot = dict(scope=scope, groups=groups, digest=digest([scope, groups]))
        return dict(_physics._context(scene), snapshot=snapshot, compared=previous is not None,
                    changed=changed, risks=sorted(risks), unsupported=omitted, playback_verified=False,
                    **_page(rows, offset, limit, lambda x: x))
    return read
