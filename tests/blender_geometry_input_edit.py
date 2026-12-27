"""仅在工厂后台验证单个几何节点修改器输入及恢复。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def setup(scene):
    obj, mod, tree, ids = fx.setup(scene)
    obj.data.attributes.new("alternate", "FLOAT", "POINT").data.foreach_set("value", [3., 1., 2.])
    obj.data.attributes.new("face_only", "FLOAT", "FACE").data[0].value = 1.
    obj.data.attributes.new("integer", "INT", "POINT")
    by_type = {n.type: n for n in tree.nodes}
    link = tree.links.new

    def add(key, kind, default, target):
        socket = tree.interface.new_socket(name=key, in_out="INPUT", socket_type="NodeSocket"+kind)
        socket.default_value = default
        ids.append(socket.identifier)
        link(by_type["GROUP_INPUT"].outputs[key], target)
        mod[socket.identifier] = default

    add("Scale", "Float", 1., by_type["INSTANCE_ON_POINTS"].inputs["Scale"])
    add("Steps", "Int", 2, by_type["MESH_PRIMITIVE_CUBE"].inputs["Vertices X"])
    transform = tree.nodes.new("GeometryNodeTransform")
    link(by_type["JOIN_GEOMETRY"].outputs[0], transform.inputs[0])
    link(transform.outputs[0], by_type["GROUP_OUTPUT"].inputs[0])
    add("Offset", "Vector", [0., 0., 0.], transform.inputs["Translation"])
    color = tree.nodes.new("GeometryNodeStoreNamedAttribute")
    color.data_type = "FLOAT_COLOR"
    color.domain = "FACE"
    color.inputs["Name"].default_value = "pigment"
    proto = by_type["INSTANCE_ON_POINTS"].inputs["Instance"]
    link(proto.links[0].from_socket, color.inputs["Geometry"])
    link(color.outputs[0], proto)
    add("Tint", "Color", [0., 0., 1., 1.], color.inputs["Value"])
    peer = bpy.data.objects.new("BT_Peer", obj.data)
    scene.collection.objects.link(peer)
    peer.location = (-10, 0, 0)
    other = peer.modifiers.new("BT_Other", "NODES")
    other.node_group = tree
    other[ids[2]] = True
    peer.update_tag()
    obj.update_tag()
    bpy.context.view_layer.update()
    return obj, mod, tree, ids, peer, other


def probe(scene):
    obj, mod, tree, ids, peer, other = setup(scene)
    uid = obj.session_uid
    target = dict(uid=uid, modifier_uid=mod.persistent_uid, group_uid=tree.session_uid)
    events, cases, changes = {}, {}, {}

    def state():
        return _value([fx.snapshot(scene, obj, peer), _tree(tree), fx.observe(obj), fx.observe(peer)])

    def capture(label):
        is_real = bool(mod[ids[2]])
        before = state()
        attrs = {} if is_real else dict(component="INSTANCES")
        proto = {} if is_real else dict(reference_path=[0])
        cases[label] = dict(result=success(bt.geometry_result(uid=uid)), observed=fx.observe(obj),
                            inputs=success(bt.geometry_inputs(uid=uid, modifier_uid=mod.persistent_uid)),
                            field=success(bt.geometry_attributes(uid=uid, attribute="from_input", **attrs)),
                            color=success(bt.geometry_attributes(uid=uid, attribute="pigment", **proto)),
                            peer=success(bt.geometry_result(uid=peer.session_uid)), control=fx.observe(peer),
                            other=success(bt.geometry_inputs(uid=peer.session_uid, modifier_uid=other.persistent_uid)),
                            group=_tree(tree))
        check(state() == before, label+" observation")

    def query(i, **kw):
        return bt.plan_geometry_input_edit(**target, identifier=ids[i], **kw)

    def plan(i, **kw):
        before = state()
        data = success(query(i, **kw))
        check(state() == before and data["ready"] and data["modifier_users"] == data["data_users"] == 2, data)
        return json.loads(json.dumps(data, allow_nan=False))

    def reject(label, reply, code="RESTORE_CONFLICT"):
        failure(reply, code)
        events[label] = reply["error"]
        if code == "RESTORE_CONFLICT":
            check(not reply["error"]["details"]["recovery_started"], reply)

    def apply(label, i, **kw):
        p = plan(i, **kw)
        previous = state()
        result = success(bt.model(plan=p, keep=True))
        check(result["recovery"] and not result["restored"] and result["applied"] == p["requested"], result)
        check(result["protected_verified"] and p["before"] == result["before"], result)
        changes[label] = dict(plan=p, geometry_changed=result["geometry_changed"],
                              attributes_changed=result["attributes_changed"], after=result["after"])
        capture(label)
        return result["recovery"], previous

    def undo(change):
        token, previous = change
        result = success(bt.restore_model(token=token))
        check(result["restored"] and state() == previous, result)
        failure(bt.restore_model(token=token), "UNKNOWN_RECOVERY")

    def assign(owner, modifier, key, value):
        modifier[key] = value
        owner.update_tag()
        bpy.context.view_layer.update()

    def conflict(label, token):
        before = state()
        reject(label, bt.restore_model(token=token))
        check(state() == before, label+" overwritten")

    baseline = state()
    capture("start")
    no_change = success(query(1, attribute="strength"))
    reject("no_change", bt.model(plan=no_change), "NO_CHANGE")
    reject("missing", query(1, attribute="missing"), "ATTRIBUTE_NOT_FOUND")
    reject("type", query(1, attribute="integer"), "UNSAFE_ATTRIBUTE")
    reject("domain", query(1, attribute="face_only"), "UNSAFE_ATTRIBUTE")
    reject("non_field", query(0, attribute="strength"), "NOT_FIELD")
    reject("by_name", bt.plan_geometry_input_edit(**target, identifier="Size", value=3.), "NOT_FOUND")
    reject("group", bt.plan_geometry_input_edit(**dict(target, group_uid=uid), identifier=ids[0], value=2.),
           "IDENTITY_MISMATCH")
    reject("boolean", query(2, value=1), "INVALID_ARGUMENT")
    obj.animation_data_create()
    reject("animated", query(0, value=3.), "ANIMATED_INPUT")
    obj.animation_data_clear()
    obj.modifiers[0].show_viewport = True
    reject("prior_stack", query(1, attribute="strength"), "ATTRIBUTE_SCOPE")
    obj.modifiers[0].show_viewport = False
    bpy.context.view_layer.update()
    p = plan(0, value=2.)
    reject("tamper", bt.model(plan=dict(p, index=0)), "STALE_PLAN")
    assign(peer, other, ids[0], 4.)
    reject("peer_stale", bt.model(plan=p), "STALE_PLAN")
    check(other[ids[0]] == 4. and mod[ids[0]] == 1., "stale overwritten")
    assign(peer, other, ids[0], 2.)
    preview = success(bt.model(plan=plan(0, value=1.23)))
    check(preview["restored"] and not preview["recovery"] and state() == baseline, "preview")
    change = apply("size", 0, value=2.)
    token = change[0]
    assign(obj, mod, ids[0], 3.)
    conflict("target", token)
    assign(obj, mod, ids[0], 2.)
    assign(peer, other, ids[0], 4.)
    conflict("peer", token)
    assign(peer, other, ids[0], 2.)
    assign(obj, mod, ids[1], 9.)
    conflict("inactive_value", token)
    assign(obj, mod, ids[1], .75)
    attr = obj.data.attributes["strength"]
    attr.data[1].value = 5.
    obj.data.update()
    bpy.context.view_layer.update()
    conflict("mesh", token)
    check(obj.data.attributes["strength"].data[1].value == 5., "external attribute")
    obj.data.attributes["strength"].data[1].value = 2.
    obj.data.update()
    bpy.context.view_layer.update()
    node = next(n for n in tree.nodes if n.type == "STORE_NAMED_ATTRIBUTE")
    node.mute = True
    bpy.context.view_layer.update()
    conflict("tree", token)
    node.mute = False
    bpy.context.view_layer.update()
    scene.frame_set(2)
    conflict("time", token)
    scene.frame_set(1)
    extra = bpy.data.objects.new("BT_NewUser", obj.data)
    scene.collection.objects.link(extra)
    extra.modifiers.new("BT_NewUser", "NODES").node_group = tree
    bpy.context.view_layer.update()
    conflict("new_user", token)
    check(tree.users == 3 and extra.data == obj.data and extra.users == 1, "external owner")
    bpy.data.objects.remove(extra, do_unlink=True)
    bpy.context.view_layer.update()
    undo(change)
    undo(apply("literal", 1, value=4.5))
    undo(apply("rebind", 1, attribute="alternate"))
    scale = apply("scale", 4, attribute="strength")
    alternate = apply("alternate", 4, attribute="alternate")
    realized = apply("realized", 2, value=True)
    conflict("order", scale[0])
    undo(realized)
    undo(alternate)
    undo(scale)
    undo(apply("steps", 5, value=3))
    undo(apply("offset", 6, value=[1, 2, 3]))
    undo(apply("color", 7, value=[1, 0, 0, 1]))

    # 写入后、验证前中断。只注入一次，补偿仍走真实 RNA 和依赖图。
    write = edit._write

    def interrupted(*args):
        write(*args)
        if mod[ids[0]] == 2.:
            raise KeyboardInterrupt()

    with patch.object(edit, "_write", interrupted):
        reject("cancel", bt.model(plan=plan(0, value=2.), keep=True), "CANCELLED")
    check(events["cancel"]["details"]["restored"] and state() == baseline, "cancel")

    def interference(*args):
        write(*args)
        if mod[ids[0]] == 2.:
            assign(peer, other, ids[0], 5.)

    with patch.object(edit, "_write", interference):
        reject("during_write", bt.model(plan=plan(0, value=2.)))
    check(other[ids[0]] == 5. and mod[ids[0]] == 2., "conflict after write")
    recovery = events["during_write"]["details"].pop("recovery")
    assign(peer, other, ids[0], 2.)
    undo((recovery, baseline))
    compensate = edit._compensate

    def late_change(*args):
        assign(obj, mod, ids[0], 3.)
        compensate(*args)

    with patch.object(edit, "_compensate", late_change):
        reject("late_preview", bt.model(plan=plan(0, value=2.)))
    check(mod[ids[0]] == 3., "external change before preview restore")
    recovery = events["late_preview"]["details"].pop("recovery")
    assign(obj, mod, ids[0], 2.)
    undo((recovery, baseline))
    capture("after")
    check(cases["start"] == cases["after"] and not changes_module._pending and state() == baseline, "baseline")
    return dict(pid=os.getpid(), build=bpy.app.build_hash.decode(), version=bpy.app.version_string,
                cases=cases, changes=changes, events=events, preview=preview, baseline=baseline[0], restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, failure, success
    import BlenderTools as bt
    from BlenderTools import _changes as changes_module, _geometry_input_edit as edit
    from BlenderTools._material_state import _tree, _value
    import blender_geometry_nodes as fx
    fx.bpy = bpy
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_Input")
    bpy.context.window.scene = scene
    try:
        result = probe(scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene and not bpy.data.filepath, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
