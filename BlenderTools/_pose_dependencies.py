"""原始姿势依赖。分页控制证据量，不影响编辑保护或依赖指纹。"""

from collections import Counter, defaultdict, deque
from hashlib import sha256
from itertools import chain
import re
from sys import maxsize

from ._armature import _depth
from ._constraints import _row as _constraint
from ._core import check_time, checked
from ._plans import digest
from ._queries import _invalid, _ordered, _page, _ref
from ._rig import pose_bone, resolve_armature, rig_info, rig_options
from ._shape_drivers import _slot, _variables


DEPENDENCY_DEFAULT_FIELDS = (
    "kind", "relation", "owner", "bone", "name", "mute", "blocker", "details",
)
DEPENDENCY_FIELDS = DEPENDENCY_DEFAULT_FIELDS
_BONE_PATH = re.compile(r'(?:pose\.|data\.)?bones\[(?:"(?:\\.|[^"\\])*"|[0-9]+)\](?=$|[.\[])')
_CONSTRAINT_FIELDS = (
    "index", "type", "target", "subtarget", "owner_space", "target_space", "space_object",
    "space_subtarget", "influence", "enabled", "is_valid", "settings",
)
_EXTRA_TARGETS = ("pole_target", "camera", "depth_object")


def _hierarchy(obj, bone):
    pose_bone(obj, bone)
    parents, depths, children, paths = {}, {}, defaultdict(list), {}
    for index, channel in enumerate(checked(obj.pose.bones)):
        _depth(channel, depths)
        parent = channel.parent.name if channel.parent else None
        parents[channel.name] = parent
        children[parent].append(channel.name)
        paths[channel.path_from_id()] = paths[f"pose.bones[{index}]"] = channel.name
    # 数据骨骼的索引顺序不一定等于姿势通道顺序。转义交给宿主处理。
    for index, rest in enumerate(checked(obj.data.bones)):
        for path in (rest.path_from_id(), f"bones[{index}]"):
            paths[path] = paths["data." + path] = rest.name
    ancestors, descendants = [], []
    parent = parents[bone]
    while parent is not None:
        check_time()
        ancestors.append(parent)
        parent = parents[parent]
    # 按层级遍历，深链不用递归。
    pending = deque(children[bone])
    while pending:
        check_time()
        child = pending.popleft()
        descendants.append(child)
        pending.extend(children[child])
    relations = {bone: "TARGET", **dict.fromkeys(ancestors, "ANCESTOR"),
                 **dict.fromkeys(descendants, "DESCENDANT")}
    return parents, ancestors, descendants, relations, paths


def _bone(paths, path):
    match = _BONE_PATH.match(path)
    return paths.get(match.group()) if match else None


def _relation(owner, relations, bone):
    if bone is None:
        return "OBJECT" if owner.id_type == "OBJECT" else "DATA"
    return relations.get(bone, "OTHER")


def _row(owner, kind, blocker, relation, bone, name, mute, **details):
    return dict(kind=kind, blocker=blocker, relation=relation, owner=dict(_ref(owner), id_type=owner.id_type),
                bone=bone, name=name, mute=mute, details=details)


def _references(constraint, rig):
    return (any(getattr(constraint, key, None) == rig for key in ("target", "space_object", *_EXTRA_TARGETS))
            or any(t.target == rig for t in checked(getattr(constraint, "targets", ()))))


