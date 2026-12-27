"""区分 PointCache 宿主标志和几何节点烘焙配置。不读写缓存文件。"""

from ._core import checked
from ._physics import _modifier, _query, _values
from ._queries import _ref


def _points(owner, cache):
    if cache is None:
        return
    for slot, item in enumerate(checked(cache.point_caches)):
        yield owner, item, slot, slot == cache.point_caches.active_index


def _rows(scene, objects, uid):
    world = scene.rigidbody_world
    if world and (uid is None or (world.collection and any(
            x.session_uid == uid for x in checked(world.collection.all_objects)))):
        yield from _points(dict(kind="RIGID_WORLD", scene=_ref(scene),
                                collection=_ref(world.collection)), world.point_cache)
    for obj in checked(objects):
        for mod in checked(obj.modifiers):
            if mod.type not in {"CLOTH", "SOFT_BODY", "PARTICLE_SYSTEM", "NODES"}:
                continue
            owner = dict(kind=mod.type, object=_ref(obj), modifier=_modifier(mod))
            if mod.type == "NODES":
                for bake in checked(mod.bakes):
                    yield dict(owner, group=_ref(mod.node_group)), bake, None, mod
            elif mod.type == "PARTICLE_SYSTEM":
                ps = mod.particle_system
                if ps:
                    yield from _points(dict(owner, system=ps.name, settings=_ref(ps.settings)), ps.point_cache)
            else:
                yield from _points(owner, mod.point_cache)


def _flags(cache):
    if cache.is_baking:
        return "BAKING"
    if cache.is_outdated:
        return "OUTDATED"
    if cache.is_frame_skip:
        return "SKIPPED"
    return "BAKED" if cache.is_baked else "UNBAKED"


def _describe(scene, owner, item, slot, active):
    if slot is None:
        node = item.node
        override = item.use_custom_simulation_frame_range
        start, end = ((item.frame_start, item.frame_end) if override else (scene.frame_start, scene.frame_end))
        return dict(owner=owner, model="NODE_BAKE", bake_id=item.bake_id,
                    node=node.name if node else None, node_type=node.bl_idname if node else None,
                    mode=item.bake_mode, target=item.bake_target, modifier_target=active.bake_target,
                    directory=item.directory if item.use_custom_path else active.bake_directory,
                    custom_path=item.use_custom_path, custom_frames=override,
                    frames=[start, end], status="CONFIG_ONLY", playback_verified=False)
    flags = _values(item, "is_baked is_baking is_outdated is_frame_skip use_disk_cache use_external "
                    "use_library_path frame_start frame_end frame_step index name filepath info")
    time = scene.frame_current + scene.frame_subframe
    return dict(owner=owner, model="POINT_CACHE", slot=slot, active=active, status=_flags(item),
                in_range=item.frame_start <= time <= item.frame_end, playback_verified=False, **flags)


def simulation_caches(*, object_uid=None, offset=0, limit=20):
    """刚体世界、布料、软体、粒子点缓存及几何节点烘焙项。对象筛选包含所属刚体世界。
    只读配置与标志，保留过期、跳帧、烘焙并存状态。不解析本地化 info，不核验文件、完整性或回放。
    """
    def rows(scene, objects, uid):
        for row in _rows(scene, objects, uid):
            yield (scene, *row)
    return _query(rows, _describe, object_uid, offset, limit)
