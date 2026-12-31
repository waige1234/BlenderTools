"""只读展开指定集合空物体与几何节点宿主生成的可追溯网格实例。"""

from math import isfinite

from ._core import QueryError, checked
from ._materials import resolve
from ._plans import _validate_uid
from ._queries import _invalid


_MAX_INSTANCERS = 32
_MAX_INSTANCES = 256
_MAX_ROWS = 100_000


def validate_instancers(instancer_uids):
    if type(instancer_uids) not in (tuple, list) or len(instancer_uids) > _MAX_INSTANCERS:
        _invalid("instancer_uids", "最多指定 32 个实例宿主")
    ids = tuple(instancer_uids)
    for uid in ids:
        _validate_uid("instancer_uids", uid)
    if len(set(ids)) != len(ids):
        _invalid("instancer_uids", "不能重复指定宿主")
    return ids


def _hosts(current, ids):
    hosts = {}
    for uid in ids:
        obj = resolve(current.objects, uid, "OBJECT")
        if obj.type == "EMPTY" and obj.instance_type == "COLLECTION" and obj.instance_collection:
            hosts[uid] = obj
        elif (obj.type == "MESH" and obj.instance_type == "NONE"
              and any(m.type == "NODES" and m.show_viewport and m.node_group for m in checked(obj.modifiers))):
            hosts[uid] = obj
        else:
            raise QueryError("WRONG_TYPE", "仅支持集合实例空物体或启用几何节点的网格宿主", uid=uid)
    return hosts


def _snapshot(item, parent_uid):
    inst = item.object
    reference = item.instance_object
    if (item.particle_system or inst is None or reference is None or inst.type != "MESH"
            or inst.data != reference.data or not inst.original or inst.original != reference.original):
        # 几何节点现场生成的临时网格可能借用宿主身份，instance_object 却指向空网格。
        raise QueryError("UNSUPPORTED", "实例必须能追溯到独立网格对象", parent_uid=parent_uid)
    source = inst.original
    if source.is_evaluated or source.is_missing or source.type != "MESH" or source.session_uid <= 0:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准实例源对象", parent_uid=parent_uid)
    transform = item.matrix_world.copy()
    if not all(isfinite(v) for row in transform for v in row):
        raise QueryError("INVALID_RESULT", "实例矩阵含非有限坐标", parent_uid=parent_uid)
    key = (source.session_uid, tuple(item.persistent_id))
    return key, (source, inst.data.as_pointer(), transform)


def collect_instances(graph, current, ids):
    """按宿主输入顺序、源 UID、持久 ID 归并。仅取实例，不含宿主自己的网格。"""
    if not ids:
        return []
    if graph.mode != "VIEWPORT":
        raise QueryError("UNSUPPORTED", "实例检查仅支持视口求值")
    hosts = _hosts(current, ids)
    groups = {uid: {} for uid in ids}
    count = 0
    for n, item in enumerate(checked(graph.object_instances), 1):
        if n > _MAX_ROWS:
            raise QueryError("LIMIT_EXCEEDED", "依赖图对象和实例过多", rows=n)
        if not item.is_instance or not item.show_self or not item.parent:
            continue
        parent = item.parent.original
        if not parent or parent.session_uid not in hosts:
            continue
        uid = parent.session_uid
        if hosts[uid] != parent:
            raise QueryError("EVALUATION_UNAVAILABLE", "无法核准实例宿主", uid=uid)
        count += 1
        if count > _MAX_INSTANCES:
            raise QueryError("LIMIT_EXCEEDED", "所选宿主的实例总数过多", instances=count)
        key, snapshot = _snapshot(item, uid)
        if key in groups[uid]:
            raise QueryError("UNSUPPORTED", "同一宿主下的网格实例标识冲突", parent_uid=uid)
        groups[uid][key] = snapshot

    # 迭代器前进后 item 和它的临时求值对象可能失效。只从原件重新获取可借用的求值对象。
    result = []
    for uid, rows in groups.items():
        if not rows:
            raise QueryError("NO_INSTANCES", "指定宿主没有可见实例", uid=uid)
        for (sid, persistent_id), (source, data_pointer, transform) in checked(sorted(rows.items())):
            owner = source.evaluated_get(graph)
            if (not owner.is_evaluated or owner.original != source or owner.type != "MESH"
                    or owner.data.as_pointer() != data_pointer):
                raise QueryError("EVALUATION_UNAVAILABLE", "无法复核实例网格", source_uid=sid)
            info = dict(parent_uid=uid, source_uid=sid, persistent_id=list(persistent_id))
            result.append((owner, transform, info))
    return result
