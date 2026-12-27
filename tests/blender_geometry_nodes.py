"""工厂后台。两对象共用原网格和节点组，比较直接输出、实例与实现结果。"""

import json
import os
from pathlib import Path
import sys


def setup(scene):
    mesh = bpy.data.meshes.new("BT_Triangle")
    mesh.from_pydata([(0, 0, 0), (4, 0, 0), (0, 3, 0)], [], [(0, 1, 2)])
    mesh.update()
    attr = mesh.attributes.new("strength", "FLOAT", "POINT")
    attr.data.foreach_set("value", [1., 2., 3.])
    group = bpy.data.node_groups.new("BT_Cluster", "GeometryNodeTree")
    group.is_modifier = True
    iface = group.interface
    iface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    iface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    size = iface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketFloat")
    size.default_value = 2.
    weight = iface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketFloat")
    weight.default_value = .75
    realize = iface.new_socket(name="Realize", in_out="INPUT", socket_type="NodeSocketBool")
    keep = iface.new_socket(name="Keep", in_out="INPUT", socket_type="NodeSocketBool")
    add, link = group.nodes.new, group.links.new
    inputs = add("NodeGroupInput")
    output = add("NodeGroupOutput")
    cube = add("GeometryNodeMeshCube")
    link(inputs.outputs[1], cube.inputs["Size"])

    def store(geometry, domain, key, value):
        store = add("GeometryNodeStoreNamedAttribute")
        store.data_type = "FLOAT"
        store.domain = domain
        store.inputs["Name"].default_value = key
        link(geometry, store.inputs["Geometry"])
        if isinstance(value, float):
            store.inputs["Value"].default_value = value
        else:
            link(value, store.inputs["Value"])
        return store.outputs[0]

    prototype = store(cube.outputs[0], "FACE", "face_tag", 7.)
    prototype = store(prototype, "EDGE", "edge_tag", 8.)
    prototype = store(prototype, "CORNER", "corner_tag", 9.)
    points = store(inputs.outputs[0], "POINT", "from_input", inputs.outputs[2])
    inst = add("GeometryNodeInstanceOnPoints")
    link(points, inst.inputs["Points"])
    link(prototype, inst.inputs["Instance"])
    full = add("GeometryNodeRealizeInstances")
    link(inst.outputs[0], full.inputs["Geometry"])

    def switch(condition, a, b):
        branch = add("GeometryNodeSwitch")
        branch.input_type = "GEOMETRY"
        link(condition, branch.inputs["Switch"])
        if a is not None:
            link(a, branch.inputs["False"])
        link(b, branch.inputs["True"])
        return branch.outputs[0]

    result = switch(inputs.outputs[3], inst.outputs[0], full.outputs[0])
    base = switch(inputs.outputs[4], None, inputs.outputs[0])
    join = add("GeometryNodeJoinGeometry")
    link(result, join.inputs[0])
    link(base, join.inputs[0])
    link(join.outputs[0], output.inputs[0])
    obj = bpy.data.objects.new("BT_Owner", mesh)
    scene.collection.objects.link(obj)
    obj.location = (10, -3, 2)
    obj.modifiers.new("BT_Disabled", "BEVEL").show_viewport = False
    mod = obj.modifiers.new("BT_Nodes", "NODES")
    mod.node_group = group
    mod[size.identifier] = 1.
    mod[weight.identifier+"_use_attribute"] = True
    mod[weight.identifier+"_attribute_name"] = "strength"
    obj.update_tag()
    bpy.context.view_layer.update()
    return obj, mod, group, [s.identifier for s in (size, weight, realize, keep)]


def wrapper(obj, target=None, *, convert=None):
    group = bpy.data.node_groups.new("BT_Wrap", "GeometryNodeTree")
    group.is_modifier = True
    for direction in ("OUTPUT", "INPUT"):
        group.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    node = group.nodes.new("NodeGroupOutput")
    if target is None:
        geo = group.nodes.new(convert or "GeometryNodeGeometryToInstance")
        group.links.new(group.nodes.new("NodeGroupInput").outputs[0], geo.inputs[0])
    else:
        geo = group.nodes.new("GeometryNodeObjectInfo")
        geo.inputs["Object"].default_value = target
        geo.inputs["As Instance"].default_value = True
    group.links.new(geo.outputs[0] if target is None else geo.outputs["Geometry"], node.inputs[0])
    mod = obj.modifiers.new("BT_Wrapper", "NODES")
    mod.node_group = group
    obj.update_tag()
    bpy.context.view_layer.update()
    return mod, group


