"""宿主网格读取边界。仅在单次查询中持有 RNA，数值检查只使用快照。"""

from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite

from ._core import QueryError, checked


SOURCES = ("ORIGINAL", "EDIT", "EVALUATED")


@dataclass
class Geometry:
    vertices: list
    edges: list
    faces: list
    face_edges: list
    normals: list
    materials: list
    slots: int
    seams: list
    uv: list | None
    pins: list | None = None


@dataclass
class MeshView:
    owner: object
    data: object
    source: str

    @property
    def edit(self):
        return self.source == "EDIT"

    @property
    def layers(self):
        return self.data.loops.layers.uv if self.edit else self.data.uv_layers

    @property
    def slots(self):
        if self.source == "EVALUATED":
            return len(self.data.materials)
        return len(self.owner.material_slots)

    def counts(self, keys):
        mesh = self.data
        faces = mesh.faces if self.edit else mesh.polygons
        values = {
            "vertices": len(mesh.verts if self.edit else mesh.vertices), "edges": len(mesh.edges),
            "polygons": len(faces), "uv_layers": len(self.layers), "slots": self.slots,
        }
        if "loops" in keys:
            values["loops"] = (sum(len(f.loops) for f in checked(faces)) if self.edit
                               else len(mesh.loops))
        if "triangles" in keys:
            values["triangles"] = len(mesh.calc_loop_triangles() if self.edit else mesh.loop_triangles)
        if "bounds" in keys or "world_bounds" in keys:
            values.update(self._bounds(keys))
        return values

    def _bounds(self, keys):
        vertices = self.data.verts if self.edit else self.data.vertices
        matrix = self.owner.matrix_world if "world_bounds" in keys else None
        result = {k: None for k in ("bounds", "world_bounds") if k in keys}
        for i, v in enumerate(checked(vertices)):
            point = v.co
            for key, box in result.items():
                xyz = tuple(point if key == "bounds" else matrix @ point)
                if not all(isfinite(x) for x in xyz):
                    raise QueryError("INVALID_RESULT", "包围盒含非有限坐标", vertex=i, space=key)
                if box is None:
                    result[key] = {"min": list(xyz), "max": list(xyz)}
                else:
                    for axis, x in enumerate(xyz):
                        box["min"][axis] = min(box["min"][axis], x)
                        box["max"][axis] = max(box["max"][axis], x)
        return result

    def uv_layer(self, name):
        layers = self.layers
        if name is None:
            return layers.active
        layer = layers.get(name)
        if layer is None:
            raise QueryError("UV_LAYER_NOT_FOUND", "目标几何没有指定的 UV 层", uv_layers=len(layers))
        return layer

    def seams(self):
        for edge in checked(self.data.edges):
            yield edge.seam if self.edit else edge.use_seam

    def snapshot(self, *, topology, layer=None, pins=False):
        """序号按当前遍历顺序生成，避免依赖或修改编辑态元素的 index。"""
        mesh = self.data
        if self.edit:
            vertex_id = {v: i for i, v in enumerate(checked(mesh.verts))}
            edge_id = {e: i for i, e in enumerate(checked(mesh.edges))}
            verts = vertex_id
            edges = [tuple(vertex_id[v] for v in e.verts) for e in checked(edge_id)]
            faces = mesh.faces
        else:
            verts = mesh.vertices
            edges = [tuple(e.vertices) for e in checked(mesh.edges)]
            faces = mesh.polygons

        points = [tuple(v.co) for v in checked(verts)] if topology else []
        geo = Geometry(points, edges, [], [], [], [], self.slots, [] if topology else list(self.seams()),
                       [] if layer is not None else None)
        uv_data = layer.uv if layer is not None and not self.edit else None
        if pins and layer is not None:
            if self.edit:
                geo.pins = []
            else:
                # 5.1 的 pin 在未创建固定属性时返回空集合。读取不能调用 pin_ensure。
                geo.pins = [p.value for p in checked(layer.pin)] or [False] * len(uv_data)
        for face in checked(faces):
            ids, indices = [], []
            if self.edit:
                for loop in checked(face.loops):
                    ids.append(vertex_id[loop.vert])
                    indices.append(edge_id[loop.edge])
                    if layer is not None:
                        geo.uv.append(tuple(loop[layer].uv))
                        if pins:
                            geo.pins.append(loop[layer].pin_uv)
            else:
                for i in checked(range(face.loop_start, face.loop_start + face.loop_total)):
                    loop = mesh.loops[i]
                    ids.append(loop.vertex_index)
                    indices.append(loop.edge_index)
                    if uv_data is not None:
                        geo.uv.append(tuple(uv_data[i].vector))
            geo.faces.append(tuple(ids))
            geo.face_edges.append(tuple(indices))
            if topology:
                geo.normals.append(tuple(face.normal))
                geo.materials.append(face.material_index)
        return geo


@contextmanager
def mesh_view(bpy, layer, obj, source):
    """只借用编辑网格。求值临时网格由创建它的对象负责释放。"""
    data = obj.data
    if obj.is_evaluated or data.is_evaluated:
        raise QueryError("EVALUATED", "须从原始对象定位网格")
    mode = bpy.context.mode
    if source == "EDIT":
        if mode != "EDIT_MESH" or obj.mode != "EDIT" or not data.is_editmode:
            raise QueryError("WRONG_MODE", "EDIT 需要正在编辑的目标网格",
                             context_mode=mode, object_mode=obj.mode)
        import bmesh

        bm = bmesh.from_edit_mesh(data)
        if not bm.is_valid or not bm.is_wrapped:
            raise QueryError("INVALID_RESULT", "无法核准宿主编辑网格")
        yield MeshView(obj, bm, source)
        return

    if mode != "OBJECT" or obj.mode != "OBJECT" or data.is_editmode:
        raise QueryError("WRONG_MODE", "原始和求值网格需要对象模式",
                         context_mode=mode, object_mode=obj.mode)
    if source == "ORIGINAL":
        yield MeshView(obj, data, source)
        return
    if source != "EVALUATED":
        raise QueryError("INVALID_ARGUMENT", "未知几何来源")
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "当前视图层不含目标，无法核实求值")
    graph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(graph)
    if not owner.is_evaluated or owner.original != obj:
        raise QueryError("EVALUATION_UNAVAILABLE", "无法核准依赖图求值对象")
    mesh = owner.to_mesh(preserve_all_data_layers=True, depsgraph=graph)
    if mesh is None:
        raise QueryError("EVALUATION_UNAVAILABLE", "求值没有返回网格")
    try:
        yield MeshView(owner, mesh, source)
    finally:
        owner.to_mesh_clear()
