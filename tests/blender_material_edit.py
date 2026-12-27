"""仅在工厂后台合成场景验证局部材质编辑，使用首批同名插口和左右色板。"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch


def probe(root, scene):
    mat, owners, trees, images = fx.setup(root, scene)
    tree, outer, inner = trees
    left, right = owners
    slot = left.material_slots[0]
    hidden = next(o for o in bpy.data.objects if o != left and o.data == left.data)
    dest = fx.single(inner, "GROUP_OUTPUT")
    dest.inputs[1].default_value = (1, 0, 0, 1)
    src = fx.single(inner, "GROUP_INPUT")
    replace = dict(node=src.name, identifier=src.outputs[0].identifier)
    target = dict(uid=left.session_uid, slot=0, material_uid=mat.session_uid)
    nested = dict(target, path=["A", "Inner"], node=dest.name, identifier=dest.inputs[1].identifier)
    emit = fx.single(tree, "EMISSION")
    direct = dict(target, node=emit.name, identifier=emit.inputs["Color"].identifier)
    bpy.context.view_layer.update()
    frames, events = {}, {}

    def rejected(label, reply, code):
        failure(reply, code)
        events[label] = reply["error"]
        if code == "RESTORE_CONFLICT":
            check(reply["error"]["details"]["recovery_started"] is False, reply)

    def state():
        c = bpy.context
        return dict(graph=base.graph(trees), groups=len(bpy.data.node_groups), materials=len(bpy.data.materials),
                    slots=[(o.material_slots[0].link, getattr(o.material_slots[0].material, "session_uid", None))
                           for o in (left, right, hidden)], users=[im.users for im in images],
                    active=getattr(c.active_object, "session_uid", None), selected=[o.session_uid for o in c.selected_objects],
                    frame=c.scene.frame_current, mode=c.mode)

    def picture(label, result=None):
        bpy.context.view_layer.update()
        chosen = slot.material
        check(left.data.materials[0] == right.material_slots[0].material == mat and
              hidden.material_slots[0].material is None, "other users")
        a, b = [chosen.node_tree.nodes[name].node_tree for name in "AB"]
        first, other = [g.nodes["Inner"].node_tree for g in (a, b)]
        check(b == outer and other == inner, "B must still reference both original groups")
        row = state()
        row.update(a=[a.session_uid, first.session_uid], b=[b.session_uid, other.session_uid],
                   original=mat.session_uid, material=chosen.session_uid,
                   sockets=success(bt.shader_sockets(material_uid=chosen.session_uid, path=nested["path"],
                                   node=dest.name, identifier=dest.inputs[1].identifier, direction="INPUT"))["items"])
        if result:
            row["after"] = result["after"]
        row.update(base.frame(scene, root, "render-"+label))
        with (root/(label+".json")).open("x", encoding="utf8") as f:
            json.dump(row, f, allow_nan=False)
        frames[label] = row

    def plan(options, source):
        start = state(), bpy.data.is_dirty
        args = dict(options, replacement=source)
        r = success(bt.plan_material_edit(**args))
        batch = bt.batch([dict(tool="plan_material_edit", args=args)])
        check(batch["ok"] and batch["results"][0]["data"] == r and start == (state(), bpy.data.is_dirty),
              "read-only guard")
        return json.loads(json.dumps(r))

    def restored():
        check(state() == initial and not changes._pending, "leaked copies or recovery")

    picture("before")
    initial = state()
    p = plan(nested, replace)
    check(p["copies"] == 3 and p["before"]["effective_objects"] == 2 and
          [g["instances"] for g in p["before"]["groups"]] == [2, 2], p)
    old = plan(nested, p["before"]["source"])
    rejected("unchanged", bt.model(plan=old), "NO_CHANGE")
    rejected("wrong_type", bt.plan_material_edit(**direct, replacement=dict(node="A-input", identifier="Alpha")),
             "TYPE_MISMATCH")
    rejected("wrong_instance", bt.plan_material_edit(**dict(nested, path=["Inner"]), replacement=None), "NOT_FOUND")
    emit.inputs["Strength"].default_value = .5
    rejected("stale", bt.model(plan=p, keep=True), "STALE_PLAN")
    check(emit.inputs["Strength"].default_value == .5, "overwrote external value")
    emit.inputs["Strength"].default_value = 1
    with patch.object(edit, "_verify", side_effect=RuntimeError("before bind")):
        rejected("partial", bt.model(plan=p, keep=True), "CHANGE_FAILED")
    check(events["partial"]["details"]["restored"], events)
    restored()
    preview = success(bt.model(plan=p))
    check(preview["restored"] and not preview["recovery"], preview)
    restored()
    # 写入中断发生在副本挂接后，自动补偿时仍需真实检查现场。
    verify = edit._check
    called = []

    def interrupt(record):
        if called:
            return verify(record)
        called.append(True)
        check(slot.material != mat and slot.link == "OBJECT", "not bound")
        raise KeyboardInterrupt

    with patch.object(edit, "_check", interrupt):
        rejected("interrupt", bt.model(plan=p, keep=True), "CANCELLED")
    check(events["interrupt"]["details"]["restored"], events)
    restored()
    # 求值窗口中出现外部变化时，自动补偿也必须停下，并保留可供人工复核的凭据。
    def changed(record):
        slot.material.node_tree.nodes["A"].label = "external"
        verify(record)

    with patch.object(edit, "_check", changed):
        rejected("during", bt.model(plan=p), "RESTORE_CONFLICT")
    check(slot.material.node_tree.nodes["A"].label == "external", "lost external change during preview")
    slot.material.node_tree.nodes["A"].label = ""
    success(bt.restore_model(token=events["during"]["details"].pop("recovery")))
    restored()
    picture("cancelled")
    result = success(bt.model(plan=plan(nested, None), keep=True))
    picture("disconnect", result)
    success(bt.restore_model(token=result["recovery"]))
    rejected("consumed", bt.restore_model(token=result["recovery"]), "UNKNOWN_RECOVERY")
    restored()
    picture("reconnected")
    result = success(bt.model(plan=p, keep=True))
    token = result["recovery"]
    picture("replace", result)
    dup = slot.material
    leaf = dup.node_tree.nodes["A"].node_tree.nodes["Inner"].node_tree
    sink = leaf.nodes[dest.name].inputs[1]
    leaf.links.new(fx.single(leaf, "TEX_IMAGE").outputs["Color"], sink)
    rejected("rewire", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(sink.links[0].from_node.type == "TEX_IMAGE" and slot.material == dup, "overwrote external link")
    picture("external", result)
    leaf.links.new(leaf.nodes[src.name].outputs[0], sink)
    leaf.nodes[src.name].label = "changed"
    rejected("copy_node", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(leaf.nodes[src.name].label == "changed", "lost copy edit")
    leaf.nodes[src.name].label = ""
    emit.inputs["Color"].default_value = (0, 1, 0, 1)
    rejected("source", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(emit.inputs["Color"].default_value[1] == 1, "lost source edit")
    emit.inputs["Color"].default_value = (1, 0, 0, 1)
    hidden.material_slots[0].material = dup
    rejected("new_user", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(hidden.material_slots[0].material == dup and dup.users == 2, "lost external reference")
    hidden.material_slots[0].material = None
    observer = bpy.data.node_groups.new("BT_Observer", "ShaderNodeTree")
    instance = observer.nodes.new("ShaderNodeGroup")
    instance.node_tree = leaf
    rejected("new_group_user", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(instance.node_tree == leaf and leaf.users == 2, "external group user")
    check(not observer.users, "observer in use")
    bpy.data.node_groups.remove(observer, do_unlink=False)
    slot.material = mat
    rejected("rebind", bt.restore_model(token=token), "RESTORE_CONFLICT")
    check(slot.material == mat and dup.users == 0, "overwrote new slot")
    slot.material = dup
    rejected("timeout", bt.restore_model(token=token, timeout=1e-20), "TIMEOUT")
    check(slot.material == dup, "expired recovery should not start")
    picture("confirmed", result)
    success(bt.restore_model(token=token))
    restored()
    picture("restored")
    # DATA 下可以留有不可见的 OBJECT 材质，不允许静默覆盖。
    slot.link = "OBJECT"
    slot.material = mat
    slot.link = "DATA"
    rejected("hidden", bt.model(plan=plan(nested, replace), keep=True), "HIDDEN_SLOT")
    check(slot.link == "DATA" and events["hidden"]["details"]["restored"], events)
    slot.link = "OBJECT"
    check(slot.material == mat, "hidden reference lost")
    result = success(bt.model(plan=plan(direct, dict(node="B", identifier=tree.nodes["B"].outputs[0].identifier)),
                              keep=True))
    picture("object", result)
    success(bt.restore_model(token=result["recovery"]))
    check(slot.link == "OBJECT" and slot.material == mat, "OBJECT restore")
    slot.material = None
    slot.link = "DATA"
    restored()
    picture("after")
    # 另存本次合成材质为独立小库，链接到临时对象槽。源槽和其他使用者不改。
    library = root/"linked.blend"
    check(not library.exists() and not library.is_symlink(), "occupied library")
    bpy.data.libraries.write(str(library), {mat})
    with bpy.data.libraries.load(str(library), link=True) as (_, data):
        data.materials = [mat.name]
    linked, = data.materials
    check(linked.library and linked != mat, "linked sample")
    slot.link = "OBJECT"
    slot.material = linked
    rejected("library", bt.plan_material_edit(**dict(direct, material_uid=linked.session_uid),
                                               replacement=None), "READ_ONLY")
    check(slot.material == linked, "linked material changed")
    slot.material = None
    slot.link = "DATA"
    check(left.data.materials[0] == slot.material == right.material_slots[0].material == mat, "final slot")
    return dict(library=digest(library), pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                frames=list(frames), events=events, preview=preview, plan=p, restored=True)


if __name__ == "__main__":
    import bpy
    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    from blender_phase_one import check, destination, digest, failure, success
    from tools.run_image_exchange_test import png
    import BlenderTools as bt
    from BlenderTools import _changes as changes, _material_edit as edit
    import blender_materials as fx
    import blender_node_prerequisites as base
    fx.bpy, fx.base, fx.png = bpy, base, png
    base.bpy, base.check, base.digest = bpy, check, digest
    root = destination(__file__)
    original_scene = bpy.context.scene
    scene = bpy.data.scenes.new("BT_MaterialEdit")
    bpy.context.window.scene = scene
    try:
        result = probe(root, scene)
    finally:
        bpy.context.window.scene = original_scene
    check(bpy.context.scene == original_scene, "original scene")
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False)
