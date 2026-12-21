"""姿势编辑保护范围和求值证据。对比全量数据，只返回有限的蒙皮样本。"""

from math import isfinite
import os

from ._core import QueryError, checked
from ._data_edit import context_id, identity, owners
from ._deform_edit import _unsupported
from ._mesh_data import snapshot
from ._plans import _geometry_id, _identity, digest
from ._pose import POSE_SPACES, _row
from ._pose_dependencies import inspect_dependencies
from ._pose_values import propose
from ._queries import _uid
from ._rig import evaluated_armature, matrix, pose_bone, resolve_armature, rig_info
from ._sculpt_state import owner_state


def _bindings(bpy, layer, obj, reasons):
    skins = []
    for item in checked(bpy.data.objects):
        if item.parent == obj and item.parent_type == "BONE":
            reasons.append("BONE_PARENT")
        mod = None
        for candidate in checked(item.modifiers):
            if candidate.type == "ARMATURE" and candidate.object == obj:
                mod = candidate
            elif any(getattr(candidate, prop, None) == obj for prop in
                     ("object", "object_from", "object_to", "target")):
                # Hook、UV Warp 等也会读取骨骼，无法用线性蒙皮的对照验证。
                reasons.append("EXTERNAL_MODIFIER")
        if mod is None:
            continue
        if item.type != "MESH" or not item.data:
            reasons.append("UNSUPPORTED_BINDING")
            continue
        skins.append(item)
        if not item.visible_get(view_layer=layer):
            reasons.append("SKIN_NOT_VISIBLE")
        reasons.extend(owner_state(bpy, item.data, 1)["blockers"])
        reasons.extend(_unsupported(item, mod, layer, allow_pose=True))
        if item.constraints or any(x and x.animation_data for x in (item, item.data, item.data.shape_keys)):
            reasons.append("SKIN_DEPENDENCY")
    return sorted(skins, key=lambda skin: skin.session_uid)


def _rig_state(obj, target, rotation_property):
    """仅将目标的三个当前通道单列。非活动旋转表示和相邻骨也须保持原样。"""
    state = []
    for p in checked(obj.pose.bones):
        b = p.bone
        flags = _row(0, p, None, None, ("locks", "selected", "hidden"), None, None, 0)
        values = {prop: list(getattr(p, prop)) for prop in
                  ("location", "rotation_euler", "rotation_axis_angle", "rotation_quaternion", "scale")}
        if p == target:
            for key in ("location", "scale", rotation_property):
                del values[key]
        state.append((p.name, p.as_pointer(), b.as_pointer(), p.rotation_mode, flags, values,
                      b.parent.name if b.parent else None, matrix(b.matrix_local), list(b.tail_local),
                      b.use_connect, b.use_deform, b.use_inherit_rotation, b.use_local_location,
                      b.inherit_scale, b.bbone_segments))
    return digest(state)


def _skin_state(bpy, scene, layer, skin):
    data = skin.data
    return (context_id(bpy, scene, layer, skin), _uid(skin.parent), identity(data), data.users,
            owners(bpy, data), snapshot(data).signature())


def rig_scope(bpy, scene, layer, obj, spec, reasons):
    """骨架和所有绑定对象的共同写入边界。"""
    limit = spec["limit"]
    if any(x.library or x.override_library or not x.is_editable for x in (obj, obj.data)):
        reasons.append("READ_ONLY")
    if obj.data.pose_position != "POSE":
        reasons.append("ARMATURE_STATE")
    if not obj.visible_get(view_layer=layer):
        reasons.append("ARMATURE_NOT_VISIBLE")
    skins = _bindings(bpy, layer, obj, reasons)
    plan = dict(rig_info(bpy, scene, obj, limit), target=obj.name, bone=spec["bone"], action=spec["action"],
                args=spec, blockers=list(dict.fromkeys(reasons)),
                ready=False, status="BLOCKED", skin_total=len(skins),
                skin_uids=[s.session_uid for s in skins[:limit]], skins_truncated=len(skins) > limit)
    return plan, (bpy, layer, obj, skins)


def rig_context(scene, state, *extra):
    bpy, layer, obj, skins = state
    return digest((os.getpid(), bpy.data.filepath, _identity(scene), layer.name, layer.as_pointer(),
                   scene.frame_current, scene.frame_subframe, bpy.context.mode, obj.mode,
                   _identity(obj), _identity(obj.data), obj.data.users, owners(bpy, obj.data),
                   _uid(obj.parent), matrix(obj.matrix_world), extra,
                   [_skin_state(bpy, scene, layer, s) for s in checked(skins)]))


def capture(spec):
    """重定位原始目标。即使阻止写入，也保留通道、冲突分量和依赖总数。"""
    bpy, scene, layer, obj = resolve_armature(None, spec["uid"])
    p = pose_bone(obj, spec["bone"])
    details, reasons, _ = propose(spec, p)
    deps = inspect_dependencies(bpy, obj, spec["bone"], spec["limit"])
    reasons.extend(deps["blockers"])
    plan, state = rig_scope(bpy, scene, layer, obj, spec, reasons)
    plan.update(details, dependencies=deps)
    guard = None
    if not reasons:
        guard = rig_context(scene, state, deps["dependency_id"], details["read_only"],
                            _rig_state(obj, p, details["rotation_property"]))
    return plan, guard, state


def _skin(skin, graph, limit):
    evaluated = skin.evaluated_get(graph)
    if (not evaluated.is_evaluated or evaluated.original != skin or evaluated.type != "MESH"
            or not evaluated.data or len(evaluated.data.vertices) != len(skin.data.vertices)):
        raise QueryError("EVALUATION_MISMATCH", "无法核准蒙皮求值对象或点数", uid=skin.session_uid)
    mesh = evaluated.data
    world = evaluated.matrix_world
    samples = []
    for v in checked(mesh.vertices):
        position = list(world @ v.co)
        if not all(map(isfinite, position)):
            raise QueryError("EVALUATION_MISMATCH", "蒙皮顶点世界坐标不是有限数",
                             uid=skin.session_uid, vertex=v.index)
        if len(samples) < limit:
            samples.append(dict(vertex=v.index, world=position))
    return dict(uid=skin.session_uid, data_uid=skin.data.session_uid, vertices=len(mesh.vertices),
                geometry_id=_geometry_id(mesh), matrix_world=matrix(world), world_samples=samples,
                samples_truncated=len(mesh.vertices) > limit)


def measure(spec, state):
    bpy, layer, obj, skins = state
    evaluated = evaluated_armature(bpy, layer, obj)
    p, final = pose_bone(obj, spec["bone"]), pose_bone(evaluated, spec["bone"])
    limit = spec["limit"]
    spaces = {space: _row(0, p, final, evaluated, ("head", "tail", "matrix"), space, None, limit)
              for space in POSE_SPACES}
    channels = _row(0, final, None, None, ("location", "rotation", "scale"), None, None, limit)
    poses = [(b.name, matrix(b.matrix)) for b in checked(evaluated.pose.bones)]
    graph = bpy.context.evaluated_depsgraph_get()
    rows, ids = [], []
    for skin in checked(skins):
        row = _skin(skin, graph, limit if len(rows) < limit else 0)
        ids.append((row["uid"], row["geometry_id"], row["matrix_world"]))
        if len(rows) < limit:
            rows.append(row)
    return dict(spaces=spaces, channels=channels, pose_id=digest(poses), geometry_id=digest(ids),
                skin_total=len(ids), skins=rows, skins_truncated=len(rows) < len(ids))
