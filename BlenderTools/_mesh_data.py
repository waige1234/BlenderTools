"""原始 Mesh 的值快照和焊接后逐域核对。只在一次调用内持有元素数据。"""

from dataclasses import dataclass
from math import isfinite

from ._core import QueryError, checked
from ._plans import digest
from ._queries import _uid


# 结构由顶点、边、面的连接关系描述，材质、缝和面平滑另按宿主语义读取。
_STRUCTURE = {"position": ("POINT", "FLOAT_VECTOR"), ".edge_verts": ("EDGE", "INT32_2D"),
              ".corner_vert": ("CORNER", "INT"), ".corner_edge": ("CORNER", "INT"),
              "material_index": ("FACE", "INT"), "uv_seam": ("EDGE", "BOOLEAN"),
              "sharp_face": ("FACE", "BOOLEAN")}
_UV_SELECTION = {".uv_select_vert": "CORNER", ".uv_select_edge": "CORNER", ".uv_select_face": "FACE"}
_VALUES = {"FLOAT", "INT", "BOOLEAN", "INT8", "INT16_2D", "INT32_2D", "STRING"}
_VECTORS = {"FLOAT_VECTOR", "FLOAT2"}
_SETTINGS = ("use_mirror_topology", "use_mirror_vertex_groups", "use_mirror_x", "use_mirror_y",
             "use_mirror_z", "use_paint_bone_selection", "use_paint_mask", "use_paint_mask_vertex",
             "use_auto_texspace", "remesh_mode", "remesh_voxel_adaptivity", "remesh_voxel_size",
             "use_remesh_fix_poles", "use_remesh_preserve_attributes", "use_remesh_preserve_volume")


def _value(v):
    if isinstance(v, float) and not isfinite(v):
        raise QueryError("INVALID_RESULT", "属性或坐标包含非有限数值")
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, bytes):
        return v.hex()
    if hasattr(v, "session_uid"):
        return ("ID", v.session_uid)
    if hasattr(v, "items"):
        return {k: _value(x) for k, x in checked(v.items())}
    return tuple(_value(x) for x in checked(v))


def _read_layer(layer):
    kind = layer.data_type
    if kind in _VALUES:
        key = "value"
    elif kind in _VECTORS:
        key = "vector"
    elif kind in ("FLOAT_COLOR", "BYTE_COLOR"):
        key = "color"
    else:
        return None
    return tuple(_value(getattr(v, key)) for v in checked(layer.data))


def _key_data(mesh):
    keys = mesh.shape_keys
    if keys is None:
        return (), ()
    info, positions = [], []
    for k in checked(keys.key_blocks):
        if len(k.data) != len(mesh.vertices):
            raise QueryError("INVALID_GEOMETRY", "形态键与网格顶点数量不一致")
        info.append((k.name, k.relative_key.name if k.relative_key else None,
                     k.value, k.slider_min, k.slider_max, k.mute, k.lock_shape, k.vertex_group,
                     k.interpolation, k.frame))
        positions.append(tuple(_value(v.co) for v in checked(k.data)))
    return (keys.use_relative, keys.eval_time, info, _properties(keys)), tuple(positions)


def _properties(block):
    return {name: _value(value) for name, value in checked(block.items())}


