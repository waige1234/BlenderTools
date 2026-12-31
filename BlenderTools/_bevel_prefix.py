"""指定倒角位置前，核验前置修改器在每份几何上传递的原始边权重。"""

from math import dist

from ._core import QueryError, checked, recovery_scope
from ._geometry import mesh_view
from ._plans import _identity, stack


def assess(modifiers, position, count):
    if position > len(modifiers):
        raise QueryError("INDEX_OUT_OF_RANGE", "插入位置超出原修改器栈", total=len(modifiers))
    copies = 1
    reasons = set()
    for mod in checked(list(modifiers)[:position]):
        if mod.show_viewport != mod.show_render:
            reasons.add("PREFIX_VISIBILITY_MISMATCH")
        elif not mod.show_viewport:
            continue
        elif mod.type == "ARRAY":
            if mod.use_merge_vertices or mod.fit_type != "FIXED_COUNT":
                reasons.add("PREFIX_ARRAY")
            else:
                copies *= mod.count
        elif mod.type == "MIRROR":
            if mod.use_mirror_merge or any(mod.use_bisect_axis):
                reasons.add("PREFIX_MIRROR")
            else:
                copies *= 2 ** sum(mod.use_axis)
        elif mod.type not in ("DISPLACE", "WEIGHTED_NORMAL"):
            reasons.add("PREFIX_TOPOLOGY")
    return dict(count=position, copies=None if reasons else copies,
                expected_weighted_edges=None if reasons else copies*count, verified=False), sorted(reasons)


def _read(mesh, data, selected, name, prefix):
    """按顶点块及原始端点配对核验全部边。绝不把原始边号当作求值边号。"""
    size, copies = len(data.points), prefix["copies"]
    attr = mesh.attributes.get(name)
    if (not attr or attr.domain != "EDGE" or attr.data_type != "FLOAT"
            or len(mesh.vertices) != size*copies or len(mesh.edges) != len(data.edges)*copies
            or len(attr.data) != len(mesh.edges)):
        raise QueryError("PREFIX_MISMATCH", "前置修改器改变了边权重层或几何数量")
    pairs = {tuple(sorted(data.edges[i])) for i in selected}
    found = set()
    for edge in checked(mesh.edges):
        a, b = edge.vertices
        block, u = divmod(a, size)
        other, v = divmod(b, size)
        pair = (min(u, v), max(u, v))
        wanted = pair in pairs
        if block != other or attr.data[edge.index].value != float(wanted):
            raise QueryError("PREFIX_MISMATCH", "权重未传递到预期的原始端点", edge=edge.index)
        if wanted:
            if (block, pair) in found or not dist(mesh.vertices[a].co, mesh.vertices[b].co):
                raise QueryError("PREFIX_MISMATCH", "选边在前置求值后重复或退化", edge=edge.index)
            found.add((block, pair))
    if len(found) != prefix["expected_weighted_edges"]:
        raise QueryError("PREFIX_MISMATCH", "求值选边数量不符", actual=len(found))
    return dict(prefix, verified=True, weighted_edges=len(found), edges=len(mesh.edges))


def verify(bpy, scene, layer, obj, copy, data, selected, name, prefix):
    """临时对象只保留前缀，不改目标栈的可见性。清理前重新确认归属。"""
    probe = obj.copy()
    key = _identity(probe)
    prefix_stack = None
    linked = False
    try:
        probe.data = copy
        for mod in list(probe.modifiers)[prefix["count"]:]:
            probe.modifiers.remove(mod)
        prefix_stack = stack(probe)
        if [r[2:] for r in prefix_stack] != [r[2:] for r in stack(obj)[:prefix["count"]]]:
            raise QueryError("PREFIX_MISMATCH", "临时对象的前置修改器与目标不符")
        scene.collection.objects.link(probe)
        linked = True
        layer.update()
        with mesh_view(bpy, layer, probe, "EVALUATED") as view:
            return _read(view.data, data, selected, name, prefix)
    finally:
        with recovery_scope():
            current = bpy.data.objects.get(key[2])
            if (current is None or _identity(current) != key or current.data != copy
                    or current.users != int(linked)
                    or (prefix_stack is not None and stack(current) != prefix_stack)
                    or (linked and scene.collection.objects.get(key[2]) != current)):
                raise QueryError("RESTORE_CONFLICT", "前缀验证对象已被外部修改，保留现场", probe_uid=key[0])
            if linked:
                scene.collection.objects.unlink(current)
            if current.users:
                raise QueryError("RESTORE_CONFLICT", "前缀验证对象有其他使用者", probe_uid=key[0])
            bpy.data.objects.remove(current, do_unlink=False)
