"""当前场景的模拟配置与已存在的求值快照。只读入口不推进时间或请求刷新。"""

from ._core import QueryError, checked
from ._queries import _host, _invalid, _ordered, _page, _ref, _target


def _values(source, fields):
    return {field: getattr(source, field) for field in fields.split()}


def _modifier(mod):
    return _values(mod, "name type persistent_uid show_viewport show_render")


def _arguments(uid, offset, limit):
    if uid is not None and (type(uid) is not int or uid <= 0):
        _invalid("object_uid", "需要正整数对象 UID")
    if type(offset) is not int or offset < 0:
        _invalid("offset", "需要非负整数")
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "需要 1 至 100 的整数")


def _context(scene):
    return dict(scene=_ref(scene), frame=scene.frame_current, subframe=scene.frame_subframe,
                fps=scene.render.fps/scene.render.fps_base, scale=scene.unit_settings.scale_length)


def _query(rows, describe, uid, offset, limit, header=None):
    _arguments(uid, offset, limit)

    def read():
        bpy, scene, layer = _host()
        objects = _ordered(scene.objects) if uid is None else [_target(scene, layer, None, uid, expected=None)]
        result = _context(scene)
        if header:
            result.update(header(bpy, scene))
        entries = list(checked(rows(scene, objects, uid)))
        result.update(_page(entries, offset, limit, lambda row: describe(*row)))
        return result
    return read


def _header(bpy, scene):
    world = scene.rigidbody_world
    types = ("RigidBodyWorld", "ClothModifier", "ParticleSystem", "Curves", "PointCache",
             "GeometryNodeSimulationOutput", "NodesModifierBake")
    return dict(gravity=list(scene.gravity), use_gravity=scene.use_gravity,
                rna={name: hasattr(bpy.types, name) for name in types},
                bullet=getattr(bpy.app.build_options, "bullet", None),
                world=None if not world else dict(
                    _values(world, "enabled time_scale substeps_per_frame solver_iterations use_split_impulse"),
                    collection=_ref(world.collection), constraints=_ref(world.constraints)))


def _systems(scene, objects, uid):
    world = scene.rigidbody_world
    members = set()
    if world and world.collection:
        members = {x.session_uid for x in checked(world.collection.all_objects)}
    for obj in checked(objects):
        if obj.rigid_body:
            yield obj, "RIGID_BODY", obj.rigid_body, obj.session_uid in members
        if obj.rigid_body_constraint:
            yield obj, "RIGID_CONSTRAINT", obj.rigid_body_constraint, None
        if obj.field and obj.field.type != "NONE":
            yield obj, "FIELD", obj.field, None
        for mod in checked(obj.modifiers):
            if mod.type in {"CLOTH", "COLLISION", "SOFT_BODY", "PARTICLE_SYSTEM", "FLUID", "DYNAMIC_PAINT"}:
                yield obj, mod.type, mod, None
            if mod.type == "NODES" and len(mod.bakes):
                yield obj, "GEOMETRY_NODES", mod, None


def _system(obj, kind, item, member):
    row = dict(object=_ref(obj), kind=kind)
    if kind == "RIGID_BODY":
        row.update(in_world_collection=member, **_values(
            item, "type enabled kinematic mass collision_shape friction restitution linear_damping angular_damping"))
    elif kind == "RIGID_CONSTRAINT":
        row.update(type=item.type, enabled=item.enabled, first=_ref(item.object1), second=_ref(item.object2))
    elif kind == "FIELD":
        row.update(_values(item, "type strength shape"))
    else:
        row.update(modifier=_modifier(item))
        if kind == "GEOMETRY_NODES":
            row.update(group=_ref(item.node_group), bake_entries=len(item.bakes))
        elif kind == "COLLISION" and obj.collision:
            row.update(_values(obj.collision, "use thickness_outer thickness_inner"))
    return row


def physics(*, object_uid=None, offset=0, limit=20):
    """当前场景重力、刚体世界、本机构建及逐对象物理系统。按系统分页。世界配置始终单列。"""
    return _query(_systems, _system, object_uid, offset, limit, _header)


def _cloth_rows(scene, objects, uid):
    for obj in checked(objects):
        for mod in checked(obj.modifiers):
            if mod.type == "CLOTH":
                yield obj, mod


