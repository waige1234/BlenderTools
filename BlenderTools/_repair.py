"""单用户副本、焊接与 UV 预检。候选和完整属性快照只在当前调用中保留。"""

from dataclasses import dataclass
from itertools import islice
import os

from ._core import QueryError, checked
from ._geometry import MeshView
from ._mesh_data import snapshot
from ._plans import _bindings, _identity, _validate_uid, active, digest, measure, resolve, stack
from ._queries import _epsilon, _invalid, _uid
from ._uv_edit import parameters, transform
from ._weld import analyze


def context_id(bpy, scene, layer, obj):
    """对象换网格前后必须保持的状态，不含网格本身的身份。"""
    return digest((os.getpid(), bpy.data.filepath, _identity(scene), layer.as_pointer(), layer.name,
                   scene.frame_current, scene.frame_subframe, _identity(obj), stack(obj), active(obj),
                   _bindings(obj), [list(r) for r in obj.matrix_world],
                   [(slot.link, _uid(slot.material)) for slot in obj.material_slots],
                   obj.active_material_index, obj.active_shape_key_index, obj.show_only_shape_key,
                   obj.vertex_groups.active_index, [(g.name, g.lock_weight) for g in obj.vertex_groups],
                   sorted((child.session_uid, child.parent_type, tuple(child.parent_vertices))
                          for child in checked(bpy.data.objects)
                          if child.parent == obj and child.parent_type in {"VERTEX", "VERTEX_3"})))


def owners(bpy, mesh):
    return sorted(o.session_uid for o in checked(bpy.data.objects) if o.data == mesh)


def identity(mesh):
    keys = mesh.shape_keys
    return (_identity(mesh), mesh.use_fake_user, mesh.use_extra_user,
            (_identity(keys), keys.users, keys.use_fake_user, keys.use_extra_user,
             _uid(keys.user)) if keys else None)


def _blockers(bpy, obj, data, welding):
    mesh = obj.data
    reasons = []
    if mesh.library or mesh.override_library or not mesh.is_editable:
        reasons.append("LINKED_DATA")
    if data.unsupported:
        reasons.append("UNSUPPORTED_ATTRIBUTES")
    if any(data.meta["animation"]):
        reasons.append("ANIMATED_DATA")
    if data.meta["custom_normals"] or data.meta["skin"]:
        reasons.append("CUSTOM_NORMALS_OR_SKIN")
    if welding:
        # 这些依赖含显式顶点号或缓存，单独替换网格不能同步重建。
        if any(m.type in {"HOOK", "MULTIRES", "MESH_DEFORM", "SURFACE_DEFORM", "CLOTH",
                          "SOFT_BODY", "CORRECTIVE_SMOOTH", "PARTICLE_SYSTEM", "NODES"}
               for m in obj.modifiers):
            reasons.append("INDEX_DEPENDENCY")
        if any(o.parent == obj and o.parent_type in {"VERTEX", "VERTEX_3"}
               for o in checked(bpy.data.objects)):
            reasons.append("VERTEX_PARENT")
    return reasons


def _evidence(issues, limit):
    return {k: {"count": len(v), "indices": v[:limit], "truncated": len(v) > limit}
            for k, v in issues.items() if v}