@dataclass
class MeshData:
    points: list
    edges: list
    faces: list
    weights: list
    keys: tuple
    edge_flags: list
    face_flags: list
    layers: dict
    meta: dict
    unsupported: list

    def signature(self):
        """原顺序签名供恢复检查。单独的拓扑等价比较不能鉴别写后外部改动。"""
        return digest(vars(self))

    def counts(self):
        return {"vertices": len(self.points), "edges": len(self.edges), "polygons": len(self.faces),
                "loops": sum(len(f) for f in checked(self.faces)), "uv_layers": len(self.meta["uv"]),
                "slots": len(self.meta["materials"]), "shape_keys": len(self.keys),
                "weighted_vertices": sum(bool(w) for w in checked(self.weights)),
                "marked_seams": sum(self.edge_flags)}

    def conflicts(self, mapping):
        """顶点和边合并时不得静默覆盖属性。面及面角仍分别保留。"""
        issues = {}
        def note(reason, index):
            issues.setdefault(reason, []).append(index)

        point_layers = [v for d, _, v in self.layers.values() if d == "POINT"]
        edge_layers = [v for d, _, v in self.layers.values() if d == "EDGE"]
        for source, target in checked(mapping.items()):
            if self.weights[source] != self.weights[target]:
                note("weight_vertices", source)
            if any(coords[source] != coords[target] for coords in self.keys):
                note("shape_vertices", source)
            if any(values[source] != values[target] for values in point_layers):
                note("attribute_vertices", source)

        seen = {}
        for i, (a, b) in enumerate(checked(self.edges)):
            key = tuple(sorted((mapping.get(a, a), mapping.get(b, b))))
            previous = seen.setdefault(key, i)
            if previous == i:
                continue
            if self.edge_flags[previous] != self.edge_flags[i]:
                note("seam_edges", i)
            if any(v[previous] != v[i] for v in edge_layers):
                note("attribute_edges", i)
        return issues

    def projected(self, mapping, order, names):
        """以输出点序和原始面绕序归一化。允许循环换起点，不允许反转面或串换面角。"""
        slots = {v: i for i, v in enumerate(checked(order))}
        def index(v):
            return slots[mapping.get(v, v)]

        columns = {domain: [] for domain in ("POINT", "EDGE", "FACE", "CORNER")}
        for name in names:
            domain, _, values = self.layers[name]
            columns[domain].append(values)

        def row(domain, i):
            return tuple(col[i] for col in columns[domain])

        points = [(self.points[i], self.weights[i], tuple(coords[i] for coords in self.keys),
                   row("POINT", i)) for i in checked(order)]
        edges = {}
        for i, (a, b) in enumerate(checked(self.edges)):
            pair = tuple(sorted((index(a), index(b))))
            edges[pair] = self.edge_flags[i], row("EDGE", i)
        faces, start = [], 0
        for i, face in enumerate(checked(self.faces)):
            corners = tuple((index(v), row("CORNER", start + j)) for j, v in enumerate(checked(face)))
            pivot = min(range(len(corners)), key=lambda j: corners[j][0])
            faces.append((corners[pivot:] + corners[:pivot], self.face_flags[i], row("FACE", i)))
            start += len(face)
        return points, edges, sorted(faces)

    def verify(self, result, mapping, order):
        """核准完整映射后才允许将副本赋给对象。"""
        expected = set(range(len(self.points))) - mapping.keys()
        if (len(order) != len(expected) or set(order) != expected or len(result.points) != len(order)
                or self.meta != result.meta or result.unsupported):
            raise QueryError("ATTRIBUTE_MISMATCH", "保留点或网格、材质、UV 层、形态键元数据不符")
        extra = set(result.layers) - self.layers.keys()
        # 5.1 BMesh 写回时可生成全假的 UV 选择通道，不影响原面角的数据。
        if (any(n not in _UV_SELECTION or result.layers[n][:2] != (_UV_SELECTION[n], "BOOLEAN")
                or any(result.layers[n][2]) for n in extra)
                or any(n not in result.layers or col[:2] != result.layers[n][:2]
                       for n, col in self.layers.items())):
            raise QueryError("ATTRIBUTE_MISMATCH", "副本的属性层、类型或域发生变化")
        names = sorted(self.layers)
        wanted = self.projected(mapping, order, names)
        actual = result.projected({}, range(len(order)), names)
        if len(wanted[1]) != len(result.edges) or actual != wanted:
            raise QueryError("ATTRIBUTE_MISMATCH", "副本的点、边、面、面角或关联属性与预期不符")


def snapshot(mesh):
    layers, unsupported = {}, []
    for attr in checked(mesh.attributes):
        if _STRUCTURE.get(attr.name) == (attr.domain, attr.data_type):
            continue
        values = _read_layer(attr)
        if values is None or attr.domain not in ("POINT", "EDGE", "FACE", "CORNER"):
            unsupported.append(attr.name)
        else:
            layers[attr.name] = (attr.domain, attr.data_type, values)
    info, keys = _key_data(mesh)
    data = MeshData(
        [_value(v.co) for v in checked(mesh.vertices)],
        [tuple(e.vertices) for e in checked(mesh.edges)],
        [tuple(f.vertices) for f in checked(mesh.polygons)],
        [tuple(sorted((g.group, g.weight) for g in v.groups)) for v in checked(mesh.vertices)],
        keys, [e.use_seam for e in checked(mesh.edges)],
        [(f.material_index, f.use_smooth) for f in checked(mesh.polygons)], layers,
        {"materials": [_uid(m) for m in mesh.materials], "keys": info,
         "uv": [(u.name, u.active, u.active_render, u.active_clone) for u in mesh.uv_layers],
         "stencil": mesh.uv_layer_stencil_index, "properties": _properties(mesh),
         "active": mesh.attributes.active.name if mesh.attributes.active else None,
         "color": (mesh.color_attributes.active_color_name, mesh.color_attributes.default_color_name),
         "custom_normals": mesh.has_custom_normals, "skin": len(mesh.skin_vertices),
         "settings": tuple(getattr(mesh, name) for name in _SETTINGS),
         "texture": (_uid(mesh.texture_mesh), None if mesh.use_auto_texspace else
                     (tuple(mesh.texspace_location), tuple(mesh.texspace_size))),
         "animation": (mesh.animation_data is not None,
                       mesh.shape_keys is not None and mesh.shape_keys.animation_data is not None)},
        unsupported)
    sizes = data.counts()
    expected = {"POINT": sizes["vertices"], "EDGE": sizes["edges"],
                "FACE": sizes["polygons"], "CORNER": sizes["loops"]}
    if any(len(values) != expected[domain] for domain, _, values in layers.values()):
        raise QueryError("INVALID_GEOMETRY", "属性长度与网格元素数量不一致")
    return data
