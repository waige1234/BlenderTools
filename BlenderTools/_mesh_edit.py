"""独立网格副本上的焊接、属性核对与 UV 变换。"""

from dataclasses import replace

from ._core import QueryError, checked
from ._data_edit import DataEdit
from ._mesh_data import snapshot
from ._plans import measure, resolve
from ._weld import analyze


_TRANSACTION = DataEdit("meshes", resolve, measure, lambda data: snapshot(data).signature())
restore = _TRANSACTION.restore


def _weld(mesh, mapping, meta):
    """只写新副本。记录保留点的原始序号，不依赖焊接后的 BMesh.index。"""
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh, use_shape_key=False)
        verts = list(checked(bm.verts))
        old = {v: i for i, v in enumerate(checked(verts)) if i not in mapping}
        pairs = {verts[i]: verts[j] for i, j in checked(mapping.items())}
        bmesh.ops.weld_verts(bm, targetmap=pairs, use_centroid=False)
        order = [old[v] for v in checked(bm.verts)]
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    # BMesh 可重排属性，按名称恢复活动项，不能沿用旧的数组下标。
    if meta["active"] is not None:
        index = mesh.attributes.find(meta["active"])
        if index >= 0:
            mesh.attributes.active_index = index
    return order


def _attach(obj, mesh):
    obj.data = mesh


def _transform_uv(mesh, data, updates, layer):
    """副本只写变动面角。核准面角域顺序及整份原始快照中其余数据。"""
    column = data.layers.get(layer)
    if not column or column[:2] != ("CORNER", "FLOAT2"):
        raise QueryError("ATTRIBUTE_MISMATCH", "指定 UV 层的类型或域不符")
    before = snapshot(mesh)
    if before.signature() != data.signature():
        raise QueryError("ATTRIBUTE_MISMATCH", "写入前副本与原始网格不一致")
    coords = list(column[2])
    target = mesh.uv_layers[layer].uv
    for i, point in checked(updates.items()):
        target[i].vector = point
        coords[i] = point
    mesh.update()
    layers = {**data.layers, layer: ("CORNER", "FLOAT2", tuple(coords))}
    actual = snapshot(mesh)
    if actual.signature() != replace(data, layers=layers).signature():
        raise QueryError("ATTRIBUTE_MISMATCH", "UV 写回值或其他受保护属性与预期不符")
    return actual


def _prepare_copy(copy, data, mapping, spec):
    if spec["action"] == "UV_TRANSFORM":
        return _transform_uv(copy, data, mapping, spec["layer"])
    if mapping:
        order = _weld(copy, mapping, data.meta)
        actual = snapshot(copy)
        data.verify(actual, mapping, order)
        remaining, issues = analyze(actual.points, actual.edges, actual.faces, spec["epsilon"])
        if remaining or issues:
            raise QueryError("CHANGE_MISMATCH", "修复后仍有候选或冲突，未切换目标")
    else:
        actual = snapshot(copy)
        if actual.signature() != data.signature():
            raise QueryError("ATTRIBUTE_MISMATCH", "独立副本与原始网格不一致")
    return actual


def execute(request, supplied, keep, pending):
    plan, record, data, mapping = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "网格预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "REPAIR_BLOCKED",
                         "没有可执行的网格变更，请核对预检结果", status=plan["status"])
    spec = record["spec"]

    def prepare(copy):
        actual = _prepare_copy(copy, data, mapping, spec)
        details = {"removed_vertices": len(mapping) if spec["action"] == "WELD" else 0,
                   "original": plan["original"], "edited": actual.counts()}
        if spec["action"] == "UV_TRANSFORM":
            details.update(layer=spec["layer"], changed_loops=len(mapping),
                           uv_before=plan["uv_before"], uv_after=plan["uv_after"])
        return actual.signature(), details

    return _TRANSACTION.execute(plan, record, keep, pending, prepare, _attach,
                                preserve_geometry=spec["action"] != "WELD")