def _constraints(owner, obj, relations):
    channels = owner.pose.bones if owner.type == "ARMATURE" and owner.pose else ()
    for source in chain((owner,), checked(channels)):
        bone = None if source == owner else source.name
        for index, constraint in enumerate(checked(source.constraints)):
            if owner != obj:
                if not _references(constraint, obj):
                    continue
                reason, relation = "EXTERNAL_CONSTRAINT", "EXTERNAL"
            else:
                relation = _relation(owner, relations, bone)
                if constraint.type in ("IK", "SPLINE_IK"):
                    reason = "IK_CONSTRAINT"
                else:
                    reason = "OBJECT_CONSTRAINT" if bone is None else "POSE_CONSTRAINT"
            details = _constraint(index, constraint, None, _CONSTRAINT_FIELDS, maxsize)
            for attr in _EXTRA_TARGETS:
                if hasattr(constraint, attr):
                    details[attr] = _ref(getattr(constraint, attr))
            if constraint.type in ("IK", "SPLINE_IK"):
                details["chain_count"] = constraint.chain_count
            yield _row(owner, "CONSTRAINT", reason, relation, bone, constraint.name, constraint.mute, **details)


def _reads_rig(driver, obj):
    return any(t.id in (obj, obj.data) for v in checked(driver.variables) if v.type != "CONTEXT_PROP"
               for t in checked(v.targets))


def _drivers(owner, obj, ad, paths, relations):
    external = owner not in (obj, obj.data)
    for index, curve in enumerate(checked(ad.drivers)):
        driver = curve.driver
        if external and not _reads_rig(driver, obj):
            continue
        variables, missing = _variables(driver, None, {}, maxsize)
        for variable in checked(variables):
            for target in checked(variable["targets"]):
                target.pop("key")
                ref = target["id"]
                direct = ref is not None and ref["uid"] in (obj.session_uid, obj.data.session_uid)
                target["direct"] = direct
                target["bone"] = (target["bone_target"] or _bone(paths, target["data_path"] or "")
                                  if direct else None)
        bone = None if external else _bone(paths, curve.data_path)
        relation = "EXTERNAL" if external else _relation(owner, relations, bone)
        yield _row(owner, "DRIVER", "EXTERNAL_DRIVER" if external else "POSE_DRIVER",
                   relation, bone, curve.data_path, curve.mute, index=index, data_path=curve.data_path,
                   array_index=curve.array_index, driver_type=driver.type, is_valid=driver.is_valid,
                   curve_valid=curve.is_valid, use_self=driver.use_self, missing_targets=missing,
                   expression_id=digest(driver.expression) if driver.type == "SCRIPTED" else None,
                   variable_total=len(variables), variables=variables)


def _animation(owner, ad, paths, relations):
    relation = _relation(owner, relations, None)
    slot = _slot(ad)
    if ad.action:
        yield _row(owner, "ACTION", "POSE_ACTION", relation, None, ad.action.name, False,
                   action=_ref(ad.action), slot=slot)
    if ad.action and slot:
        for layer in checked(ad.action.layers):
            for strip in checked(layer.strips):
                for bag in checked(strip.channelbags):
                    if bag.slot_handle != slot["handle"]:
                        continue
                    for curve in checked(bag.fcurves):
                        bone = _bone(paths, curve.data_path)
                        yield _row(owner, "CHANNEL", "POSE_ACTION", _relation(owner, relations, bone),
                                   bone, curve.data_path, curve.mute, layer=layer.name, slot=slot,
                                   data_path=curve.data_path, array_index=curve.array_index)
    for track in checked(ad.nla_tracks):
        stack = list(checked(track.strips))[::-1]
        while stack:
            check_time()
            strip = stack.pop()
            yield _row(owner, "NLA", "POSE_NLA", relation, None, strip.name, strip.mute,
                       type=strip.type, action=_ref(strip.action), slot=_slot(strip), track=track.name,
                       track_mute=track.mute, use_nla=ad.use_nla)
            if strip.type == "META":
                stack.extend(list(checked(strip.strips))[::-1])


def _rows(bpy, obj, paths, relations):
    users = bpy.data.user_map(subset=[obj, obj.data])
    others = _ordered(u for u in checked(chain(users[obj], users[obj.data])) if u not in (obj, obj.data))
    for owner in chain((obj, obj.data), checked(others)):
        if owner.id_type == "OBJECT":
            yield from _constraints(owner, obj, relations)
        ad = getattr(owner, "animation_data", None)
        if ad is not None:
            yield from _drivers(owner, obj, ad, paths, relations)
            if owner in (obj, obj.data):
                yield from _animation(owner, ad, paths, relations)


