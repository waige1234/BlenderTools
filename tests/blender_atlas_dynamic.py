"""后台双透明动画，镜头切换时仍提交上一帧数据以检验失效保护。"""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_atlas_stack as base

position = base.position


def setup(bpy, cfg):
    global alternate, factors, context
    base.setup(bpy, cfg)
    from tools.review_atlas_dynamic import signals

    alternate = cfg[0].copy()
    bpy.context.scene.collection.objects.link(alternate)
    factors = []
    context = None
    for i, tex in enumerate((cfg[4][0], cfg[4][-1])):
        tree = tex.id_data
        gain = tree.nodes.new("ShaderNodeMath")
        gain.operation, gain.name = "MULTIPLY", "Strength"
        tree.links.new(tex.outputs["Alpha"], gain.inputs[0])
        factors.append(gain)
        for step in range(6):
            strength = gain.inputs[1]
            strength.default_value = signals(step)[i]
            if not strength.keyframe_insert("default_value", frame=step+1):
                raise RuntimeError("强度插键失败")


def material_state(material):
    from BlenderTools import _material_state as state
    tree = material.node_tree
    if not tree.animation_data:
        return state._tree(tree)
    action = tree.animation_data.action
    keys = [(curve.data_path, curve.array_index, tuple(tuple(p.co) for p in curve.keyframe_points))
            for layer in action.layers for strip in layer.strips for bag in strip.channelbags
            for curve in bag.fcurves]
    return (material.session_uid, tree.session_uid, action.session_uid, keys, state.defaults(tree),
            state.links(tree), [(n.name, n.mute, getattr(n, "operation", None)) for n in tree.nodes])


def activate(scene, cfg, params, label, step):
    from tools.review_atlas_dynamic import signals
    a, b, shift = signals(step)
    transform = cfg[4][0].inputs[0].links[0].from_node
    transform.inputs["Location"].default_value.x = (shift-.65)/128
    pairs = zip(params["cutouts"], (cfg[4][0], cfg[4][-1]), factors, strict=True)
    for i, (row, tex, gain) in enumerate(pairs):
        mix = next(node for node in tex.id_data.nodes if node.type == "MIX_SHADER")
        tex.id_data.links.new(gain.outputs[0], mix.inputs[0])
        row.clear()
        row.update(uid=cfg[2+i].session_uid, slot=0, layer="Atlas", node=tex.name,
                   mode="BLEND", dynamic=True, opacity_node=gain.name)
    alternate.location = cfg[0].location
    scene.camera = alternate if label == "wide" and step % 3 else cfg[0]
    scene.frame_set(step+1)


def options(profiles, step):
    if step % 3:
        profiles = {k: dict(v, context=context) for k, v in profiles.items()}
    return dict(history_shot="take", receiver_normal="TRANSMITTANCE",
                receiver_lod=dict(quad="QUAD", **profiles))


def verify(receiver, scene, label, step):
    global context
    from tools.review_atlas_dynamic import signals
    data = receiver["data"]
    states = data["history_states"]
    cut = label == "wide" and step % 3 == 1
    expected = {k: "RESET" if cut else "MATCHED" for k in ("HARDWARE", "WARP")} if step % 3 else {}
    if states != expected or any(abs(x-y) > 1e-6 for x, y in zip(
            receiver["opacity"], signals(step)[:2], strict=True)):
        raise RuntimeError((states, expected, receiver["opacity"]))
    context = data["history_context"]
    receiver["camera"] = scene.camera.session_uid


if __name__ == "__main__":
    from blender_atlas_strata import main

    main(__file__, stack=sys.modules[__name__])