def _cloth(obj, mod):
    settings, collisions = mod.settings, mod.collision_settings
    name = settings.vertex_group_mass
    group = obj.vertex_groups.get(name) if name else None
    count = None
    if group and obj.type == "MESH" and obj.mode != "EDIT":
        count = sum(any(g.group == group.index and g.weight > 0 for g in v.groups)
                    for v in checked(obj.data.vertices))
    return dict(object=_ref(obj), data=_ref(obj.data), modifier=_modifier(mod),
                pin=dict(group=name or None, found=group is not None, positive_vertices=count),
                settings=_values(settings, "quality time_scale mass air_damping pin_stiffness tension_stiffness "
                                 "compression_stiffness shear_stiffness bending_stiffness use_pressure"),
                collision=dict(_values(collisions, "use_collision use_self_collision distance_min "
                                       "self_distance_min collision_quality"), collection=_ref(collisions.collection)))


def cloth(*, object_uid=None, offset=0, limit=20):
    """按布料修改器检查质量、刚度、时间倍率、碰撞及原网格正权重固定点。编辑模式不统计固定点。"""
    return _query(_cloth_rows, _cloth, object_uid, offset, limit)


def _hair_rows(scene, objects, uid):
    for obj in checked(objects):
        if obj.type == "CURVES":
            yield obj, None
        for ps in checked(obj.particle_systems):
            yield obj, ps


def _hair(obj, ps):
    if ps is None:
        data = obj.data
        return dict(object=_ref(obj), kind="CURVES", data=_ref(data), users=data.users,
                    strands=len(data.curves), points=len(data.points), surface=_ref(data.surface),
                    surface_uv=data.surface_uv_map)
    settings = ps.settings
    row = dict(object=_ref(obj), system=ps.name, seed=ps.seed, settings=_ref(settings),
               kind="PARTICLE_"+settings.type if settings else "MISSING_SETTINGS")
    if settings:
        row.update(users=settings.users, **_values(settings, "count physics_type child_type"))
        if settings.type == "HAIR":
            row.update(dynamics=ps.use_hair_dynamics, **_values(settings, "hair_length hair_step"))
        else:
            row.update(_values(settings, "frame_start frame_end lifetime"))
    return row


def hair(*, object_uid=None, offset=0, limit=20):
    """区分原始 CURVES、粒子毛发和发射器。返回曲线与点数、附着表面或粒子配置和种子。"""
    return _query(_hair_rows, _hair, object_uid, offset, limit)


def _particles(obj, name, offset, limit):
    ps = obj.particle_systems.get(name)
    if not ps or not ps.settings:
        raise QueryError("NOT_FOUND", "求值对象上没有指定粒子系统")
    hair = ps.settings.type == "HAIR"

    def describe(i):
        particle = ps.particles[i]
        if not hair:
            return dict(index=i, state=particle.alive_state, location=list(particle.location))
        keys = particle.hair_keys
        return dict(index=i, keys=len(keys), root=list(keys[0].co) if keys else None,
                    tip=list(keys[-1].co) if keys else None)

    return dict(system=name, type=ps.settings.type, source="EXISTING_DEPSGRAPH",
                space="HAIR_KEY_CO" if hair else "PARTICLE_LOCATION",
                **_page(range(len(ps.particles)), offset, limit, describe))


def simulation_result(*, object_uid, particle_system=None, offset=0, limit=10):
    """已有依赖图的世界变换和网格或曲线点。指定粒子系统时改读原生粒子位置或发根与发梢 co。未刷新，不能单凭当前帧证明缓存有效。"""
    _arguments(object_uid, offset, limit)
    if particle_system is not None and (type(particle_system) is not str or not particle_system.strip()):
        _invalid("particle_system", "需要非空粒子系统名称")
    if object_uid is None:
        _invalid("object_uid", "需要对象 UID")

    def read():
        _, scene, layer = _host()
        obj = _target(scene, layer, None, object_uid, expected=None)
        if layer.objects.get(obj.name) != obj or obj.mode == "EDIT":
            raise QueryError("UNAVAILABLE_RESULT", "目标不在当前视图层或处于编辑模式")
        deps = layer.depsgraph
        item = obj.evaluated_get(deps) if deps else None
        if not item or not item.is_evaluated or item.original != obj:
            raise QueryError("UNAVAILABLE_RESULT", "没有独立求值结果")
        if particle_system is not None:
            return dict(_context(scene), object=_ref(obj), **_particles(item, particle_system, offset, limit))
        matrix = item.matrix_world
        points = item.data.vertices if item.type == "MESH" else item.data.points if item.type == "CURVES" else ()
        total = len(points)

        def sample(i):
            p = points[i]
            co = p.co if item.type == "MESH" else p.position
            return dict(index=i, world=list(matrix @ co))

        return dict(_context(scene), object=_ref(obj), source="EXISTING_DEPSGRAPH", space="WORLD",
                    type=item.type, location=list(matrix.translation), matrix=[list(r) for r in matrix],
                    **_page(range(total), offset, limit, sample))
    return read
