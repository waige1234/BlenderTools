"""后台几何投射。检查时借用求值网格，执行时按内容核对新建的静态网格。"""

from array import array
from hashlib import sha256

from . import _bake_copy as copies, _bake_state as state
from ._core import checked
from ._delivery_check import _extra
from ._geometry import MeshView, mesh_view
from ._plans import digest, stack, static_stack_blockers
from ._queries import _host, _uid
from ._render import _render_members
from ._uv import inspect_uv
from ._uv_overlap import _report as overlaps


def normals(mesh):
    values = array("f", [0.0]) * (len(mesh.corner_normals) * 3)
    if values:
        mesh.corner_normals.foreach_get("vector", values)
    return sha256(values).hexdigest()


def _content(mesh):
    # 求值临时网格与落地网格的身份不同。比较坐标、拓扑、面槽、各层 UV 和面角法线。
    return digest((state._mesh_content(mesh), normals(mesh)))


def _input(obj):
    # 即使某个配置或权重当前对输出无贡献，也不能复用更改前的计划。
    groups = [(g.name, g.index, g.lock_weight) for g in checked(obj.vertex_groups)]
    weights = []
    if groups:
        weights = [[(g.group, g.weight) for g in v.groups] for v in checked(obj.data.vertices)]
    attributes = []
    for attr in checked(obj.data.attributes):
        kind = attr.data_type
        if attr.name.startswith(".select") or kind not in ("FLOAT", "INT", "BOOLEAN", "INT8"):
            continue
        values = array({"FLOAT": "f", "INT": "i"}.get(kind, "b"), [0]) * len(attr.data)
        if values:
            attr.data.foreach_get("value", values)
        attributes.append((attr.name, attr.domain, kind, sha256(values).hexdigest()))
    return digest((stack(obj), groups, weights, attributes))


def _risks(scene, layer, objects):
    issues = set()
    if scene.render.use_simplify:
        issues.add("SIMPLIFY_ENABLED")
    rendered = _render_members(layer, "MESH")
    for obj in checked(objects):
        if obj.instance_type != "NONE" or obj.is_instancer:
            issues.add("PROJECTION_INSTANCES")
        if _uid(obj) not in rendered or obj.hide_render or not obj.visible_get(view_layer=layer):
            issues.add("PROJECTION_VISIBILITY")
        issues.update(static_stack_blockers(obj, require_render_match=True))
    return sorted(issues)


def check_inputs(scene, args, blockers):
    _, _, layer = _host()
    ids = {args["object_uid"], *args["source_uids"]}
    objects = [obj for obj in checked(scene.objects) if _uid(obj) in ids and obj.type == "MESH"]
    blockers.update(_risks(scene, layer, objects))


def _slots(obj, view):
    expected = [(s.link, _uid(s.material)) for s in checked(obj.material_slots)]
    actual = [(s.link, _uid(s.material.original) if s.material else None)
              for s in checked(view.owner.material_slots)]
    state._require(expected == actual and len(expected) == view.slots, "EVALUATED_MATERIAL_MISMATCH")
    counts = [0] * len(expected)
    for face in checked(view.data.polygons):
        state._require(0 <= face.material_index < len(counts), "EVALUATED_MATERIAL_MISMATCH")
        counts[face.material_index] += 1
    state._require(all(counts), "EVALUATED_UNUSED_SLOT")
    return counts


def _uv(view, name, report):
    layer = view.data.uv_layers.get(name)
    state._require(layer is not None and len(layer.uv) == len(view.data.loops), "EVALUATED_UV_MISSING")
    geo = view.snapshot(topology=False, layer=layer)
    groups = {}
    data = inspect_uv(geo, 1e-6, 5, groups=groups)
    for key, code in (("nonfinite_loops", "EVALUATED_NONFINITE_UV"),
                      ("zero_area_faces", "EVALUATED_DEGENERATE_UV"),
                      ("outside_loops", "EVALUATED_OUTSIDE_UV")):
        state._require(not data[key]["count"], code)
    if data["mirrored_faces"]["count"]:
        report["warnings"] = sorted(set(report["warnings"]) | {"EVALUATED_MIRRORED_UV"})
    result = overlaps(geo, 1e-6, set(), 0, 5, groups=groups)
    report["uv_overlap_checked"] = result["complete"]
    report["projection"]["uv_overlap"] = result
    state._require(result["complete"], "EVALUATED_UV_INCOMPLETE")
    state._require(result["total"] == 0, "EVALUATED_UV_OVERLAP")


def inspect(bpy, scene, layer, objects, uv, report):
    risks = _risks(scene, layer, objects)
    if risks:
        state._require(False, risks[0])
    state._require(bpy.context.evaluated_depsgraph_get().mode == "VIEWPORT", "PROJECTION_GRAPH")
    guard = []
    for index, obj in enumerate(checked(objects)):
        with mesh_view(bpy, layer, obj, "EVALUATED") as view:
            state._require(not _extra(view), "PROJECTION_EXTRA_COMPONENTS")
            state._require(view.data.polygons, "EVALUATED_NO_FACES")
            state._require(obj.matrix_world == view.owner.matrix_world, "EVALUATED_TRANSFORM_MISMATCH")
            slots = _slots(obj, view) if index == 0 else None
            key = _content(view.data)
            guard.append((_input(obj), key, slots))
            if report is not None:
                if index == 0:
                    _uv(view, uv, report)
                original = MeshView(obj, obj.data, "ORIGINAL")
                report["projection"]["evaluated"].append(dict(
                    uid=_uid(obj), original=original.counts({"triangles"}),
                    evaluated=view.counts({"triangles"}), content=key, slot_faces=slots,
                    uv=uv if index == 0 else None, modifiers=[m.type for m in obj.modifiers]))
    return guard


def freeze(record, bpy, obj, expected):
    graph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(graph)
    state._require(owner.is_evaluated and owner.original == obj and _uid(obj) == expected["uid"],
                   "EVALUATION_UNAVAILABLE")
    mesh = copies._own(record, "meshes", bpy.data.meshes.new_from_object(
        owner, preserve_all_data_layers=True, depsgraph=graph))
    state._require(_content(mesh) == expected["content"]
                   and len(mesh.materials) == expected["evaluated"]["slots"], "PROJECTION_COPY_MISMATCH")
    return mesh