def snapshot(scene, obj, peer):
    def owner(item):
        return [item.session_uid, item.data.session_uid, list(item.location),
                [(m.persistent_uid, m.show_viewport, m.node_group.session_uid if m.node_group else None,
                  sorted(m.items())) for m in item.modifiers if m.type == "NODES"]]

    data = obj.data
    return dict(scene=scene.session_uid, scene_name=scene.name, layer=bpy.context.view_layer.name,
                mode=bpy.context.mode, units=[scene.unit_settings.system, scene.unit_settings.scale_length],
                fps=[scene.render.fps, scene.render.fps_base], saved=bool(bpy.data.filepath),
                frame=scene.frame_current, subframe=scene.frame_subframe, dirty=bpy.data.is_dirty,
                active=getattr(bpy.context.active_object, "session_uid", None),
                selected=sorted(o.session_uid for o in bpy.context.selected_objects),
                data=[sorted(i.session_uid for i in ids) for ids in
                      (bpy.data.meshes, bpy.data.objects, bpy.data.node_groups, bpy.data.pointclouds)],
                groups=[(g.session_uid, g.users, len(g.nodes), len(g.links)) for g in bpy.data.node_groups],
                owners=[owner(obj), owner(peer)], users=data.users, vertices=[list(v.co) for v in data.vertices],
                weights=[v.value for v in data.attributes["strength"].data])


def observe(obj):
    # 与工具的 GeometrySet 遍历独立，直接从依赖图获取实例世界矩阵和实际网格坐标。
    graph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(graph)
    mesh = owner.data
    points = [list(owner.matrix_world @ v.co) for v in mesh.vertices]
    matrices, vertices, faces = [], [], []

    def collect(data, matrix):
        coords = [list(matrix @ v.co) for v in data.vertices]
        vertices.extend(coords)
        faces.extend(sorted(coords[i] for i in p.vertices) for p in data.polygons)

    collect(mesh, owner.matrix_world)
    for inst in graph.object_instances:
        if inst.is_instance and inst.parent and inst.parent.original == obj:
            matrices.append([list(row) for row in inst.matrix_world])
            if inst.object.type == "MESH":
                collect(inst.object.data, inst.matrix_world)
    return dict(direct=sorted(points), matrices=sorted(matrices), vertices=sorted(vertices), faces=sorted(faces))