def _describe(row, fields, limit):
    details = row["details"]
    if "variables" in details:
        details["variables_truncated"] = len(details["variables"]) > limit
        details["variables"] = details["variables"][:limit]
        for variable in details["variables"]:
            variable["targets_truncated"] = variable["target_total"] > limit
            variable["targets"] = variable["targets"][:limit]
    settings = details.get("settings")
    if settings and "targets" in settings:
        settings["targets_truncated"] = settings["target_total"] > limit
        settings["targets"] = settings["targets"][:limit]
    return {key: row[key] for key in fields}


def _scan(bpy, obj, bone, offset, limit, fields):
    parents, ancestors, descendants, relations, paths = _hierarchy(obj, bone)
    # 逐行累积定长指纹。长动作只保留本页行，不对所有通道一次性构造 JSON。
    signature = sha256(digest((obj.session_uid, obj.data.session_uid, bone, list(parents.items()))).encode())
    counts, kinds, page = Counter(), Counter(), []
    for index, row in enumerate(checked(_rows(bpy, obj, paths, relations))):
        signature.update(digest(row).encode())
        counts[row["blocker"]] += 1
        kinds[row["kind"]] += 1
        if offset <= index < offset + limit:
            page.append(_describe(row, fields, limit))
    ik = counts["IK_CONSTRAINT"]
    return dict(
        blockers=list(counts), dependency_id=signature.hexdigest(),
        ancestor_total=len(ancestors), ancestors=ancestors[:limit], ancestors_truncated=len(ancestors) > limit,
        descendant_total=len(descendants), descendants=descendants[:limit],
        descendants_truncated=len(descendants) > limit,
        constraint_total=counts["OBJECT_CONSTRAINT"] + counts["POSE_CONSTRAINT"] + ik, ik_total=ik,
        driver_total=counts["POSE_DRIVER"], external_constraint_total=counts["EXTERNAL_CONSTRAINT"],
        external_driver_total=counts["EXTERNAL_DRIVER"], nla_total=counts["POSE_NLA"],
        action_total=kinds["ACTION"], channel_total=kinds["CHANNEL"],
        **_page(range(sum(kinds.values())), offset, limit, lambda i: page[i - offset]),
    )


def inspect_dependencies(bpy, obj, bone, limit):
    """编辑预检与只读查询共用扫描，保留完整阻止码和分页前的依赖指纹。"""
    return _scan(bpy, obj, bone, 0, limit, DEPENDENCY_DEFAULT_FIELDS)


def pose_dependencies(*, name=None, uid=None, bone, offset=0, limit=10, fields=None):
    """按精确骨名检查姿势编辑的依赖。对象或姿势模式，只读原始数据，不执行表达式。

    列出父链和后代，保守阻止同骨架对象与骨架数据的约束、驱动、绑定动作和 NLA
    条带，以及外部直接读取该对象或数据的驱动、以它为目标的约束。含静音和无效项。
    constraint_total 含本骨架 IK。channel_total 只数当前动作绑定槽。外部引用单独计数。
    relation 区分约束或曲线写入对象与目标骨的关系。外部读取路径见 details。
    fields 和分页只筛选 items，limit 同时限制嵌套样例。未追踪脚本、间接引用或蒙皮。
    """
    if bone is None:
        _invalid("bone", "须提供精确骨名")
    keys = rig_options("pose_dependencies", name, uid, offset, limit, fields, bone)

    def read():
        bpy, scene, _, obj = resolve_armature(name, uid)
        return {**rig_info(bpy, scene, obj, limit), "source": "ORIGINAL", "bone": bone,
                **_scan(bpy, obj, bone, offset, limit, keys)}

    return read
