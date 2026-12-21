"""传统曲线的值快照与求值网格。控制点、渲染时分辨率和当前求值采样分开记录。"""

from math import dist, fsum

from ._core import QueryError, checked
from ._geometry import MeshView
from ._mesh_data import _properties
from ._plans import _geometry_id, digest
from ._queries import _uid


_CURVE = (
    "dimensions", "resolution_u", "resolution_v", "render_resolution_u", "render_resolution_v",
    "bevel_depth", "bevel_mode", "bevel_resolution", "bevel_factor_start", "bevel_factor_end",
    "bevel_factor_mapping_start", "bevel_factor_mapping_end", "offset", "extrude", "use_fill_caps",
    "fill_mode", "fill_rule", "fill_solver", "use_auto_texspace", "use_deform_bounds",
    "path_duration", "eval_time", "use_path", "use_path_clamp", "use_path_follow", "use_stretch",
    "twist_mode", "twist_smooth", "use_radius", "taper_radius_mode", "use_map_taper",
)
_SPLINE = (
    "type", "hide", "material_index", "use_smooth", "order_u", "order_v",
    "use_cyclic_v", "resolution_u", "resolution_v", "radius_interpolation", "tilt_interpolation",
    "use_bezier_u", "use_bezier_v", "use_endpoint_u", "use_endpoint_v",
)
_POINT = ("hide", "radius", "tilt", "weight_softbody")
_BEZIER = ("handle_left_type", "handle_right_type", "select_left_handle", "select_right_handle",
           "select_control_point")


def _values(item, keys):
    return {key: getattr(item, key) for key in keys}


def _spline(spline):
    rows = []
    bezier = spline.type == "BEZIER"
    for point in checked(spline.bezier_points if bezier else spline.points):
        values = _values(point, _POINT)
        values["co"] = list(point.co)
        if bezier:
            values.update(_values(point, _BEZIER), handle_left=list(point.handle_left),
                          handle_right=list(point.handle_right))
        else:
            values["select"] = point.select
        rows.append(values)
    return {**_values(spline, _SPLINE), "cyclic": spline.use_cyclic_u, "points": rows}


def snapshot(data):
    """保留未用的端部手柄和其他样条的值，防止只靠求值结果判断能否恢复。"""
    active = data.splines.active
    return {"settings": _values(data, _CURVE), "properties": _properties(data),
            "active_spline": next((i for i, s in enumerate(checked(data.splines)) if s == active), None),
            "splines": [_spline(s) for s in checked(data.splines)],
            "materials": [_uid(m) for m in checked(data.materials)],
            "keys": _uid(data.shape_keys), "animation": data.animation_data is not None,
            "bevel": _uid(data.bevel_object), "taper": _uid(data.taper_object),
            "custom_profile": data.bevel_profile is not None,
            "asset": data.asset_data is not None,
            "texture": None if data.use_auto_texspace else
            (tuple(data.texspace_location), tuple(data.texspace_size))}


def signature(data):
    return digest(snapshot(data))


def measure(bpy, layer, obj):
    """length 只表示线网格的采样边长和。面网格不把轮廓与横截面边当作路径长度。"""
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "当前视图层不含目标，无法核实求值")
    graph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(graph)
    if not owner.is_evaluated or owner.original != obj:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准曲线的求值对象")
    mesh = owner.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
    if mesh is None:
        return dict(available=False, vertices=0, edges=0, polygons=0, loops=0, triangles=0,
                    bounds=None, world_bounds=None, length=None, world_length=None, geometry_id=None)
    try:
        view = MeshView(owner, mesh, "EVALUATED")
        counts = view.counts(("loops", "triangles", "bounds", "world_bounds"))
        result = {k: counts[k] for k in ("vertices", "edges", "polygons", "loops", "triangles",
                                         "bounds", "world_bounds")}
        result.update(available=True, geometry_id=_geometry_id(mesh), length=None, world_length=None)
        if not mesh.polygons:
            def lengths(matrix):
                for edge in checked(mesh.edges):
                    a, b = (mesh.vertices[i].co for i in edge.vertices)
                    yield dist(a, b) if matrix is None else dist(matrix @ a, matrix @ b)
            result.update(length=fsum(lengths(None)), world_length=fsum(lengths(owner.matrix_world)))
        return result
    finally:
        owner.to_mesh_clear()