def probe(scene):
    obj, mod, group, ids = setup(scene)
    size, weight, realize, keep = ids
    peer = bpy.data.objects.new("BT_Peer", obj.data)
    scene.collection.objects.link(peer)
    peer.location = (-10, 0, 0)
    other = peer.modifiers.new("BT_Other", "NODES")
    other.node_group = group
    other[realize] = True
    peer.update_tag()
    uid, mid = obj.session_uid, mod.persistent_uid
    bpy.context.view_layer.update()
    baseline = snapshot(scene, obj, peer)
    cases = {}

    def capture(name):
        obj.update_tag()
        bpy.context.view_layer.update()
        before = snapshot(scene, obj, peer)
        steps = [dict(tool=tool, args=dict(uid=uid, **args)) for tool, args in (
            ("geometry_nodes", {}), ("geometry_inputs", dict(modifier_uid=mid)),
            ("geometry_result", {}), ("geometry_instances", {}),
            ("geometry_attributes", dict(source="ORIGINAL", attribute="strength")),
            ("geometry_attributes", dict(component="INSTANCES")), ("geometry_attributes", {}),
        )]
        reply = bt.batch(steps)
        check(reply["ok"] and reply["completed"] == len(steps), reply)
        nodes, inputs, result, instances, raw, attrs, mesh = map(success, reply["results"])
        stack = success(bt.modifiers(uid=uid))
        check([m["persistent_uid"] for m in stack["items"] if m["type"] == "NODES"] ==
              [m["modifier_uid"] for m in nodes["items"]], stack)
        for source, key in (("ORIGINAL", "original"), ("EVALUATED", "direct")):
            fields = ["vertices", "edges", "polygons", "loops", "bounds", "world_bounds"]
            counts = success(bt.mesh(uid=uid, source=source, fields=fields))
            check(counts == {k: result[key][k] for k in fields}, counts)
        row = dict(nodes=nodes, inputs=inputs, result=result, instances=instances, raw=raw,
                   attrs=attrs, mesh=mesh, observed=observe(obj), peer=success(bt.geometry_result(uid=peer.session_uid)),
                   control=success(bt.geometry_attributes(uid=peer.session_uid, attribute="from_input")))
        if name in ("instances", "after"):
            row["prototype"] = success(bt.geometry_attributes(uid=uid, reference_path=[0]))
            row["page"] = success(bt.geometry_instances(uid=uid, offset=1, limit=1))
            row["shallow"] = success(bt.geometry_result(uid=uid, max_depth=0))
            item = success(bt.geometry_inputs(uid=uid, modifier_uid=mid, identifier=weight))
            check(item["items"] == inputs["items"][2:3], item)
            failure(bt.geometry_instances(uid=uid, reference_path=[3]), "NOT_FOUND")
        if name == "realized":
            row["slice"] = success(bt.geometry_attributes(uid=uid, domain="POINT", attribute="from_input",
                                                         sample_offset=7, sample_limit=10))
        if name == "curves":
            row["curves"] = success(bt.geometry_attributes(uid=uid, component="CURVES", attribute="strength"))
        if name == "points":
            row["points"] = success(bt.geometry_attributes(uid=uid, component="POINTCLOUD", attribute="from_input"))
        if name == "nested":
            row["children"] = success(bt.geometry_instances(uid=uid, reference_path=[0]))
            row["faces"] = success(bt.geometry_attributes(uid=uid, reference_path=[0, 0], attribute="face_tag"))
        if name == "object":
            failure(bt.geometry_instances(uid=uid, reference_path=[0]), "UNSUPPORTED_REFERENCE")
        check(before == snapshot(scene, obj, peer), name+" changed state")
        cases[name] = row

    capture("instances")
    mod.show_viewport = False
    capture("disabled")
    extra, tree = wrapper(obj, convert="GeometryNodeMeshToCurve")
    capture("curves")
    obj.modifiers.remove(extra)
    check(tree.users == 0, tree.name)
    bpy.data.node_groups.remove(tree)
    mod.show_viewport = True
    mod[keep] = True
    capture("mixed")
    mod[realize] = True
    capture("realized_mixed")
    mod[keep] = False
    capture("realized")
    extra, tree = wrapper(obj, convert="GeometryNodeMeshToPoints")
    capture("points")
    obj.modifiers.remove(extra)
    check(tree.users == 0, tree.name)
    bpy.data.node_groups.remove(tree)
    mod[realize] = False
    mod[size] = 2.
    capture("scaled")
    mod[size] = 1.
    mod[weight+"_use_attribute"] = False
    mod[weight] = 4.5
    capture("literal")
    mod[weight] = .75
    mod[weight+"_use_attribute"] = True
    mod[weight+"_attribute_name"] = "absent"
    capture("missing")
    mod[weight+"_attribute_name"] = "strength"
    for label, target in (("nested", None), ("object", peer)):
        extra, tree = wrapper(obj, target)
        capture(label)
        obj.modifiers.remove(extra)
        check(tree.users == 0, tree.name)
        bpy.data.node_groups.remove(tree)
    empty = obj.modifiers.new("BT_Unassigned", "NODES")
    empty.show_viewport = False
    unassigned = success(bt.geometry_nodes(uid=uid, offset=1, limit=1))
    failure(bt.geometry_inputs(uid=uid, modifier_uid=empty.persistent_uid), "NO_NODE_GROUP")
    obj.modifiers.remove(empty)
    capture("after")
    check(baseline == snapshot(scene, obj, peer) and cases["instances"] == cases["after"], "restoration")
    check(not obj.parent and not obj.constraints and not obj.animation_data and obj.data == peer.data
          and group == mod.node_group == other.node_group and group.users == 2, "sample isolation")
    return dict(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                baseline=baseline, cases=cases, unassigned=unassigned, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, failure, success
    import BlenderTools as bt
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Geometry")
    bpy.context.window.scene = scene
    try:
        receipt = probe(scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(receipt, stream, allow_nan=False)