@dataclass
class MeshPlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        bpy, scene, layer, obj, _ = resolve(spec)
        before = measure(bpy, layer, obj)
        # 求值可能推进回调，重新按身份定位原始数据。
        bpy, scene, layer, obj, _ = resolve(spec)
        mesh = obj.data
        data = snapshot(mesh)
        owner_ids = owners(bpy, mesh)
        welding = spec["action"] == "WELD"
        editing_uv = spec["action"] == "UV_TRANSFORM"
        blockers = _blockers(bpy, obj, data, welding)
        mapping, issues = {}, {}
        if welding:
            mapping, issues = analyze(data.points, data.edges, data.faces, spec["epsilon"])
            issues.update(data.conflicts(mapping))
            candidates = len(mapping) + len(issues.get("ambiguous_vertices", ()))
            no_change = not candidates
        elif editing_uv:
            view = MeshView(obj, mesh, "ORIGINAL")
            selected = view.uv_layer(spec["layer"])
            geo = view.snapshot(topology=False, layer=selected, pins=True)
            details, issues, mapping = transform(geo, spec)
            no_change = not mapping and not issues
        else:
            no_change = len(owner_ids) <= 1
        status = "NO_CHANGE" if no_change else "BLOCKED" if issues or blockers else "READY"
        limit = spec.get("limit", 10)
        record = {"kind": "mesh", "spec": spec, "before": before, "context": context_id(bpy, scene, layer, obj),
                  "source": identity(mesh), "source_id": data.signature(), "owners": owner_ids,
                  "users": mesh.users}
        plan = {"uid": obj.session_uid, "target": obj.name, "data_uid": mesh.session_uid,
                "source": "ORIGINAL", "scope": "ALL", "index_basis": "MESH",
                "frame": scene.frame_current, "subframe": scene.frame_subframe,
                "units": scene.unit_settings.system, "scale": scene.unit_settings.scale_length,
                "action": spec["action"], "args": spec, "ready": status == "READY",
                "status": status, "blockers": blockers, "conflicts": _evidence(issues, limit),
                "users": mesh.users, "owner_total": len(owner_ids), "owner_uids": owner_ids[:limit],
                "owners_truncated": len(owner_ids) > limit, "shared": len(owner_ids) > 1,
                "original": data.counts(), "before": before, "vertex_groups": len(obj.vertex_groups),
                "unsupported": data.unsupported[:limit], "unsupported_total": len(data.unsupported),
                "guard": digest(record)}
        if welding:
            plan.update(epsilon=spec["epsilon"], candidate_count=candidates,
                        remove_count=len(mapping) if plan["ready"] else 0,
                        pairs=[[s, t] for s, t in islice(mapping.items(), limit)],
                        pairs_truncated=len(mapping) > limit)
            if plan["ready"]:
                unique = {tuple(sorted((mapping.get(a, a), mapping.get(b, b))))
                          for a, b in checked(data.edges)}
                plan["expected"] = {"vertices": len(data.points) - len(mapping), "edges": len(unique),
                                    "polygons": len(data.faces), "loops": plan["original"]["loops"]}
        elif editing_uv:
            plan.update(details, scope="ISLANDS", epsilon=spec["epsilon"])
        return plan, record, data, mapping


def plan_single_user(*, uid):
    """只读预检。检查共享网格，准备仅将目标切换到独立 Mesh 和 Key，材质继续共用。

    已是唯一对象使用者时返回 NO_CHANGE。ready=True 后才可传入 model。
    """
    _validate_uid("uid", uid)
    return MeshPlan(dict(action="SINGLE_USER", uid=uid))


def plan_weld(*, uid, epsilon=1e-6, limit=10):
    """只读预检原始网格的重复点。局部 BU 欧氏距离不大于 epsilon，保留最低序号。

    检查整网格，报告源点到保留点的 pairs 和冲突。权重、形态坐标、点属性和合并边
    必须相容。任何冲突都阻止整次焊接。ready=True 时 model 仅编辑独立副本。
    """
    _validate_uid("uid", uid)
    epsilon = _epsilon(epsilon)
    if type(limit) is not int or not 1 <= limit <= 100:
        _invalid("limit", "limit 须为 1 到 100 的整数")
    return MeshPlan(dict(action="WELD", uid=uid, epsilon=epsilon, limit=limit))


def plan_uv_transform(*, uid, layer, islands, translate=(0, 0), scale=(1, 1), rotation=0,
                      pivot=(0, 0), epsilon=1e-6, limit=10):
    """只读预检指定原始层的整岛变换。islands 用同层、同 epsilon 的 uv_islands 返回的 id。

    围绕 pivot 先按 U/V 正缩放，再逆时针旋转 rotation 度，最后平移 translate。
    面角移动以单精度结果为准。固定点移动、断边变化、退化、选中多面共边或选中面
    块覆盖不明会阻止整批。不检测岛间重叠。
    仅 ready=True 可传完整 data 给 model，写入独立副本。limit 只限制证据。
    """
    _validate_uid("uid", uid)
    args = parameters(layer, islands, translate, scale, rotation, pivot, epsilon, limit)
    return MeshPlan(dict(action="UV_TRANSFORM", uid=uid, **args))


MESH_PLANNERS = {"plan_single_user": plan_single_user, "plan_weld": plan_weld,
                 "plan_uv_transform": plan_uv_transform}
